"""LAN companion-app transport: no ADB, no shell, explicit command allowlist."""
from __future__ import annotations

import base64
import io
import json
import logging
import os
import re
import secrets
import socket
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import qrcode
from PIL import Image
from websockets.sync.server import serve

from .device import Frame
from .errors import ConfigError, DeviceError, TaskError, UnsupportedAction, is_unknown_command
from .gestures import swipe_acceleration

PAIR_TTL = 300
DEFAULT_PORT = 8766
MAX_MESSAGE = 8 * 1024 * 1024
DEVICE_ID = re.compile(r'[A-Za-z0-9_-]{6,64}')
ACTIONS = {'screenshot', 'tap', 'swipe', 'back', 'home', 'launch', 'apps', 'foreground', 'nodes', 'update', 'input_text'}


def _lan_ip():
    if address := os.getenv('PLAYOPS_DEVICE_HOST'):
        return address
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(('8.8.8.8', 80))
            return sock.getsockname()[0]
    except OSError:
        try:
            return socket.gethostbyname(socket.gethostname())
        except OSError:
            return '127.0.0.1'


@dataclass
class Pending:
    event: threading.Event = field(default_factory=threading.Event)
    result: dict | None = None
    error: str | None = None


class LinkedDevice:
    def __init__(self, server, record):
        self.server = server
        self.record = record
        self.lock = threading.RLock()
        self.send_lock = threading.Lock()
        self.connection = None
        self.pending = {}
        self.last_error = ''

    @property
    def id(self):
        return self.record['id']

    @property
    def connected(self):
        with self.lock:
            return self.connection is not None

    def attach(self, connection):
        with self.lock:
            old = self.connection
            self.connection = connection
            self.record['last_seen'] = time.time()
            self.last_error = ''
        if old is not None and old is not connection:
            try:
                old.close()
            except Exception:
                pass
        self.server.save()

    def detach(self, connection, error='App 设备连接已断开'):
        with self.lock:
            if self.connection is not connection:
                return
            self.connection = None
            self.record['last_seen'] = time.time()
            pending = list(self.pending.values())
            self.pending.clear()
        for item in pending:
            item.error = error
            item.event.set()
        self.server.save()

    def request(self, action, timeout=15, **params):
        if action not in ACTIONS:
            raise DeviceError('App 设备不支持该操作')
        with self.lock:
            connection = self.connection
            if connection is None:
                raise DeviceError('App 设备未连接，请打开手机上的 PlayOps Link')
            identifier = self.server.next_id()
            item = Pending()
            self.pending[identifier] = item
        payload = {'type': 'command', 'id': identifier, 'action': action, **params}
        try:
            self.server.send(self, payload)
            if not item.event.wait(timeout):
                raise DeviceError(f'App 设备响应超时（{action}）')
            if item.error:
                if is_unknown_command(item.error, action):
                    raise UnsupportedAction(item.error)
                raise DeviceError(item.error)
            return item.result or {}
        finally:
            with self.lock:
                self.pending.pop(identifier, None)

    def resolve(self, message):
        with self.lock:
            item = self.pending.get(message.get('id'))
        if item is None:
            return
        if message.get('ok') is True:
            item.result = message
        else:
            item.error = str(message.get('error') or 'App 设备执行失败')[:500]
        item.event.set()

    def public(self):
        with self.lock:
            return {key: value for key, value in self.record.items() if key != 'token'} | {
                'connected': self.connection is not None}


class DeviceLinkServer:
    def __init__(self, registry: Path, host='0.0.0.0', port=DEFAULT_PORT):
        self.registry = Path(registry)
        self.host, self.base_port = host, port
        self.lock = threading.RLock()
        self.devices = {}
        self._counter = 0
        self._pair_code = None
        self._pair_expires = 0.0
        self._server = None
        self._thread = None
        self._port = port
        self._running = False
        self._closing = False
        self._qr_cache = {}
        self._start_lock = threading.Lock()
        self._load()

    def _load(self):
        if not self.registry.exists():
            return
        try:
            data = json.loads(self.registry.read_text())
            for record in data.get('devices', []):
                if isinstance(record, dict) and DEVICE_ID.fullmatch(str(record.get('id', ''))) and isinstance(record.get('token'), str):
                    self.devices[record['id']] = LinkedDevice(self, record)
        except (OSError, ValueError):
            logging.getLogger(__name__).warning('device link registry is unreadable')

    def save(self):
        with self.lock:
            if self._closing:
                return
            records = [dict(item.record) for item in self.devices.values()]
            self.registry.parent.mkdir(parents=True, exist_ok=True)
            temp = self.registry.with_suffix('.tmp')
            temp.write_text(json.dumps({'devices': records}, ensure_ascii=False))
            os.chmod(temp, 0o600)
            temp.replace(self.registry)

    def has_devices(self):
        return bool(self.devices)

    def get(self, device_id):
        return self.devices.get(device_id)

    def next_id(self):
        with self.lock:
            self._counter += 1
            return self._counter

    def send(self, device, payload):
        with device.lock:
            connection = device.connection
        if connection is None:
            raise DeviceError('App 设备未连接')
        with device.send_lock:
            try:
                connection.send(json.dumps(payload, ensure_ascii=False))
            except Exception as exc:
                raise DeviceError('App 设备连接写入失败') from exc

    def start(self):
        with self._start_lock:
            if self._running:
                return
            last = None
            ports = [0] if self.base_port == 0 else range(self.base_port, self.base_port + 11)
            for port in ports:
                try:
                    server = serve(self._handle, self.host, port, max_size=MAX_MESSAGE,
                                   ping_interval=20, ping_timeout=20)
                except OSError as exc:
                    last = exc
                    continue
                self._server = server
                self._port = server.socket.getsockname()[1]
                self._running = True
                self._thread = threading.Thread(target=self._serve, name='device-link', daemon=True)
                self._thread.start()
                return
            raise DeviceError(f'无法启动 App 连接端口：{last}')

    def _serve(self):
        try:
            self._server.serve_forever()
        except Exception:
            logging.getLogger(__name__).exception('device link server stopped')
        finally:
            with self.lock:
                self._running = False

    def ensure_started(self):
        self.start()
        return self._port

    def close(self):
        self._closing = True
        with self.lock:
            pass
        server = self._server
        if server is not None:
            try:
                server.shutdown()
            except Exception:
                pass
        with self.lock:
            devices = list(self.devices.values())
        for device in devices:
            with device.lock:
                connection = device.connection
            if connection is not None:
                try:
                    connection.close()
                except Exception:
                    pass
        if self._thread is not None:
            self._thread.join(timeout=2)
        time.sleep(.2)

    @property
    def running(self):
        return self._running

    @property
    def port(self):
        return self._port

    def lan_address(self):
        return f'{_lan_ip()}:{self._port}'

    def new_pairing(self):
        self.ensure_started()
        with self.lock:
            self._pair_code = f'{secrets.randbelow(900000) + 100000}'
            self._pair_expires = time.time() + PAIR_TTL
            return self._pairing_payload(self._pair_code, self._pair_expires)

    def pairing(self):
        with self.lock:
            if self._pair_code and time.time() < self._pair_expires:
                return self._pairing_payload(self._pair_code, self._pair_expires)
        return None

    def _pairing_payload(self, code, expires):
        host = _lan_ip()
        port = self._port
        payload = 'playops://pair?' + urlencode({'host': host, 'port': port, 'code': code})
        key = (host, port, code)
        qr = self._qr_cache.get(key)
        if qr is None:
            qr = self._make_qr(payload)
            self._qr_cache = {key: qr}
        return {'code': code, 'expires_at': expires, 'host': host, 'port': port,
                'address': self.lan_address(), 'payload': payload, 'qr': qr}

    @staticmethod
    def _make_qr(payload):
        code = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M,
                             box_size=6, border=2)
        code.add_data(payload)
        code.make(fit=True)
        image = code.make_image(fill_color='#111710', back_color='#f7f8fa')
        buffer = io.BytesIO()
        image.save(buffer, format='PNG')
        return 'data:image/png;base64,' + base64.b64encode(buffer.getvalue()).decode()

    def snapshot(self):
        with self.lock:
            return {'running': self._running, 'host': _lan_ip(), 'port': self._port,
                    'address': self.lan_address() if self._running else f'{_lan_ip()}:{self.base_port}',
                    'pairing': self.pairing(), 'devices': [item.public() for item in self.devices.values()]}

    def remove(self, device_id):
        with self.lock:
            device = self.devices.pop(device_id, None)
        if device is None:
            raise ConfigError('App 设备不存在')
        with device.lock:
            connection = device.connection
        if connection is not None:
            try:
                connection.close()
            except Exception:
                pass
        self.save()

    def _handle(self, connection):
        device = None
        try:
            raw = connection.recv(timeout=15)
            message = json.loads(raw) if isinstance(raw, str) else json.loads(raw.decode())
            kind = message.get('type')
            if kind == 'pair':
                device = self._pair(connection, message)
            elif kind == 'auth':
                device = self._auth(connection, message)
            else:
                connection.send(json.dumps({'type': 'error', 'error': '需要配对或令牌'}))
                return
            if device is None:
                return
            for raw in connection:
                try:
                    message = json.loads(raw) if isinstance(raw, str) else json.loads(raw.decode())
                except ValueError:
                    continue
                if message.get('type') == 'result':
                    device.resolve(message)
        except Exception:
            pass
        finally:
            if device is not None:
                device.detach(connection)

    def _pair(self, connection, message):
        code = str(message.get('code', ''))
        with self.lock:
            expected = self._pair_code
            expires = self._pair_expires
        if not expected or time.time() > expires or not secrets.compare_digest(code, expected):
            self._send_plain(connection, {'type': 'error', 'error': '配对码无效或已过期'})
            return None
        info = message.get('device')
        if not isinstance(info, dict):
            self._send_plain(connection, {'type': 'error', 'error': '设备信息无效'})
            return None
        identifier = str(info.get('id', ''))
        if not DEVICE_ID.fullmatch(identifier):
            self._send_plain(connection, {'type': 'error', 'error': '设备 ID 无效'})
            return None
        token = secrets.token_urlsafe(32)
        record = dict(id=identifier, name=str(info.get('name') or info.get('model') or 'Android App')[:80],
                      model=str(info.get('model') or '')[:80], android=str(info.get('android') or '')[:40],
                      width=int(info.get('width') or 0), height=int(info.get('height') or 0),
                      versionCode=int(info.get('versionCode') or 0),
                      versionName=str(info.get('versionName') or '')[:32],
                      capabilities=[str(item)[:32] for item in (info.get('capabilities') or [])][:16],
                      token=token, last_seen=time.time())
        with self.lock:
            device = self.devices.get(identifier)
            if device is None:
                device = LinkedDevice(self, record)
                self.devices[identifier] = device
            else:
                device.record.update(record)
            self._pair_code = None
            self._pair_expires = 0.0
        device.attach(connection)
        self._send_plain(connection, {'type': 'paired', 'token': token, 'device_id': identifier})
        return device

    def _auth(self, connection, message):
        token = message.get('token')
        if not isinstance(token, str) or not token:
            self._send_plain(connection, {'type': 'error', 'error': '缺少令牌'})
            return None
        for device in list(self.devices.values()):
            if secrets.compare_digest(token, device.record['token']):
                info = message.get('device')
                if isinstance(info, dict) and info.get('id') == device.id:
                    with device.lock:
                        for key in ('name','model','android','versionName'):
                            if isinstance(info.get(key), str):
                                device.record[key] = info[key][:80]
                        for key in ('width','height','versionCode'):
                            if type(info.get(key)) is int and info[key] >= 0:
                                device.record[key] = info[key]
                        caps = info.get('capabilities')
                        if isinstance(caps, list) and all(isinstance(item, str) for item in caps):
                            device.record['capabilities'] = [item[:32] for item in caps[:16]]
                device.attach(connection)
                self._send_plain(connection, {'type': 'welcome', 'device_id': device.id})
                return device
        self._send_plain(connection, {'type': 'error', 'error': '令牌无效，请重新配对'})
        return None

    @staticmethod
    def _send_plain(connection, payload):
        try:
            connection.send(json.dumps(payload, ensure_ascii=False))
        except Exception:
            pass


class LanDevice:
    """Device protocol backed by the companion app; no shell escapes."""

    def __init__(self, linked: LinkedDevice):
        self.linked = linked
        self.identity = f'lan:{linked.id}'
        self.lock = threading.RLock()
        self._foreground = ''

    def _request(self, action, timeout=15, **params):
        return self.linked.request(action, timeout=timeout, **params)

    def screenshot(self):
        result = self._request('screenshot', timeout=20)
        try:
            png = base64.b64decode(result.get('png') or '')
            with Image.open(io.BytesIO(png)) as image:
                image.load()
                image_width, image_height = image.width, image.height
            width = int(result.get('width') or image_width)
            height = int(result.get('height') or image_height)
            if not png or width < 1 or height < 1 or image_width < 1:
                raise ValueError
        except (OSError, ValueError) as exc:
            raise DeviceError('App 返回了无效截图') from exc
        self._foreground = str(result.get('foreground') or '')
        return Frame(png, width, height, {'foreground': self._foreground})

    def tap(self, x, y):
        self._request('tap', timeout=10, x=int(x), y=int(y))

    def swipe(self, x1, y1, x2, y2, duration_ms, acceleration=0):
        acceleration = swipe_acceleration(acceleration)
        extra = {}
        if acceleration:
            if 'swipe_acceleration' not in self.capabilities:
                raise UnsupportedAction('当前 App 不支持加速滑动，请升级 PlayOps Link')
            extra['acceleration'] = acceleration
        self._request('swipe', timeout=10, x1=int(x1), y1=int(y1), x2=int(x2), y2=int(y2),
                      duration=int(duration_ms), **extra)

    def back(self):
        self._request('back', timeout=10)

    def input_text(self, text, *, input_kind=None):
        if 'input_text' not in self.capabilities:
            raise UnsupportedAction('当前 App 不支持直接输入文本，请升级 PlayOps Link')
        if input_kind is not None:
            from .identity_input import IDENTITY_KINDS, normalize_identity
            if input_kind not in IDENTITY_KINDS or 'identity_input' not in self.capabilities:
                raise UnsupportedAction('当前 App 不支持实名信息输入，请升级 PlayOps Link')
            try:
                text = normalize_identity(input_kind, text)
            except ConfigError:
                raise UnsupportedAction('实名信息格式无效，未发送文本') from None
            try:
                self._request('input_text', timeout=10, text=text, input_kind=input_kind)
            except DeviceError as exc:
                if str(exc) == '文本未填写，请先聚焦非密码输入框':
                    raise UnsupportedAction(str(exc)) from None
                raise DeviceError('实名信息输入结果未确认，请在设备中核实后继续') from None
            return
        if not isinstance(text, str) or not re.fullmatch(r'(?:\+?[0-9]{5,15}|[0-9]{4})', text):
            raise UnsupportedAction('当前文本输入仅支持用户提供的手机号或数字短信验证码')
        self._request('input_text', timeout=10, text=text)

    def accessibility_nodes(self, limit=80):
        result = self._request('nodes', timeout=15, limit=min(80, max(1, int(limit))))
        nodes = result.get('nodes', [])
        return nodes if isinstance(nodes, list) else []

    @property
    def capabilities(self):
        return set(self.linked.record.get('capabilities') or [])

    def home(self):
        if 'home' not in self.capabilities:
            raise UnsupportedAction('当前 App 版本不支持 home，请升级 PlayOps Link 或改用 back/launch')
        try:
            self._request('home', timeout=10)
        except DeviceError as exc:
            if is_unknown_command(str(exc), 'home'):
                raise UnsupportedAction('当前 App 版本不支持 home，请升级 PlayOps Link 或改用 back/launch') from exc
            raise

    def update(self, apk_base64, version_code, version_name):
        if 'update' not in self.capabilities:
            raise UnsupportedAction('当前 App 版本过旧，无法通过 Wi-Fi 自更新；请用 ADB 安装一次新版')
        return self._request('update', timeout=180, apk=apk_base64,
                             versionCode=int(version_code), versionName=str(version_name))

    def launch(self, package):
        self._request('launch', timeout=15, package=package)

    def installed_packages(self):
        result = self._request('apps', timeout=25)
        packages = result.get('packages')
        return [str(item) for item in packages] if isinstance(packages, list) else []

    def foreground_package(self):
        result = self._request('foreground', timeout=10)
        package = result.get('package')
        return package if isinstance(package, str) and package else None

    def _device(self):
        return self

    def _run(self, *args):
        parts = [part.decode() if isinstance(part, bytes) else str(part) for part in args]
        if parts[:3] == ['exec-out', 'screencap', '-p']:
            return self.screenshot().png
        if parts[:3] == ['shell', 'input', 'tap'] and len(parts) == 5:
            self.tap(int(parts[3]), int(parts[4]))
            return b''
        if parts[:3] == ['shell', 'input', 'swipe'] and len(parts) == 8:
            self.swipe(*(int(value) for value in parts[3:]))
            return b''
        if parts[:4] == ['shell', 'input', 'keyevent', '4']:
            self.back()
            return b''
        if parts[:4] == ['shell', 'input', 'keyevent', '3']:
            self.home()
            return b''
        if parts[:2] == ['shell', 'monkey']:
            if '-p' in parts:
                index = parts.index('-p')
                if index + 1 < len(parts):
                    self.launch(parts[index + 1])
                    return b''
            raise DeviceError('App 设备不支持该启动命令')
        if parts[:4] == ['shell', 'pm', 'list', 'packages']:
            packages = self.installed_packages()
            return '\n'.join(f'package:{item}' for item in packages).encode()
        if parts[:2] == ['shell', 'dumpsys'] and any(part in parts for part in ('window', 'activity')):
            package = self.linked.request('foreground', timeout=10).get('package') or ''
            if package:
                return f'mCurrentFocus=Window{{u0 {package}/{package}.MainActivity}}'.encode()
            return b''
        if parts[:2] == ['shell', 'settings'] or parts[:2] == ['shell', 'wm']:
            return b''
        raise DeviceError('App 设备不支持该底层命令')

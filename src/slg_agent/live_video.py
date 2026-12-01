"""Shared scrcpy H.264 transport; model screenshots remain on the device API."""
from __future__ import annotations

import hashlib
import json
import secrets
import socket
import struct
import subprocess
import tempfile
import threading
import time
from collections import deque
from pathlib import Path

from .adb_runtime import process_options
from .device import ADBDevice
from .errors import DeviceError

CONFIG_FLAG = 1 << 63
KEY_FLAG = 1 << 62
MAX_PACKET = 8 * 1024 * 1024


def packet_header(data):
    flags, size = struct.unpack('>QI', data)
    if not 0 < size <= MAX_PACKET:
        raise DeviceError('视频数据包大小无效')
    return flags, size


class VideoHub:
    def __init__(self, device, bundle=None):
        self.device = device
        self.bundle = bundle or Path(__file__).parent / 'vendor/scrcpy'
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.thread = None
        self.viewers = 0
        self.last_viewer = 0
        self.sequence = 0
        self.config = None
        self.packets = deque(maxlen=180)
        self.buffer_bytes = 0
        self.error = None
        self.width = self.height = 0
        self.native_width = self.native_height = 0
        self.samples = deque(maxlen=90)

    def subscribe(self):
        with self.lock:
            self.viewers += 1
            self.last_viewer = time.monotonic()
            if self.thread is None or not self.thread.is_alive():
                self.stop.clear()
                self.error = None
                self.config = None
                self.packets.clear()
                self.buffer_bytes = 0
                self.width = self.height = 0
                self.thread = threading.Thread(target=self._loop, daemon=True, name='h264-stream')
                self.thread.start()

    def unsubscribe(self):
        with self.lock:
            self.viewers = max(0, self.viewers - 1)
            self.last_viewer = time.monotonic()

    def active(self):
        with self.lock:
            return bool(self.viewers and self.width and not self.error and self.thread and self.thread.is_alive())

    def _expired(self):
        return self.stop.is_set() or (not self.viewers and time.monotonic() - self.last_viewer > 10)

    def _read(self, sock, count):
        data = bytearray()
        while len(data) < count:
            if self._expired():
                raise EOFError()
            try:
                chunk = sock.recv(count - len(data))
            except socket.timeout:
                continue
            if not chunk:
                raise DeviceError('手机视频连接已断开')
            data.extend(chunk)
        return bytes(data)

    def _append(self, flags, payload):
        with self.lock:
            self.sequence += 1
            packet = struct.pack('>QI', flags, len(payload)) + payload
            if flags & CONFIG_FLAG:
                self.config = packet
                self.packets.clear()
                self.buffer_bytes = 0
            else:
                if len(self.packets) == self.packets.maxlen:
                    self.buffer_bytes -= len(self.packets[0][1])
                self.packets.append((self.sequence, packet, bool(flags & KEY_FLAG)))
                self.buffer_bytes += len(packet)
                while self.buffer_bytes > 16 * 1024 * 1024 and len(self.packets) > 1:
                    self.buffer_bytes -= len(self.packets.popleft()[1])
                self.samples.append(time.monotonic())

    def batch(self, after):
        with self.lock:
            packets = list(self.packets)
            reset = after is None or (packets and after < packets[0][0] - 1)
            if reset:
                keyframes = [i for i, p in enumerate(packets) if p[2]]
                if not keyframes or not self.config:
                    return after, [], False
                packets = packets[keyframes[-1]:]
                result = [self.config] + [p[1] for p in packets]
            else:
                packets = [p for p in packets if p[0] > after]
                result = [p[1] for p in packets]
            return packets[-1][0] if packets else after, result, reset

    def info(self):
        with self.lock:
            fps = (len(self.samples)-1)/(self.samples[-1]-self.samples[0]) if len(self.samples)>1 else 0
            return dict(transport='scrcpy-h264', width=self.width, height=self.height,
                        native_width=self.native_width, native_height=self.native_height,
                        max_fps=30, fps=round(fps, 1), error=self.error)

    def _loop(self):
        process = sock = adb_device = port = None
        try:
            manifest = json.loads((self.bundle / 'manifest.json').read_text())
            server = self.bundle / 'scrcpy-server'
            if server.stat().st_size != manifest['size'] or hashlib.sha256(server.read_bytes()).hexdigest() != manifest['sha256']:
                raise DeviceError('内置视频组件校验失败')
            with self.device.lock:
                inner = self.device.inner
                transport = inner._device() if hasattr(inner, '_device') else inner
                adb_device = ADBDevice(transport.serial, transport.adb, timeout=20)
                frame = self.device.screenshot()
                self.native_width, self.native_height = frame.width, frame.height
            adb_device._run('push', str(server), '/data/local/tmp/playops-scrcpy-server.jar')
            scid = secrets.token_hex(4)
            scid = f'{int(scid, 16) & 0x7fffffff:08x}'
            port = adb_device._run('forward', 'tcp:0', f'localabstract:scrcpy_{scid}').decode().strip()
            if not port.isdigit():
                raise DeviceError('无法创建手机视频转发通道')
            args = [adb_device.adb, '-s', adb_device.serial, 'shell',
                    'CLASSPATH=/data/local/tmp/playops-scrcpy-server.jar', 'app_process', '/',
                    'com.genymobile.scrcpy.Server', manifest['version'], f'scid={scid}',
                    'log_level=warn', 'audio=false', 'control=false', 'cleanup=true',
                    'video_codec=h264', 'max_size=1280', 'max_fps=30', 'video_bit_rate=4000000',
                    'tunnel_forward=true', 'send_device_meta=false', 'send_frame_meta=true',
                    'send_codec_meta=true', 'send_dummy_byte=true',
                    'video_codec_options=i-frame-interval=1']
            with tempfile.TemporaryFile() as log:
                process = subprocess.Popen(args, stdout=log, stderr=log, **process_options())
                deadline = time.monotonic()+20
                while not self.stop.is_set() and time.monotonic()<deadline:
                    if process.poll() is not None:
                        log.seek(0)
                        raise DeviceError('手机视频服务启动失败：' + log.read().decode(errors='replace')[-500:])
                    candidate = None
                    try:
                        candidate = socket.create_connection(('127.0.0.1', int(port)), timeout=.5)
                        candidate.settimeout(.5)
                        if candidate.recv(1) == b'\0':
                            sock = candidate
                            break
                    except OSError:
                        pass
                    if candidate:
                        candidate.close()
                    time.sleep(.1)
                if sock is None:
                    raise DeviceError('手机视频连接超时')
                sock.settimeout(1)
                codec, self.width, self.height = struct.unpack('>III', self._read(sock, 12))
                if codec != 0x68323634 or not 0 < self.width <= 8192 or not 0 < self.height <= 8192:
                    raise DeviceError('手机未返回有效的 H.264 视频')
                while not self._expired():
                    flags, size = packet_header(self._read(sock, 12))
                    self._append(flags, self._read(sock, size))
        except EOFError:
            pass
        except Exception as exc:
            if not self.stop.is_set():
                with self.lock:
                    self.error = str(exc)[:700]
        finally:
            if sock:
                sock.close()
            if process and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            if adb_device and port:
                try:
                    adb_device._run('forward', '--remove', f'tcp:{port}')
                except DeviceError:
                    pass

    def close(self):
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=25)

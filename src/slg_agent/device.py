from __future__ import annotations

import io
import base64
import json
import shutil
import subprocess
import re
import shlex
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from PIL import Image, ImageDraw

from .errors import DeviceError, UnsupportedAction
from .gestures import swipe_acceleration
from .adb_runtime import ADBRuntime, process_options
from .identity_input import IDENTITY_KINDS, normalize_identity
from .errors import ConfigError


@dataclass
class Frame:
    png: bytes
    width: int
    height: int
    metadata: dict = field(default_factory=dict)


class Device(Protocol):
    identity: str

    def screenshot(self) -> Frame: ...
    def tap(self, x: int, y: int) -> None: ...
    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int, acceleration: float = 0) -> None: ...
    def back(self) -> None: ...
    def home(self) -> None: ...
    def input_text(self, text: str, *, input_kind=None) -> None: ...
    def launch(self, package: str) -> None: ...


class ADBDevice:
    def foreground_package(self):
        from .game_identity import foreground_package

        for source, section in [('activity', 'activities'), ('window', 'windows')]:
            package = foreground_package(self._run('shell', 'dumpsys', source, section).decode(errors='replace'))
            if package:
                return package
        return None

    """Every invocation targets an explicit serial; no model-generated shell commands."""

    def __init__(self, serial: str, adb: str | None = None, timeout: float = 15, keep_awake: bool = False, display_settings_path: Path | None = None):
        if not serial or serial.startswith("-"):
            raise DeviceError("An explicit, valid ADB serial is required")
        self.serial, self.adb, self.timeout = serial, adb or ADBRuntime().ensure(), timeout
        self.identity = f"adb:{serial}"
        self.keep_awake = keep_awake
        self._display_settings = None
        self.display_settings_path = display_settings_path
        if not shutil.which(self.adb):
            raise DeviceError("指定的 ADB 可执行文件不可用")

    def _run(self, *args: str) -> bytes:
        try:
            p = subprocess.run([self.adb, "-s", self.serial, *args], capture_output=True, timeout=self.timeout, **process_options())
        except (OSError, subprocess.TimeoutExpired) as e:
            raise DeviceError(f"ADB command failed: {e}") from e
        if p.returncode:
            raise DeviceError(p.stderr.decode(errors="replace").strip()[:500])
        return p.stdout

    def ensure_awake(self):
        if not self.keep_awake or self._display_settings is not None:
            return
        settings = {}
        for namespace, key in [("system", "screen_off_timeout"), ("global", "stay_on_while_plugged_in")]:
            value = self._run("shell", "settings", "get", namespace, key).decode().strip()
            if value != "null" and not value.isdigit():
                raise DeviceError("无法读取手机屏幕休眠设置")
            settings[(namespace, key)] = value
        if self.display_settings_path:
            if self.display_settings_path.exists():
                saved = json.loads(self.display_settings_path.read_text())
                settings = {(namespace, key): value for namespace, key, value in saved}
            else:
                self.display_settings_path.parent.mkdir(parents=True, exist_ok=True)
                self.display_settings_path.write_text(json.dumps([[ns, key, value] for (ns, key), value in settings.items()]))
        self._display_settings = settings
        try:
            self._run("shell", "settings", "put", "system", "screen_off_timeout", "2147483647")
            self._run("shell", "svc", "power", "stayon", "true")
            self._run("shell", "input", "keyevent", "224")
        except DeviceError:
            self.close()
            raise

    def close(self):
        settings = self._display_settings
        if settings is None:
            return
        restored = True
        for (namespace, key), value in settings.items():
            try:
                if value == "null":
                    self._run("shell", "settings", "delete", namespace, key)
                else:
                    self._run("shell", "settings", "put", namespace, key, value)
            except DeviceError:
                restored = False
        if restored and self.display_settings_path:
            self.display_settings_path.unlink(missing_ok=True)
        self._display_settings = None

    def screenshot(self) -> Frame:
        self.ensure_awake()
        png = self._run("exec-out", "screencap", "-p")
        try:
            with Image.open(io.BytesIO(png)) as image:
                image.load()
                if image.format != "PNG" or image.width < 1 or image.height < 1:
                    raise ValueError("invalid screenshot")
                return Frame(png, image.width, image.height)
        except (OSError, ValueError) as e:
            raise DeviceError("ADB returned an invalid screenshot") from e

    def tap(self, x: int, y: int) -> None:
        self._run("shell", "input", "tap", str(x), str(y))

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int, acceleration: float = 0) -> None:
        acceleration = swipe_acceleration(acceleration)
        if acceleration:
            if type(duration_ms) is not int or not 50 <= duration_ms <= 5000:
                raise DeviceError('加速滑动时长必须为 50 到 5000 毫秒')
            if any(type(value) is not int or value < 0 for value in (x1, y1, x2, y2)):
                raise DeviceError('加速滑动坐标无效')
            result = self._run('shell', 'am', 'broadcast', '--receiver-foreground',
                '-n', 'com.playops.link/.GestureReceiver', '-a', 'com.playops.link.ACCELERATED_SWIPE',
                '--ei', 'x1', str(x1), '--ei', 'y1', str(y1), '--ei', 'x2', str(x2), '--ei', 'y2', str(y2),
                '--ei', 'duration', str(duration_ms), '--ef', 'acceleration', str(acceleration)).decode(errors='replace')
            if 'PLAYOPS_GESTURE_OK' in result:
                return
            if 'PLAYOPS_GESTURE_FAILED' in result:
                raise DeviceError('加速滑动结果未确认，请观察设备后继续')
            raise UnsupportedAction('加速滑动未执行，请安装新版 PlayOps Link 并开启无障碍服务')
        self._run("shell", "input", "swipe", *map(str, (x1, y1, x2, y2, duration_ms)))

    def back(self) -> None:
        self._run("shell", "input", "keyevent", "4")

    def home(self) -> None:
        self._run("shell", "input", "keyevent", "3")

    def _input_hierarchy(self):
        # Keep input verification separate from detector dumps and reject failed dumps
        # even when Android reports exit status zero, which otherwise reads stale XML.
        path = '/sdcard/playops-input.xml'
        result = self._run('shell', 'uiautomator', 'dump', path)
        if not any(marker + path.encode() in result for marker in
                   (b'UI hierchary dumped to: ', b'UI hierarchy dumped to: ')):
            raise DeviceError('当前输入框读取失败')
        return ET.fromstring(self._run('shell', 'cat', path))

    @staticmethod
    def _normalized_input(text):
        return re.sub(r'[()\s-]', '', text)

    @staticmethod
    def _updated_input(root, original):
        nodes = [node for node in root.iter('node')
                 if node.get('class', '').endswith('EditText') and node.get('password') != 'true']
        keys = ('package', 'resource-id') if original.get('resource-id') else ('package', 'bounds')
        identity = {key: original.get(key) for key in keys if original.get(key)}
        if identity:
            matches = [node for node in nodes if all(node.get(key) == value for key, value in identity.items())]
        else:
            matches = [node for node in nodes if node.get('focused') == 'true']
        return matches[0] if len(matches) == 1 else None

    def _focused_input(self):
        root = None
        for attempt in range(3):
            try:
                root = self._input_hierarchy()
                break
            except (DeviceError, ET.ParseError):
                if attempt < 2:
                    time.sleep(.3)
        if root is None:
            raise UnsupportedAction('无法核对当前输入框，请先点击需要填写的输入框') from None
        node = next((node for node in root.iter('node') if node.get('focused') == 'true'
                     and node.get('class', '').endswith('EditText')), None)
        if node is None or node.get('password') == 'true':
            raise UnsupportedAction('当前焦点不在可填写的非密码输入框，未发送文本')
        if len(node.get('text', '')) > 64:
            raise UnsupportedAction('当前输入框已有较长内容，请在设备中确认后再填写')
        return node

    @classmethod
    def _input_matches(cls, actual, expected, input_kind=None):
        return actual == expected if input_kind in IDENTITY_KINDS else cls._normalized_input(actual) == expected

    def _verify_input(self, node, text, input_kind=None):
        readable = False
        for attempt in range(3):
            try:
                updated = self._updated_input(self._input_hierarchy(), node)
                readable = readable or updated is not None
                if updated is not None and self._input_matches(updated.get('text', ''), text, input_kind):
                    return
            except (DeviceError, ET.ParseError):
                pass
            if attempt < 2:
                time.sleep(.3)
        detail = '输入框回读不匹配' if readable else '连续 3 次无法回读原输入框'
        raise DeviceError('文本输入结果未确认：'+detail+'，请在设备中核实后继续') from None

    def paste_text(self, text, clipboard, *, input_kind=None):
        """Paste one authorized value using a caller-owned device clipboard context."""
        if input_kind in IDENTITY_KINDS:
            try:
                text = normalize_identity(input_kind, text)
            except ConfigError:
                raise UnsupportedAction('实名信息格式无效，未粘贴文本') from None
        elif input_kind is not None or not isinstance(text, str) or not re.fullmatch(r'(?:\+?[0-9]{5,15}|[0-9]{4})', text):
            raise UnsupportedAction('当前文本粘贴仅支持用户提供的手机号、短信验证码及已授权的实名字段')
        node = self._focused_input()
        if self._input_matches(node.get('text', ''), text, input_kind):
            return
        with clipboard(text):
            # Clipboard synchronization can take time. Recheck the same field before editing.
            try:
                current = self._updated_input(self._input_hierarchy(), node)
            except (DeviceError, ET.ParseError):
                current = None
            if current is None or current.get('focused') != 'true':
                raise UnsupportedAction('输入框焦点已变化，未粘贴文本') from None
            previous = current.get('text', '')
            if self._input_matches(previous, text, input_kind):
                return
            if len(previous) > 64:
                raise UnsupportedAction('当前输入框已有较长内容，未粘贴文本')
            try:
                if previous:
                    self._run('shell', 'input', 'keyevent', '123')
                    self._run('shell', 'input', 'keyevent', *(['67']*len(previous)))
                self._run('shell', 'input', 'keyevent', '279')  # Android KEYCODE_PASTE.
            except DeviceError:
                pass  # Verify only; a lost reply must never trigger another paste.
            self._verify_input(node, text, input_kind)

    def input_text(self, text: str, *, input_kind=None) -> None:
        if input_kind in IDENTITY_KINDS:
            try:
                text = normalize_identity(input_kind, text)
            except ConfigError:
                raise UnsupportedAction('实名信息格式无效，未发送文本') from None
            encoded = base64.b64encode(text.encode('utf-8')).decode('ascii')
            try:
                result = self._run('shell', 'am', 'broadcast', '--receiver-foreground',
                    '-n', 'com.playops.link/.TextInputReceiver', '-a', 'com.playops.link.INPUT_TEXT',
                    '--es', 'input_kind', input_kind, '--es', 'text_base64', encoded).decode(errors='replace')
            except DeviceError:
                raise DeviceError('实名信息输入结果未确认，请在设备中核实后继续') from None
            if 'PLAYOPS_INPUT_OK' in result:
                return
            if 'PLAYOPS_INPUT_UNCERTAIN' in result:
                raise DeviceError('实名信息输入结果未确认，请在设备中核实后继续')
            if any(marker in result for marker in ('PLAYOPS_INPUT_NOT_APPLIED', 'PLAYOPS_INPUT_UNAVAILABLE',
                                                   'Permission Denial', 'Permission denied')) or re.search(r'Broadcast completed: result=0\s*$', result):
                raise UnsupportedAction('实名信息未填写，请确认新版 PlayOps Link 已安装、无障碍服务已开启且输入框已聚焦')
            raise DeviceError('实名信息输入结果未确认，请在设备中核实后继续')
        if input_kind is not None:
            raise UnsupportedAction('不支持的文本输入类型')
        if not isinstance(text, str) or not re.fullmatch(r'(?:\+?[0-9]{5,15}|[0-9]{4})', text):
            raise UnsupportedAction('当前设备文本输入仅支持用户提供的手机号或数字短信验证码')
        node = self._focused_input()
        previous = node.get('text', '')
        if self._normalized_input(previous) == text:
            return
        try:
            if previous:
                self._run('shell', 'input', 'keyevent', '123')
                self._run('shell', 'input', 'keyevent', *(['67']*len(previous)))
            self._run('shell', 'input', 'text', shlex.quote(text))
        except DeviceError:
            # A lost response may follow successful input. Verify without replaying it.
            pass
        self._verify_input(node, text)

    def accessibility_nodes(self, limit=80):
        """Return bounded clickable Android nodes with native-pixel bounds."""
        self._run("shell", "uiautomator", "dump", "/sdcard/window.xml")
        data = self._run("shell", "cat", "/sdcard/window.xml")
        try:
            root = ET.fromstring(data)
        except ET.ParseError as exc:
            raise DeviceError('Android 无障碍节点 XML 无效') from exc
        nodes = []
        for node in root.iter('node'):
            editable = node.attrib.get('class','').endswith('EditText')
            if node.attrib.get('clickable') != 'true' and not editable:
                continue
            match = re.fullmatch(r'\[(\d+),(\d+)\]\[(\d+),(\d+)\]', node.attrib.get('bounds', ''))
            if not match:
                continue
            left, top, right, bottom = map(int, match.groups())
            text = (node.attrib.get('text') or node.attrib.get('content-desc') or '').strip()
            protected = node.attrib.get('password') == 'true'
            if protected:
                text = '[受保护输入框]'
            nodes.append(dict(text=text[:120], class_name=node.attrib.get('class', '')[:120],
                              resource_id=node.attrib.get('resource-id', '')[:160],
                              bounds=[left, top, right, bottom], clickable=True,editable=editable,
                              focused=node.attrib.get('focused')=='true',password=protected))
            if len(nodes) >= limit:
                break
        return nodes

    def launch(self, package: str) -> None:
        self._run("shell", "monkey", "-p", package, "-c", "android.intent.category.LAUNCHER", "1")


class DemoDevice:
    """Deterministic SLG simulator for integration checks, not a real-game adapter."""

    identity = "demo:slg"
    boxes = {
        "city": (.02, .02, .98, .12),
        "daily_tab": (.05, .18, .45, .29),
        "alliance_tab": (.55, .18, .95, .29),
        "queues_tab": (.05, .34, .45, .45),
        "world_tab": (.55, .34, .95, .45),
        "claim": (.15, .58, .85, .68),
        "help": (.15, .58, .85, .68),
        "build": (.15, .50, .85, .59),
        "train": (.15, .65, .85, .74),
        "gather": (.15, .58, .85, .68),
        "daily_done": (.15, .78, .85, .86),
        "help_done": (.15, .78, .85, .86),
        "build_busy": (.15, .50, .85, .59),
        "train_busy": (.15, .65, .85, .74),
        "march_busy": (.15, .78, .85, .86),
    }

    def __init__(self, state_path: Path | None = None):
        self.state_path = state_path
        self.state = {"screen": "city", "daily_done": False, "help_done": False,
                      "build_busy": False, "train_busy": False, "march_busy": False}
        self.actions: list[tuple] = []
        if state_path and state_path.exists():
            self.state.update(json.loads(state_path.read_text()))

    def _save(self):
        if self.state_path:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.state_path.with_suffix(".tmp")
            temp.write_text(json.dumps(self.state))
            temp.replace(self.state_path)

    def visible(self) -> set[str]:
        screen = self.state["screen"]
        out = {screen}
        if screen == "city":
            out |= {"daily_tab", "alliance_tab", "queues_tab", "world_tab"}
        if screen == "daily":
            out.add("daily_done" if self.state["daily_done"] else "claim")
        if screen == "alliance":
            out.add("help_done" if self.state["help_done"] else "help")
        if screen == "queues":
            out |= {"build_busy" if self.state["build_busy"] else "build",
                    "train_busy" if self.state["train_busy"] else "train"}
        if screen == "world":
            out.add("march_busy" if self.state["march_busy"] else "gather")
        return out

    def screenshot(self) -> Frame:
        from .game_scene import render_scene
        flags = tuple(bool(self.state[k]) for k in ["daily_done", "help_done", "build_busy", "train_busy", "march_busy"])
        png = render_scene(self.state["screen"], flags)
        return Frame(png, 540, 960, {"visible": self.visible()})

    def tap(self, x: int, y: int) -> None:
        self.actions.append(("tap", x, y))
        for name in self.visible():
            b = self.boxes.get(name)
            if b and b[0] <= x / 540 <= b[2] and b[1] <= y / 960 <= b[3]:
                if name.endswith("_tab"):
                    self.state["screen"] = {"daily_tab": "daily", "alliance_tab": "alliance",
                                            "queues_tab": "queues", "world_tab": "world"}[name]
                elif name in {"claim", "help", "build", "train", "gather"}:
                    self.state[{"claim": "daily_done", "help": "help_done", "build": "build_busy",
                                "train": "train_busy", "gather": "march_busy"}[name]] = True
                self._save()
                return

    def back(self) -> None:
        self.actions.append(("back",))
        self.state["screen"] = "city"
        self._save()

    def home(self) -> None:
        self.actions.append(("home",))
        self.state["screen"] = "city"
        self._save()

    def launch(self, package: str) -> None:
        self.actions.append(("launch", package))
        self.state["screen"] = "city"
        self._save()

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration_ms: int, acceleration: float = 0) -> None:
        acceleration = swipe_acceleration(acceleration)
        self.actions.append(("swipe", x1, y1, x2, y2, duration_ms, acceleration) if acceleration
                            else ("swipe", x1, y1, x2, y2, duration_ms))

    def input_text(self, text: str, *, input_kind=None) -> None:
        self.actions.append(('input_text', len(text)))


from __future__ import annotations

import io
import logging
import json
import os
import plistlib
import socket
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from functools import lru_cache
from contextlib import contextmanager
from pathlib import Path

from PIL import Image

from .adb_runtime import process_options
from .device import ADBDevice, Frame
from .errors import DeviceError, UnsupportedAction
from .gestures import swipe_acceleration, swipe_progress


@lru_cache(maxsize=1)
def _android_grpc_types():
    try:
        import grpc
        from google.protobuf import descriptor_pool, message_factory
        from google.protobuf.empty_pb2 import Empty
        from google.protobuf.descriptor_pb2 import FileDescriptorSet
        pool = descriptor_pool.Default()
        descriptor_set = FileDescriptorSet.FromString(
            (Path(__file__).parent / "vendor/emulator/controller.pb").read_bytes())
        for file_descriptor in descriptor_set.file:
            try:
                pool.AddSerializedFile(file_descriptor.SerializeToString())
            except TypeError:
                if file_descriptor.name != "google/protobuf/empty.proto":
                    raise
        classes = {name: message_factory.GetMessageClass(descriptor_pool.Default().FindMessageTypeByName(
            f"android.emulation.control.{name}")) for name in ("ImageFormat", "Image", "Touch", "TouchEvent", "KeyboardEvent", "ClipData")}
        classes["Empty"] = Empty
        return grpc, classes
    except (ImportError, OSError, ValueError) as exc:
        raise DeviceError("Android Emulator 原生控制依赖不可用") from exc


def _run(args: list[str], timeout: float = 20, env=None) -> bytes:
    try:
        p = subprocess.run(args, capture_output=True, timeout=timeout, env=env)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise DeviceError(f"模拟器命令执行失败: {exc}") from exc
    if p.returncode:
        raise DeviceError(p.stderr.decode(errors="replace").strip()[:500] or "模拟器命令失败")
    return p.stdout


class AndroidEmulatorDevice:
    """Managed Android Emulator session with a streamed in-app device surface."""

    _start_lock = threading.Lock()

    def __init__(self, avd: str, adb: str, emulator: str | None = None, timeout: float = 120, read_only: bool = False, sdk_root=None, avd_home=None, reuse_running: bool = False):
        if not avd or avd.startswith("-"):
            raise DeviceError("必须指定 Android AVD 名称")
        self.avd = avd
        self.power_enabled = True
        self.read_only = read_only
        self.reuse_running = reuse_running
        self._attached_instance = None
        self.env = os.environ.copy()
        if sdk_root:
            self.env.update(ANDROID_HOME=str(sdk_root), ANDROID_SDK_ROOT=str(sdk_root))
        if avd_home:
            self.env["ANDROID_AVD_HOME"] = str(avd_home)
        sdk = Path(sdk_root or os.getenv("ANDROID_HOME") or os.getenv("ANDROID_SDK_ROOT") or android_sdk())
        emulator_binary = "emulator.exe" if os.name == "nt" else "emulator"
        self.emulator = emulator or shutil.which("emulator") or str(sdk / "emulator" / emulator_binary)
        if not Path(self.emulator).is_file():
            raise DeviceError("未找到 Android Emulator，请安装 Android SDK Emulator")
        self.timeout = timeout
        self.process: subprocess.Popen | None = None
        self._log = None
        self.adb = adb
        self.serial = "emulator-5554"
        self.grpc_port: int | None = None
        self.grpc_token: str | None = None
        self.grpc_channel = None
        self.grpc_metadata = ()
        self.identity = f"android-emulator:{avd}"
        self.adb_device: ADBDevice | None = None

    def start(self) -> None:
        with self._start_lock:
            if not self.power_enabled:
                raise DeviceError('模拟器已关机，请在添加设备中开机')
            if self.process and self.process.poll() is None and self.grpc_channel:
                return
            if self._attached_instance and self._pid_alive(self._attached_instance['pid']):
                if self._running_instance() != self._attached_instance:
                    raise DeviceError('运行中模拟器的进程身份已变化，未重新启动')
                if self.grpc_channel is None:
                    self._connect_grpc(time.monotonic() + min(self.timeout, 10))
                return
            self.close()
            if self._attach_running():
                return
            avds = _run([self.emulator, "-list-avds"], env=self.env).decode().splitlines()
            if self.avd not in avds:
                raise DeviceError("指定的 Android AVD 不存在")
            port = next((p for p in range(5554, 5680, 2) if self._port_free(p) and self._port_free(p + 1)), None)
            if port is None:
                raise DeviceError("没有可用的 Android Emulator 端口")
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                self.grpc_port = probe.getsockname()[1]
            self.serial = f"emulator-{port}"
            args = [self.emulator, "-avd", self.avd, "-port", str(port), "-grpc", str(self.grpc_port),
                    "-grpc-use-token", "-no-snapshot-save", "-no-window", "-no-audio"]
            if self.read_only:
                args.append("-read-only")
            self._log = tempfile.TemporaryFile()
            self.process = subprocess.Popen(args, stdout=self._log, stderr=self._log, env=self.env,
                                            **process_options())
            deadline = time.monotonic() + self.timeout
            device = ADBDevice(self.serial, self.adb, timeout=3)
            try:
                while time.monotonic() < deadline:
                    if self.process.poll() is not None:
                        self._log.seek(0)
                        detail = self._log.read().decode(errors="replace")
                        if "Not enough space to create userdata partition" in detail:
                            line = next(line for line in detail.splitlines() if "Not enough space to create userdata partition" in line)
                            raise DeviceError("Android 模拟器数据分区空间不足：" + line.split("FATAL", 1)[-1].strip(" |"))
                        fatal = [line for line in detail.splitlines() if "FATAL" in line or "ERROR" in line]
                        raise DeviceError("Android Emulator 启动失败：" + (fatal[-1][-500:] if fatal else "请检查系统镜像和虚拟化配置"))
                    try:
                        boot_completed = device._run("shell", "getprop", "sys.boot_completed").strip() == b"1"
                    except DeviceError:
                        boot_completed = False
                    if boot_completed:
                        self._connect_grpc(deadline)
                        device.timeout = 15
                        self.adb_device = device
                        return
                    time.sleep(.3)
                raise DeviceError("Android Emulator 启动超时")
            except Exception:
                self.close()
                raise

    @staticmethod
    def _port_free(port):
        try:
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False

    @staticmethod
    def _pid_alive(pid):
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True

    def _running_folders(self):
        return list(dict.fromkeys([
            Path(self.env.get('TMPDIR', tempfile.gettempdir())) / 'avd/running',
            Path(tempfile.gettempdir()) / 'avd/running',
            Path.home() / 'Library/Caches/TemporaryItems/avd/running',
            Path(self.env.get('XDG_RUNTIME_DIR', tempfile.gettempdir())) / 'avd/running',
            Path.home() / '.android/avd/running',
        ]))

    @staticmethod
    def _read_instance_info(path):
        text = path.read_text()
        return {key.strip(): value.strip() for key, value in
                (line.split('=', 1) for line in text.splitlines() if '=' in line)}

    def _running_instance(self):
        if not self.reuse_running or self.read_only:
            return None
        avd_home = Path(self.env.get('ANDROID_AVD_HOME') or Path.home() / '.android/avd')
        directory = avd_home / f'{self.avd}.avd'
        try:
            avd_info = self._read_instance_info(avd_home / f'{self.avd}.ini')
            if avd_info.get('path'):
                directory = Path(avd_info['path'])
        except OSError:
            pass
        for folder in self._running_folders():
            for path in folder.glob('pid_*.ini'):
                try:
                    pid = int(path.stem.removeprefix('pid_'))
                    info = self._read_instance_info(path)
                    if (pid <= 0 or info.get('avd.id') != self.avd
                            or not info.get('avd.dir') or Path(info['avd.dir']).resolve() != directory.resolve()
                            or not self._pid_alive(pid)):
                        continue
                    if '"-read-only"' in info.get('cmdline', '') or ' -read-only' in info.get('cmdline', ''):
                        continue
                    try:
                        port = int(info.get('port.serial', '0'))
                        grpc_port = int(info.get('grpc.port', '0'))
                    except ValueError as exc:
                        raise DeviceError('同一 AVD 已有运行进程，但控制端口无效；未启动重复实例') from exc
                    if not (1024 <= port < 65535 and port % 2 == 0 and 0 < grpc_port < 65536 and info.get('grpc.token')):
                        raise DeviceError('同一 AVD 已有运行进程，但控制通道信息不完整；未启动重复实例')
                    return dict(pid=pid, serial=f'emulator-{port}', grpc_port=grpc_port)
                except (OSError, ValueError):
                    continue
        return None

    def reconnect_running(self):
        """Reconnect to an existing managed VM without starting an emulator."""
        with self._start_lock:
            if self._attached_instance and self._pid_alive(self._attached_instance['pid']) and self.grpc_channel:
                return True
            return self._attach_running()

    def is_running(self):
        return bool((self.process and self.process.poll() is None)
                    or (self._attached_instance and self._pid_alive(self._attached_instance['pid'])))

    def _attach_running(self):
        instance = self._running_instance()
        if instance is None:
            return False
        device = ADBDevice(instance['serial'], self.adb, timeout=3)
        name = device._run('emu', 'avd', 'name').decode(errors='replace').splitlines()
        if not name or name[0].strip() != self.avd:
            raise DeviceError('运行中模拟器的 AVD 身份未确认；未启动重复实例')
        if device._run('shell', 'getprop', 'sys.boot_completed').strip() != b'1':
            raise DeviceError('该模拟器进程已存在，Android 系统尚未启动完成，请稍后重试')
        self.serial, self.grpc_port = instance['serial'], instance['grpc_port']
        try:
            self._connect_grpc(time.monotonic() + min(self.timeout, 10))
        except Exception:
            if self.grpc_channel:
                self.grpc_channel.close()
                self.grpc_channel = None
            raise
        self._attached_instance = instance
        self.adb_device = device
        self.power_enabled = True
        device.timeout = 15
        return True

    def _connect_grpc(self, deadline):
        folders = self._running_folders()
        token = None
        while time.monotonic() < deadline and not token:
            for folder in folders:
                for token_file in folder.glob("pid_*.ini"):
                    try:
                        info = self._read_instance_info(token_file)
                        if info.get("grpc.port") == str(self.grpc_port):
                            token = info.get("grpc.token")
                            break
                    except OSError:
                        continue
            if not token:
                time.sleep(.1)
        if not token:
            raise DeviceError("无法读取 Android Emulator 控制通道认证信息")
        grpc, _ = _android_grpc_types()
        self.grpc_token = token
        self.grpc_metadata = (("authorization", f"Bearer {token}"),)
        self.grpc_channel = grpc.insecure_channel(f"127.0.0.1:{self.grpc_port}",
            options=[("grpc.max_receive_message_length", 64 * 1024 * 1024)])
        try:
            grpc.channel_ready_future(self.grpc_channel).result(timeout=8)
        except grpc.FutureTimeoutError as exc:
            self.grpc_channel.close()
            self.grpc_channel = None
            raise DeviceError("Android Emulator 原生控制通道连接超时") from exc
        self.grpc_metadata = (("authorization", f"Bearer {token}"),)

    def _rpc(self, name, request_type, response_type, **kwargs):
        if self.grpc_channel is None:
            self.start()
        _, types = _android_grpc_types()
        method = self.grpc_channel.unary_unary(
            f"/android.emulation.control.EmulatorController/{name}",
            request_serializer=types[request_type].SerializeToString,
            response_deserializer=types[response_type].FromString)
        try:
            return method(types[request_type](**kwargs), timeout=8, metadata=self.grpc_metadata)
        except Exception as exc:
            raise DeviceError(f"Android Emulator {name} 请求失败: {exc}") from exc

    def close(self) -> None:
        if self.grpc_channel:
            self.grpc_channel.close()
            self.grpc_channel = None
        if self._attached_instance and self._pid_alive(self._attached_instance['pid']):
            if self._running_instance() != self._attached_instance:
                raise DeviceError('运行中模拟器的进程身份已变化，未执行关机')
            device = self.adb_device or ADBDevice(self.serial, self.adb, timeout=3)
            name = device._run('emu', 'avd', 'name').decode(errors='replace').splitlines()
            if not name or name[0].strip() != self.avd:
                raise DeviceError('运行中模拟器的 AVD 身份未确认，未执行关机')
            device._run('emu', 'kill')
            deadline = time.monotonic() + 10
            while self._pid_alive(self._attached_instance['pid']) and time.monotonic() < deadline:
                time.sleep(.1)
            if self._pid_alive(self._attached_instance['pid']):
                raise DeviceError('模拟器关机超时，请稍后重试')
        self._attached_instance = None
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=5)
        self.process = None
        if self._log is not None:
            self._log.close()
            self._log = None
        self.adb_device = None

    def _device(self) -> ADBDevice:
        self.start()
        assert self.adb_device is not None
        return self.adb_device

    def foreground_package(self):
        if self.adb_device is None:
            raise DeviceError('模拟器的 ADB 连接尚未就绪')
        return self.adb_device.foreground_package()

    def screenshot(self):
        image = self._rpc("getScreenshot", "ImageFormat", "Image", format=0)
        png = image.image
        try:
            with Image.open(io.BytesIO(png)) as frame:
                frame.load()
                return Frame(png, frame.width, frame.height, {"platform": "android-emulator"})
        except (OSError, ValueError) as exc:
            raise DeviceError("Android Emulator 返回了无效截图") from exc

    def _touch(self, x, y, pressure):
        _, types = _android_grpc_types()
        touch = types["Touch"](x=x, y=y, identifier=0, pressure=pressure)
        self._rpc("sendTouch", "TouchEvent", "Empty", touches=[touch])

    def tap(self, x, y):
        self._touch(x, y, 1)
        self._touch(x, y, 0)

    def swipe(self, x1, y1, x2, y2, duration_ms, acceleration=0):
        acceleration = swipe_acceleration(acceleration)
        samples = max(2, min(120, round(duration_ms/16)))
        started = time.monotonic()
        x, y = x1, y1
        try:
            for index in range(samples+1):
                ratio = swipe_progress(index/samples, acceleration)
                target_time = started + duration_ms/1000 * index/samples
                time.sleep(max(0, target_time-time.monotonic()))
                x, y = round(x1+(x2-x1)*ratio), round(y1+(y2-y1)*ratio)
                self._touch(x, y, 1)
        finally:
            self._touch(x, y, 0)

    def back(self):
        self._rpc("sendKey", "KeyboardEvent", "Empty", codeType=1, eventType=2, keyCode=158)

    def home(self):
        # Android KEYCODE_HOME belongs to the Android key namespace, not EVDEV.
        self._device().home()

    def input_text(self, text, *, input_kind=None):
        self._device().paste_text(text, self._input_clipboard, input_kind=input_kind)

    @contextmanager
    def _input_clipboard(self, text):
        """Synchronize the guest clipboard, then remove only our own temporary value."""
        try:
            try:
                self._rpc('setClipboard', 'ClipData', 'Empty', text=text)
            except DeviceError:
                pass  # A lost acknowledgement may still follow a successful clipboard write.
            ready = False
            for attempt in range(5):
                try:
                    ready = self._rpc('getClipboard', 'Empty', 'ClipData').text == text
                except DeviceError:
                    ready = False
                if ready:
                    break
                if attempt < 4:
                    time.sleep(.1)
            if not ready:
                raise UnsupportedAction('模拟器剪贴板内容未确认，未粘贴文本') from None
            # Clipboard delivery to the Android guest follows the emulator update asynchronously.
            time.sleep(.15)
            yield
        finally:
            try:
                if self._rpc('getClipboard', 'Empty', 'ClipData').text == text:
                    self._rpc('setClipboard', 'ClipData', 'Empty', text='')
            except DeviceError:
                logging.getLogger(__name__).warning('模拟器临时剪贴板清理未确认，请检查设备剪贴板')

    def launch(self, package):
        self._device().launch(package)

    def accessibility_nodes(self, limit=80):
        """Emulators expose the same uiautomator hierarchy as a USB device."""
        return self._device().accessibility_nodes(limit)


def android_sdk():
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "Android/Sdk"
    if sys.platform == "darwin":
        return Path.home() / "Library/Android/sdk"
    return Path.home() / "Android/Sdk"


def idb_executable():
    candidates = [Path(sys.executable).parent / "idb", Path.home() / ".local/bin/idb"]
    return shutil.which("idb") or next((str(path) for path in candidates if path.is_file()), None)


class IOSSimulatorDevice:
    """Xcode Simulator device. Input requires the optional `idb` companion."""

    def __init__(self, udid: str, timeout: float = 120):
        if not udid or udid.startswith("-"):
            raise DeviceError("必须指定 iOS Simulator UDID")
        if not shutil.which("xcrun"):
            raise DeviceError("iOS Simulator 仅支持安装 Xcode 的 macOS")
        self.udid, self.timeout = udid, timeout
        self.identity = f"ios-simulator:{udid}"
        self._booted = False
        self._owned = False
        self._scale = None
        self._companion = None
        self._companion_dir = None

    def start(self):
        if not self._booted:
            devices = json.loads(_run(["xcrun", "simctl", "list", "devices", "available", "-j"], timeout=self.timeout))
            state = next((d["state"] for group in devices.get("devices", {}).values()
                          for d in group if d["udid"] == self.udid), None)
            if state is None:
                raise DeviceError("找不到指定的 iOS Simulator 设备")
            if state != "Booted":
                _run(["xcrun", "simctl", "boot", self.udid], timeout=self.timeout)
                self._owned = True
            _run(["xcrun", "simctl", "bootstatus", self.udid, "-b"], timeout=self.timeout)
            self._booted = True

    def screenshot(self) -> Frame:
        self.start()
        with tempfile.TemporaryDirectory(prefix="playops-simulator-") as folder:
            path = Path(folder) / "frame.png"
            _run(["xcrun", "simctl", "io", self.udid, "screenshot", "--type=png", str(path)], timeout=self.timeout)
            png = path.read_bytes()
        try:
            with Image.open(io.BytesIO(png)) as image:
                image.load()
                return Frame(png, image.width, image.height, {"platform": "ios-simulator"})
        except (OSError, ValueError) as exc:
            raise DeviceError("iOS Simulator 返回了无效截图") from exc

    def _idb(self, *args: str):
        executable = idb_executable()
        companion = shutil.which("idb_companion") or str(Path(sys.executable).parent / "idb_companion")
        if not executable or not Path(companion).is_file():
            raise DeviceError("iOS 触摸控制需要安装 fb-idb 和 idb_companion")
        if self._companion is None or self._companion.poll() is not None:
            self._close_companion()
            self._companion_dir = tempfile.TemporaryDirectory(prefix="playops-idb-")
            sock = str(Path(self._companion_dir.name) / "companion.sock")
            self._companion = subprocess.Popen(
                [companion, "--udid", self.udid, "--grpc-domain-sock", sock, "--only", "simulator"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            deadline = time.monotonic() + min(self.timeout, 30)
            while not Path(sock).exists():
                if self._companion.poll() is not None or time.monotonic() >= deadline:
                    self._close_companion()
                    raise DeviceError("iOS 输入控制服务启动失败或超时")
                time.sleep(.1)
        sock = str(Path(self._companion_dir.name) / "companion.sock")
        return _run([executable, "--companion", sock, *args], timeout=self.timeout)

    def _close_companion(self):
        if self._companion is not None and self._companion.poll() is None:
            self._companion.terminate()
            try:
                self._companion.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self._companion.kill()
                self._companion.wait(timeout=5)
        self._companion = None
        if self._companion_dir is not None:
            self._companion_dir.cleanup()
            self._companion_dir = None

    def _point(self, x, y):
        if self._scale is None:
            try:
                devices = json.loads(_run(["xcrun", "simctl", "list", "devices", "available", "-j"]))
                device = next(d for group in devices["devices"].values() for d in group if d["udid"] == self.udid)
                device_types = json.loads(_run(["xcrun", "simctl", "list", "devicetypes", "-j"]))
                bundle = next(t["bundlePath"] for t in device_types["devicetypes"]
                              if t["identifier"] == device["deviceTypeIdentifier"])
                with (Path(bundle) / "Contents/Resources/profile.plist").open("rb") as source:
                    scale = float(plistlib.load(source)["mainScreenScale"])
                if scale not in {1, 2, 3}:
                    raise ValueError("Unsupported screen scale")
                self._scale = scale
            except (OSError, KeyError, ValueError, StopIteration) as exc:
                raise DeviceError("无法读取 iOS Simulator 屏幕比例") from exc
        return round(x / self._scale), round(y / self._scale)

    def tap(self, x, y):
        self.start()
        x, y = self._point(x, y)
        self._idb("ui", "tap", str(x), str(y))

    def swipe(self, x1, y1, x2, y2, duration_ms, acceleration=0):
        if swipe_acceleration(acceleration):
            raise UnsupportedAction('iOS 模拟器暂不支持加速滑动')
        self.start()
        x1, y1 = self._point(x1, y1)
        x2, y2 = self._point(x2, y2)
        self._idb("ui", "swipe", str(x1), str(y1), str(x2), str(y2), "--duration", str(duration_ms / 1000))
    def back(self): raise DeviceError("iOS Simulator 不提供通用系统返回键")
    def launch(self, package): self.start(); _run(["xcrun", "simctl", "launch", self.udid, package], timeout=self.timeout)

    def close(self):
        self._close_companion()
        if self._owned:
            _run(["xcrun", "simctl", "shutdown", self.udid], timeout=30)
            self._owned = False
        self._booted = False
        self._scale = None

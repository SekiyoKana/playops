from __future__ import annotations

import base64
import io
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import uuid
import re
import logging
from filelock import FileLock, Timeout as LockTimeout
from collections import deque
from contextlib import ExitStack
from pathlib import Path

from PIL import Image

from .android_plugin import AndroidPlugin, AVD_NAME
from .detectors import DetectorPlugin
from .config import load_adapter, identifier
from .device import ADBDevice, DemoDevice
from .errors import AgentError, ConfigError, DeviceError, TaskCancelled, TaskError
from .model import ModelClient
from .model_config import MODEL_OVERRIDE_ROLES, TASK_PLANNER_ROLE, ModelConfigManager
from .adapter_service import AdapterService
from .package_bundle import OBB_ROOT, describe as describe_bundle, extract as extract_bundle, is_bundle_name
from .device_link import DeviceLinkServer, LanDevice
from .assistant_plugins import DEFAULT_PLUGIN_IDS, plugin_catalog, resolve_plugin_ids
from .errors import UnsupportedAction
from .agent_memory import AgentMemory, agent_identity
from .autonomous import AutonomousAgent, ALLOWED_RISKS
from .reward_verification import is_reward_claim
from .skills import GameAssistantSkills
from .game_identity import identify_game
from .live_video import VideoHub
from .image_hash import dhash, distance
from .gestures import swipe_acceleration
from .identity_input import redact_identity

CLIENT_VERSION_CODE = 8
CLIENT_VERSION_NAME = "1.3.3"
from .runner import Runner, select_tasks, task_window
from .store import Store
from .vision import Vision
from .adb_runtime import ADBRuntime, process_options
from .wireless import WirelessADB, endpoint
from .emulator import AndroidEmulatorDevice, IOSSimulatorDevice, android_sdk, idb_executable, _run as run_simulator


class SynchronizedDevice:
    """Share one device between the frame capture thread and task execution."""

    def __init__(self, device, demo_delay=.7):
        self.inner = device
        self.identity = device.identity
        self.lock = threading.RLock()
        self.demo_delay = demo_delay if isinstance(device, DemoDevice) else 0
        self.frame_size = None
        self.latest_input = None
        self.input_sequence = 0

    def screenshot(self):
        with self.lock:
            frame = self.inner.screenshot()
            self.frame_size = (frame.width, frame.height)
            return frame

    @property
    def capabilities(self):
        return self.inner.capabilities

    def __getattr__(self, name):
        if name == 'foreground_package':
            return getattr(self.inner, name)
        if name not in {"tap", "swipe", "launch", "back", "home", "accessibility_nodes", "input_text"}:
            raise AttributeError(name)
        def invoke(*args, **kwargs):
            with self.lock:
                if name in {"tap", "swipe"} and self.frame_size is None:
                    self.screenshot()
                result = getattr(self.inner, name)(*args, **kwargs)
                self.input_sequence += 1
                trace = dict(sequence=self.input_sequence, type=name, at=time.time())
                if name == 'input_text':
                    trace['length'] = len(args[0])
                if name in {"tap", "swipe"}:
                    width, height = self.frame_size
                    trace.update(width=width, height=height, x=args[0], y=args[1])
                    if name == "swipe":
                        trace.update(x2=args[2], y2=args[3])
                        trace.update(duration_ms=args[4], acceleration=kwargs.get('acceleration', args[5] if len(args)>5 else 0))
                # Publish a complete immutable snapshot without taking the session lock.
                self.latest_input = trace
            if self.demo_delay:
                time.sleep(self.demo_delay)
            return result
        return invoke


def letterbox_crop(image):
    """Crop pure black letterbox bars that Android sometimes puts around a landscape game.

    Returns (cropped_image, normalized_box) where box is (left, top, right, bottom) in the
    original image. The live view uses the crop; the agent still uses the original frame so
    device tap coordinates remain in native screen space.
    """
    width, height = image.size
    if width < 16 or height < 16:
        return image, (0.0, 0.0, 1.0, 1.0)
    mask = image.convert("L").point(lambda value: 255 if value > 8 else 0)
    bbox = mask.getbbox()
    if not bbox:
        return image, (0.0, 0.0, 1.0, 1.0)
    left, top, right, bottom = bbox
    area = (right - left) * (bottom - top)
    if area < width * height * .04:
        return image, (0.0, 0.0, 1.0, 1.0)
    if (right - left) >= width * .97 and (bottom - top) >= height * .97:
        return image, (0.0, 0.0, 1.0, 1.0)
    box = (left / width, top / height, right / width, bottom / height)
    return image.crop((left, top, right, bottom)), box


class FrameHub:
    """A single screenshot producer per device; all viewers share its JPEG cache."""

    def __init__(self, device, interval=.7):
        self.device, self.interval = device, interval
        self.lock = threading.Lock()
        self.closed = threading.Event()
        self.thread = None
        self.jpeg = None
        self.sequence = 0
        self.captured_at = 0.
        self.capture_ms = 0.
        self.width = self.height = 0
        self.content_box = (0.0, 0.0, 1.0, 1.0)
        self.error = None
        self.samples = deque(maxlen=15)
        self.last_viewer = time.monotonic()
        self.pause_when = lambda: False

    def start(self):
        with self.lock:
            if self.thread is None:
                self.thread = threading.Thread(target=self._loop, daemon=True, name=f"frames-{self.device.identity}")
                self.thread.start()

    def touch(self):
        self.last_viewer = time.monotonic()

    def _loop(self):
        while not self.closed.is_set():
            # Stop polling disconnected dashboards; task runner screenshots remain independent.
            if time.monotonic() - self.last_viewer > 60:
                self.closed.wait(1)
                continue
            if self.pause_when():
                self.closed.wait(.3)
                continue
            begin = time.monotonic()
            try:
                frame = self.device.screenshot()
                with Image.open(io.BytesIO(frame.png)) as image:
                    image = image.convert("RGB")
                    image, content_box = letterbox_crop(image)
                    image.thumbnail((1600, 1600))
                    out = io.BytesIO()
                    image.save(out, "JPEG", quality=85)
                    display_width, display_height = image.size
                now = time.time()
                with self.lock:
                    self.jpeg = out.getvalue()
                    self.sequence += 1
                    self.captured_at = now
                    self.capture_ms = round((time.monotonic() - begin) * 1000)
                    self.width, self.height = display_width, display_height
                    self.content_box = content_box
                    self.error = None
                    self.samples.append(now)
            except Exception as e:
                with self.lock:
                    self.error = str(e) if isinstance(e, AgentError) else "画面采集失败"
            self.closed.wait(max(.05, self.interval - (time.monotonic() - begin)))

    def snapshot(self):
        with self.lock:
            return self.sequence, self.jpeg

    def stats(self):
        with self.lock:
            fps = (len(self.samples)-1)/(self.samples[-1]-self.samples[0]) if len(self.samples) > 1 else 0
            age = time.time() - self.captured_at if self.captured_at else None
            return {"sequence": self.sequence, "captured_at": self.captured_at, "age_seconds": round(age, 1) if age is not None else None,
                    "capture_ms": self.capture_ms, "fps": round(fps, 1), "width": self.width, "height": self.height,
                    "bytes": len(self.jpeg or b""), "content_box": list(self.content_box), "error": self.error, "connected": bool(self.jpeg and not self.error and age < 10)}

    def close(self):
        self.closed.set()
        if self.thread:
            self.thread.join(timeout=16)


class Session:
    def __init__(self, manager, config, adapter, device):
        self.manager, self.config, self.adapter = manager, config, adapter
        self.device = SynchronizedDevice(device)
        self.frames = FrameHub(self.device)
        self.video = VideoHub(self.device) if config.get("mode") in {"adb", "android-emulator"} else None
        if self.video:
            self.frames.pause_when = self.video.active
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.agent_wake = threading.Event()
        self.worker = None
        self.running = False
        self.scheduled = False
        self.started_at = None
        self.current_task = None
        self.current_step = None
        self.last_error = None
        self.result = []
        self.selection = [t.id for t in adapter.tasks]
        self.latest_match = None
        self.planning = False
        self.installing = False
        self.apk_install = None
        self.client_install = None
        self.agent_state = None
        self.execution_mode = "tasks"
        self.detected_game = None
        self.power_state = 'on' if config.get('power_managed') else None

    def phase_state(self):
        """One derived device state so the workbench never has to guess from flags."""
        if self.power_state in {'off', 'starting', 'stopping'}:
            return self.power_state
        if self.installing:
            return 'installing'
        if self.planning:
            return 'planning'
        if self.running:
            return 'agent' if self.execution_mode == 'agent' else 'running'
        return 'ready'

    def require_power(self):
        if self.power_state in {'off', 'starting', 'stopping'}:
            raise TaskError('请先将模拟器开机')

    def public(self):
        with self.lock:
            stream = self.frames.stats()
            if self.video and self.video.active():
                video = self.video.info()
                stream = {**stream, "connected": True, "error": None, "transport": "h264",
                          "width": video["native_width"], "height": video["native_height"]}
            return {**self.config, "game": self.adapter.id, "running": self.running,
                    "scheduled": self.scheduled, "started_at": self.started_at,
                    "current_task": self.current_task, "current_step": self.current_step,
                    "error": self.last_error, "result": self.result,
                    "selection": self.selection, "stream": stream,
                    "latest_match": self.latest_match, "planning": self.planning,
                    "latest_input": self.device.latest_input,
                    "installing": self.installing, "state": self.phase_state(),
                    "power_state": self.power_state,
                    "apk_install": self.apk_install, "client_install": self.client_install,
                    "agent": json.loads(json.dumps(self.agent_state)), "execution_mode": self.execution_mode,
                    "detected_game": self.detected_game}

    def emit(self, event):
        with self.lock:
            if event.get("event") == "task_started":
                self.current_task = event["task"]
                self.current_step = None
            if event.get("step"):
                self.current_step = event["step"]
            if event.get("box"):
                self.latest_match = {"box": event["box"], "confidence": event.get("confidence"), "at": time.time()}

    def start(self, tasks, scheduled=False):
        with self.lock:
            if self.power_state in {'off', 'starting', 'stopping'}:
                raise TaskError('请先将模拟器开机')
            if self.installing:
                raise TaskError("请等待 APK 安装结束")
            if self.running:
                raise TaskError("该设备已有任务正在执行")
            if not tasks:
                raise ConfigError("请至少选择一项任务")
            chosen = select_tasks(self.adapter, tasks)
            for task in chosen:
                for step in task.steps:
                    if step.risk not in self.adapter.allowed_risks:
                        raise ConfigError(f"任务 {task.id} 的操作分类 {step.risk} 未启用")
            self.execution_mode = "tasks"
            self.selection = [t.id for t in chosen]
            self.running = True
            self.scheduled = scheduled
            self.last_error = None
            self.result = []
            self.started_at = time.time()
            self.current_task = self.current_step = None
            self.stop.clear()
            self.frames.touch()
            self.frames.start()
            self.worker = threading.Thread(target=self._run, daemon=True, name=f"worker-{self.config['id']}")
            self.worker.start()

    def _run(self):
        store = Store(self.manager.db_path)
        try:
            model = self.manager.model_client() if any(s.kind == "vlm" for s in self.adapter.selectors.values()) else None
            vision = Vision(self.adapter, model, demo=self.config["mode"] == "demo")
            runner = Runner(self.adapter, self.device, vision, store, self.config["account"],
                            self.manager.runtime / "screenshots", emit=self.emit, should_stop=self.stop.is_set)
            while not self.stop.is_set():
                result = runner.run(self.selection)
                with self.lock:
                    self.result = result
                    self.current_task = self.current_step = None
                if any(r["status"] == "attention" for r in result):
                    break
                if not self.scheduled or self.stop.wait(15):
                    break
        except TaskCancelled:
            pass
        except Exception as e:
            with self.lock:
                self.last_error = str(e) if isinstance(e, AgentError) else "执行异常，请检查运行记录"
            store.event(self.config["account"], self.adapter.id, "platform", "worker_failed", {"error": self.last_error})
        finally:
            store.close()
            with self.lock:
                self.running = self.scheduled = False
                self.current_task = self.current_step = None

    def request_stop(self):
        with self.lock:
            self.scheduled = False
            self.stop.set()
            self.agent_wake.set()

    def close(self):
        self.request_stop()
        if self.worker:
            self.worker.join(timeout=35)
        if self.config.get('power_managed'):
            self.device.inner.power_enabled = False
        if self.video:
            self.video.close()
        self.frames.close()
        close = getattr(self.device.inner, "close", None)
        if close:
            close()


class Platform:
    def __init__(self, root: Path, runtime: Path, android_plugin=None):
        self.root, self.runtime = root.resolve(), runtime.resolve()
        self.runtime.mkdir(parents=True, exist_ok=True)
        self.db_path = self.runtime / "state.sqlite3"
        self.lock = threading.RLock()
        self.settings_path = self.runtime / "platform.json"
        self.settings = {"sessions": [], "model": {}}
        self.agents_directory = self.runtime / "agents"
        self.agents_directory.mkdir(exist_ok=True)
        self.device_link = DeviceLinkServer(self.runtime / "device_links.json")
        if self.settings_path.exists():
            self.settings.update(json.loads(self.settings_path.read_text()))
        if self.settings.get('agent_plugins_version') != 3:
            plugins = resolve_plugin_ids(self.settings.get('agent_plugins'), migrate_legacy=True)
            if 'menu_tree' not in plugins:
                plugins = resolve_plugin_ids([*plugins, 'menu_tree'])
            self.settings['agent_plugins'] = plugins
            self.settings['agent_plugins_version'] = 3
            self.save()
        # Migrate old user-specified paths to the versioned offline runtime.
        if self.settings.pop("adb", None) is not None:
            self.save()
        self.adb_runtime = ADBRuntime()
        self.android_plugin = android_plugin or AndroidPlugin()
        self.detector_plugin = DetectorPlugin(self.runtime, self.root)
        self.wireless = WirelessADB(self.adb_runtime)
        self.models = ModelConfigManager(self.settings, self.lock, self.save)
        self.adapter_service = AdapterService(self)
        self.adapter_jobs = {}
        self.adapters = {}
        self.refresh_adapters()
        if self.device_link.has_devices():
            try:
                self.device_link.start()
            except AgentError:
                logging.getLogger(__name__).warning('device link server could not start')
        self.sessions = {}
        demo = next((a for a in self.adapters.values() if a.id == "demo_slg"), None)
        if demo is None:
            raise ConfigError("缺少 SLG 演示适配器")
        if not self.settings.get('demo_deleted'):
            self.sessions["demo"] = Session(self, {"id": "demo", "name": "IRONHAVEN · 演示", "mode": "demo", "account": "demo-workbench", "adapter_id": demo.id, "serial": None},
                                            demo, DemoDevice(self.runtime / "demo-workbench.json"))
        for config in self.settings["sessions"]:
            try:
                adapter = self.adapters.get(config["adapter_id"], self.adapters["android_manual"])
                config["adapter_id"] = adapter.id
                restored_power = False
                restored_error = None
                if config.get("mode") == "android-emulator":
                    device = self._android_device(config["avd"], config.get("read_only", False))
                    if self.android_plugin.owns_avd(config['avd']):
                        config['power_managed'] = True
                        try:
                            restored_power = device.reconnect_running()
                        except DeviceError as exc:
                            restored_error = str(exc)
                        device.power_enabled = bool(restored_power)
                elif config.get("mode") == "ios-simulator":
                    device = IOSSimulatorDevice(config["udid"])
                elif config.get("mode") == "lan":
                    linked = self.device_link.get(config.get("serial"))
                    if linked is None:
                        raise ConfigError("App 设备不存在")
                    device = LanDevice(linked)
                else:
                    device = ADBDevice(config["serial"], self.adb_runtime.ensure(), keep_awake=True, display_settings_path=self.display_settings_path(config["serial"]))
                self.sessions[config["id"]] = Session(self, config, adapter, device)
                if config.get('power_managed'):
                    self.sessions[config['id']].power_state = 'on' if restored_power else 'off'
                    self.sessions[config['id']].last_error = restored_error
            except (AgentError, KeyError):
                continue
        with StoreContext(self.db_path):
            pass

    def refresh_adapters(self):
        return self.adapter_service.refresh_adapters()

    def save(self):
        with self.lock:
            temp = self.settings_path.with_suffix(".tmp")
            with temp.open("w", encoding="utf-8") as f:
                os.chmod(temp, 0o600)
                json.dump(self.settings, f, ensure_ascii=False, indent=2)
            temp.replace(self.settings_path)

    def _main_model_settings(self):
        return self.models.main_settings()

    def model_public(self):
        return self.models.model_public()

    def model_client(self):
        return self.models.model_client()

    def set_model(self, base_url, name, api_key, reasoning_effort=None):
        return self.models.set_model(base_url, name, api_key, reasoning_effort=reasoning_effort)

    def devices(self):
        try:
            adb = self.adb_runtime.ensure()
            result = subprocess.run([adb, "devices", "-l"], capture_output=True, timeout=15, **process_options())
            if result.returncode:
                raise DeviceError("ADB 设备扫描失败")
            devices = []
            for line in result.stdout.decode(errors="replace").splitlines()[1:]:
                fields = line.split()
                if len(fields) >= 2:
                    props = dict(f.split(":", 1) for f in fields[2:] if ":" in f)
                    devices.append({"serial": fields[0], "state": fields[1], "model": props.get("model", fields[0])})
            return {"available": True, "devices": devices, "error": None, "runtime": self.adb_runtime.status()}
        except (OSError, subprocess.TimeoutExpired, AgentError) as e:
            return {"available": False, "devices": [], "error": str(e) if isinstance(e, AgentError) else "ADB 设备扫描失败或超时",
                    "runtime": self.adb_runtime.status()}

    def agent_directory(self, aid):
        if not re.fullmatch(r'[a-f0-9]{32}', aid):
            raise ConfigError('无效的代理 ID')
        directory = self.agents_directory / aid
        if not (directory / 'agent.sqlite3').is_file():
            raise ConfigError('游戏助手的经验记录不存在')
        return directory

    def clear_agent_history(self, aid):
        directory = self.agent_directory(aid)
        run_lock = FileLock(str(directory/'run.lock'), thread_local=False)
        try:
            run_lock.acquire(timeout=0)
        except LockTimeout:
            raise TaskError('游戏助手正在运行，请暂停后清空历史记录')
        try:
            with self.lock:
                for session in self.sessions.values():
                    with session.lock:
                        if (session.agent_state or {}).get('id') == aid and (session.running or session.planning):
                            raise TaskError('游戏助手正在运行，请暂停后清空历史记录')
                with AgentMemory(directory) as memory:
                    result = memory.clear_history()
                for session in self.sessions.values():
                    with session.lock:
                        if (session.agent_state or {}).get('id') == aid:
                            session.agent_state = None
                            session.last_error = None
            return result
        finally:
            run_lock.release()

    def list_agents(self):
        results = []
        for directory in sorted(self.agents_directory.iterdir()):
            if re.fullmatch(r'[a-f0-9]{32}', directory.name) and (directory/'agent.sqlite3').is_file():
                with AgentMemory(directory) as memory:
                    latest = memory.latest_run()
                    if latest and latest['status']=='running':
                        try:
                            with FileLock(str(directory/'run.lock'), timeout=0):
                                memory.finish(latest['id'], 'interrupted', '服务已中断，可继续先前目标')
                                latest = memory.latest_run()
                        except LockTimeout:
                            pass
                    results.append({**memory.profile(), 'id': directory.name, 'stats': memory.stats(), 'latest_run': latest})
        return sorted(results, key=lambda item: (item.get('latest_run') or {}).get('started') or 0, reverse=True)

    def identify_agent_game(self, key, goal=''):
        session = self.session(key, start_frames=False)
        with session.lock:
            session.require_power()
            if session.running or session.planning or session.installing:
                raise TaskError('请等待当前任务、识别或安装结束')
            if session.config['mode']=='demo':
                session.detected_game = dict(package='demo.slg', game_name='IRONHAVEN 演示', confidence=1,
                                             reason='内置演示环境', launch_required=False)
                return session.detected_game
            if session.config['mode'] not in {'adb', 'android-emulator', 'lan'}:
                raise ConfigError('AI 游戏识别当前支持 Android 设备')
            session.planning = True
        try:
            result = identify_game(session.device, self.agent_model_client(), goal)
            with session.lock:
                session.detected_game = result
            return result
        finally:
            with session.lock:
                session.planning = False

    def _resume_agent(self, key, unfinished_only=False):
        """Find the previous device agent for this session without touching the device."""
        for profile in self.list_agents():
            if (profile.get('session_id') != key or not profile.get('package')
                    or profile.get('account') != self.sessions[key].config['account']):
                continue
            directory = self.agents_directory / profile['id']
            try:
                with AgentMemory(directory) as memory:
                    previous = memory.resumable_run() if unfinished_only else memory.latest_run(device_only=True)
            except Exception:
                continue
            if previous:
                return profile['id'], profile['package'], profile.get('game_name') or previous['settings'].get('game_name') or profile['package'], previous
        return None

    def start_agent(self, key, data, *, capture_job=None, user_screenshot=None):
        session = self.session(key, start_frames=False)
        session.require_power()
        if session.config['mode'] not in {'demo', 'adb', 'android-emulator', 'lan'}:
            raise ConfigError('游戏助手当前支持 Android 和演示环境')
        platform_name = 'demo' if session.config['mode'] == 'demo' else 'android'
        data = dict(data)
        if data.get('mode', 'task') not in {'task', 'explore'}:
            raise ConfigError('助手模式须为执行任务或自由探索')
        resume = bool(data.get('resume'))
        if resume and user_screenshot is not None:
            raise ConfigError('请在继续上次后发送截图')
        data['plugins'] = resolve_plugin_ids(data.get('plugins') if data.get('plugins') is not None
                                            else [item['id'] for item in self.agent_plugins() if item['enabled']])
        detector = (self.detector_plugin.require_model()
                    if platform_name != 'demo' and 'region_detect' in data['plugins'] else None)
        package = data.get('package', '').strip()
        identity = None
        resume_info = None
        if platform_name != 'demo' and resume:
            # Resume must not depend on the current foreground screen: the phone may be
            # showing the PLAYOPS app or Settings. Reuse the previous package/game and
            # launch it from the agent loop.
            resume_info = self._resume_agent(key, unfinished_only=True)
            if resume_info is None:
                raise ConfigError('游戏助手还没有可继续的目标')
            aid, package, resume_game, _ = resume_info
            data['game_name'] = data.get('game_name') or resume_game
            data['launch_required'] = True
        elif platform_name != 'demo':
            if not package:
                # New goals retain the last confirmed game, including after a restart.
                identity = session.detected_game or session.agent_state
                if not identity or not identity.get('package'):
                    previous_game = self._resume_agent(key)
                    if previous_game:
                        identity = dict(package=previous_game[1], game_name=previous_game[2])
                if not identity or not identity.get('package'):
                    identity = self.identify_agent_game(key, data.get('goal', ''))
                else:
                    identity = dict(identity, launch_required=True)
                package = identity['package']
                data['game_name'] = identity['game_name']
                data['launch_required'] = identity['launch_required']
            else:
                data['game_name'] = data.get('game_name') or package
                data['launch_required'] = True
        if platform_name == 'demo':
            package = 'demo.slg'
        if not re.fullmatch(r'[a-zA-Z][a-zA-Z0-9_]*(\.[a-zA-Z0-9_]+)+', package):
            raise ConfigError('请填写有效的目标游戏包名')
        if not resume or platform_name == 'demo':
            aid = agent_identity(platform_name, session.config['account'], package)
        directory = self.agents_directory / aid
        directory.mkdir(exist_ok=True)
        run_lock = FileLock(str(directory/'run.lock'), thread_local=False)
        try:
            run_lock.acquire(timeout=0)
        except LockTimeout:
            raise TaskError('这个游戏与账号的游戏助手正在运行')
        try:
            with self.lock, session.lock:
                owns_capture = capture_job is not None and self.adapter_jobs.get(key) is capture_job
                if (capture_job is not None and not owns_capture or session.running or session.installing
                        or session.planning and not owns_capture):
                    raise TaskError('请等待当前任务、规划或安装结束')
                model_settings = self._main_model_settings()
                settings = dict(data, package=package,
                    detector_model=model_settings.get('detector_model', ''),
                    detector_labels=model_settings.get('detector_labels', ''),
                    detector_dir=str(self.runtime / 'detectors'))
                capabilities = getattr(session.device, 'capabilities', None)
                if capabilities is not None:
                    settings['device_capabilities'] = sorted(capabilities)
                with AgentMemory(directory) as memory:
                    unresolved = memory.unresolved()
                    if unresolved:
                        self._auto_resolve_capture(session, memory, unresolved)
                    if memory.unresolved():
                        raise TaskError('存在未确认的设备操作。请点击右侧对话中的“核实未确认操作”，或在“经验与知识 → 操作经验与证据”中处理')
                    previous = memory.resumable_run() if resume else memory.latest_run(device_only=True)
                    if previous and previous['status']=='running':
                        memory.finish(previous['id'], 'interrupted', '服务已重启，可继续先前目标')
                    if resume:
                        if not previous:
                            raise ConfigError('游戏助手还没有可继续的目标')
                        settings = {**previous['settings'], 'package': package, 'resume': True,
                                    'dry_run': False, 'launch_required': True,
                                    'resume_run_id': previous['id'], 'goal_mode': data.get('goal_mode', True),
                                    'inherit_context': data.get('inherit_context', True)}
                        settings['mode'] = data.get('mode', previous['settings'].get('mode', 'task'))
                        settings['plugins'] = data['plugins']
                        if identity:
                            settings.update(launch_required=identity['launch_required'], game_name=identity['game_name'])
                        approved = memory.approved_scope_risks(previous['id'])
                        extra = set(ALLOWED_RISKS) if '*' in approved else (approved & ALLOWED_RISKS)
                        if extra:
                            settings['allowed_risks'] = sorted(set(settings.get('allowed_risks', [])) | extra)
                        goal = previous['goal']
                    else:
                        goal = data.get('goal', '').strip()
                        if not goal and settings.get('mode') == 'explore':
                            goal = '持续探索当前游戏，寻找可执行事项，核实界面信息并积累可复用经验'
                    # Resume task progress, but use the current model configuration.
                    # Historical run settings remain an immutable execution snapshot.
                    settings.update(context_window=model_settings.get('context_window', 32768),
                                    reasoning_effort=model_settings.get('reasoning_effort', 'default'))
                    if detector:
                        settings.update(detector_model=detector['path'], detector_labels=detector['labels'],
                                        detector_dir=str(self.runtime / 'detectors'))
                    if capabilities is not None:
                        settings['device_capabilities'] = sorted(capabilities)
                    else:
                        settings.pop('device_capabilities', None)
                    if not goal:
                        raise ConfigError('请告诉游戏助手你想做什么')
                    if not settings.get('allowed_risks') or not set(settings['allowed_risks']) <= ALLOWED_RISKS:
                        raise ConfigError('请选择有效的代理动作范围')
                    model = None if platform_name == 'demo' else self.agent_model_client()
                    watchdog_models = ({role: self.agent_model_client(role) for role in ('loop_watchdog','progress_watchdog')}
                                       if platform_name != 'demo' and not owns_capture else {})
                    display_name = (data.get('game_name') or settings.get('game_name')
                                    or ('IRONHAVEN 演示' if platform_name == 'demo' else package))
                    skills = GameAssistantSkills(session.adapter, self.planner_model_factory)
                    memory.set_profile(dict(id=aid, account=session.config['account'], package=package,
                                            platform=platform_name, session_id=key, name=session.config['name'],
                                            game_name=display_name))
                if owns_capture and session.stop.is_set():
                    raise TaskCancelled('已停止生成适配器')
                session.stop.clear()
                session.agent_wake.clear()
                session.running = True
                session.scheduled = False
                session.execution_mode = 'agent'
                session.started_at = time.time()
                session.last_error = None
                session.detected_game = dict(package=package, game_name=display_name,
                                             reason='沿用已确认的游戏', launch_required=settings.get('launch_required', False))
                session.agent_state = dict(id=aid, package=package, game_name=display_name, goal=goal, settings=settings,
                                           status='running', phase='准备启动', actions=0, model_calls=0, events=[])
                def emit(event):
                    with session.lock:
                        if 'model_stream' in event:
                            stream = dict(event['model_stream'])
                            role = stream.pop('role', 'main')
                            if role not in {'main', 'subagent', 'loop_watchdog', 'progress_watchdog'}:
                                return
                            stream['role'] = role
                            input_prompt = stream.pop('input_prompt', None)
                            input_png = stream.pop('input_png', None)
                            streams = session.agent_state.setdefault('model_streams', {})
                            previous_stream = streams.get(stream['id'], {})
                            if previous_stream.get('has_input'):
                                stream['has_input'] = True
                                stream['has_input_image'] = previous_stream.get('has_input_image', False)
                            if isinstance(input_prompt, str):
                                try:
                                    with AgentMemory(directory, initialize=False) as history:
                                        history.save_model_input(stream['id'], stream['started_at'],
                                                                 redact_identity(directory, input_prompt), input_png)
                                    stream['has_input'] = True
                                    stream['has_input_image'] = input_png is not None
                                except sqlite3.Error:
                                    logging.getLogger(__name__).exception('Failed to save model request input')
                            for field in ('reasoning', 'content', 'full_reasoning', 'full_content'):
                                if field not in stream:
                                    continue
                                stream[field] = redact_identity(directory, stream.get(field, ''))
                            if stream.get('status') in {'completed', 'failed', 'cancelled'}:
                                try:
                                    with AgentMemory(directory, initialize=False) as history:
                                        history.save_model_output(session.agent_state.get('run_id'), stream)
                                    stream['persisted'] = True
                                except sqlite3.Error:
                                    # Never retry a completed model request because a history write failed.
                                    stream['history_error'] = '响应历史保存失败，当前页面暂时保留预览'
                                    logging.getLogger(__name__).exception('Failed to save model output history')
                            stream.pop('full_reasoning', None)
                            stream.pop('full_content', None)
                            streams[stream['id']] = stream
                            # Retain recent completed requests across polling gaps.
                            # Durable records remain available through conversation history.
                            for old in list(streams):
                                if len(streams) <= 60:
                                    break
                                if old != stream['id'] and streams[old].get('persisted'):
                                    del streams[old]
                            return
                        session.agent_state.update(event)
                        events = session.agent_state['events']
                        events.append(dict(at=time.time(), **event))
                        del events[:-30]
                def worker():
                    try:
                        agent = AutonomousAgent(session.device, directory, goal, settings, session.stop,
                                                model=model, emit=emit, demo=platform_name=='demo', skills=skills,
                                                wake=session.agent_wake, watchdog_models=watchdog_models,
                                                **({'user_screenshot': user_screenshot} if user_screenshot is not None else {}))
                        agent.run()
                    except Exception as exc:
                        logging.getLogger(__name__).exception('Autonomous agent failed')
                        emit(dict(status='failed', phase='游戏助手运行异常', error=str(exc) if isinstance(exc, AgentError) else '运行异常，请检查本地日志'))
                    finally:
                        with session.lock:
                            session.running = False
                            session.last_error = session.agent_state.get('error')
                        run_lock.release()
                session.worker = threading.Thread(target=worker, daemon=True, name='autonomous-'+aid[:8])
                session.worker.start()
                return session
        except Exception:
            run_lock.release()
            raise

    def queue_agent_message(self, key, content, message_id=None, *, user_screenshot=None):
        session = self.session(key, start_frames=False)
        with session.lock:
            agent = session.agent_state or {}
            if session.planning or not session.running or session.execution_mode != 'agent' or not agent.get('id') or not agent.get('run_id'):
                raise TaskError('目标已结束，请直接发送新目标')
            directory = self.agent_directory(agent['id'])
            with AgentMemory(directory, initialize=False) as memory:
                message = memory.queue_message(agent['run_id'], content, message_id, user_screenshot=user_screenshot)
            session.agent_wake.set()
        return {'message_id': message['id'], 'status': message['status']}

    def planner_model_factory(self):
        return self.agent_model_client(TASK_PLANNER_ROLE)

    def assistant_identity(self, session, key):
        """Resolve the assistant memory for a session without inventing a game identity."""
        with session.lock:
            state = dict(session.agent_state or {})
            mode = session.config['mode']
            account = session.config['account']
            session_name = session.config['name']
            detected = dict(session.detected_game) if session.detected_game else None
            adapter_id = session.adapter.id
            adapter_package = session.adapter.package
        directory = self.agents_directory / state.get('id', '')
        if (state.get('id') and (not detected or detected.get('package') == state.get('package'))
                and (directory / 'agent.sqlite3').is_file()):
            return state['id'], state.get('package', ''), state.get('game_name', '')
        for profile in self.list_agents():
            candidate = self.agents_directory / profile['id']
            if (profile.get('session_id') == key and profile.get('account') == account
                    and (not detected or profile.get('package') == detected.get('package'))
                    and (candidate / 'agent.sqlite3').is_file()):
                return profile['id'], profile.get('package', ''), profile.get('game_name', '')
        if mode == 'demo':
            platform_name, package, game_name = 'demo', 'demo.slg', 'IRONHAVEN 演示'
        elif mode in {'adb', 'android-emulator', 'lan'}:
            package = (detected or {}).get('package') or (adapter_package if adapter_id != 'android_manual' else '')
            if not package or package.startswith('com.example.'):
                raise ConfigError('请先让游戏助手识别当前游戏，再使用任务规划')
            platform_name = 'android'
            game_name = (detected or {}).get('game_name') or adapter_id
        else:
            raise ConfigError('游戏助手技能当前支持 Android 和演示环境')
        aid = agent_identity(platform_name, account, package)
        directory = self.agents_directory / aid
        directory.mkdir(exist_ok=True)
        with AgentMemory(directory) as memory:
            if not memory.profile():
                memory.set_profile(dict(id=aid, account=account, package=package, platform=platform_name,
                                        session_id=key, name=session_name, game_name=game_name))
        return aid, package, game_name

    def run_agent_skill(self, key, name, goal):
        """Invoke an assistant skill manually; it never sends device input."""
        session = self.session(key, start_frames=False)
        if session.config['mode'] not in {'demo', 'adb', 'android-emulator', 'lan'}:
            raise ConfigError('游戏助手技能当前支持 Android 和演示环境')
        aid, package, game_name = self.assistant_identity(session, key)
        directory = self.agents_directory / aid
        run_lock = FileLock(str(directory/'run.lock'), thread_local=False)
        try:
            run_lock.acquire(timeout=0)
        except LockTimeout:
            raise TaskError('游戏助手正在运行，请结束后再规划任务')
        try:
            with session.lock:
                if session.running or session.planning or session.installing:
                    raise TaskError('请等待当前任务、识别或安装结束')
            skills = GameAssistantSkills(session.adapter, self.planner_model_factory)
            result = skills.call(name, goal)
            goal_text = '任务规划：' + result['goal']
            with AgentMemory(directory) as memory:
                run = memory.start_run(goal_text[:2000], dict(skill=name, goal=result['goal'], manual=True))
                step = memory.record_step(
                    run, '任务规划', '游戏助手调用技能 ' + name,
                    dict(type='skill', label='任务规划', skill=name, goal=result['goal'], tasks=result['tasks']),
                    'skill_result', '', '', [], result['summary'])
                memory.finish(run, 'completed', '任务规划完成，未发送设备操作')
            return {'agent': aid, 'run': run, 'step': step, **result}
        finally:
            run_lock.release()

    def _auto_resolve_capture(self, session, memory, unresolved):
        """Resolve capture-only uncertain steps algorithmically, never with a model."""
        steps = [step for step in unresolved if 'screenshot' in (step.get('note') or '').lower()
                 and not is_reward_claim(json.loads(step['action'] or '{}'))]
        if not steps:
            return
        frame = None
        for _ in range(3):
            try:
                frame = session.device.screenshot()
                break
            except AgentError:
                time.sleep(.6)
        if frame is None:
            return
        current = dhash(frame.png)
        for step in steps:
            before = memory.directory / step['before_path'] if step.get('before_path') else None
            changed = None
            try:
                if before is not None and before.is_file():
                    changed = distance(dhash(before.read_bytes()), current) > 6
            except OSError:
                changed = None
            detail = '画面已变化' if changed else '画面未明显变化' if changed is False else '无法比对动作前截图'
            try:
                memory.resolve_step(step['id'], 'confirmed', '本地自动核实',
                                    f'自动核实：截图故障后重新比对，{detail}；按已执行处理以避免重复操作')
            except AgentError:
                continue

    def agent_model_public(self):
        return self.models.agent_model_public()

    def set_agent_model(self, base_url, name, api_key, context_window=32768, detector_model='', detector_labels='',
                        reasoning_effort=None):
        return self.models.set_agent_model(
            base_url, name, api_key, context_window, detector_model, detector_labels, reasoning_effort=reasoning_effort
        )

    def set_agent_watchdog_model(self, role, inherit=True, base_url='', name='', api_key='', reasoning_effort=None):
        return self.models.set_watchdog_model(role, inherit, base_url, name, api_key, reasoning_effort=reasoning_effort)

    def set_agent_role_model(self, role, inherit=True, base_url='', name='', api_key='', reasoning_effort=None):
        return self.models.set_role_model(role, inherit, base_url, name, api_key, reasoning_effort=reasoning_effort)

    def _agent_role_settings(self, role):
        return self.models.role_settings(role)

    def agent_model_client(self, role='main'):
        return self.models.client_for_role(role, fallback=self.model_client)

    def agent_apps(self, key):
        session = self.session(key, start_frames=False)
        if session.config['mode'] not in {'adb', 'android-emulator', 'lan'}:
            return {'packages': []}
        with session.device.lock:
            inner = session.device.inner
            device = inner._device() if hasattr(inner, '_device') else inner
            output = device._run('shell', 'pm', 'list', 'packages', '-3').decode(errors='replace')
        return {'packages': sorted(line.removeprefix('package:').strip() for line in output.splitlines() if line.startswith('package:'))}

    def display_settings_path(self, serial):
        from hashlib import sha256
        return self.runtime / 'device-display' / (sha256(serial.encode()).hexdigest() + '.json')

    def _android_device(self, name, read_only=False):
        if self.android_plugin.owns_avd(name):
            if not self.android_plugin.valid():
                raise DeviceError("请先在工作台安装 Android 模拟器插件")
            self.android_plugin.ensure_platform_tools()
            return AndroidEmulatorDevice(name, self.adb_runtime.ensure(),
                                         emulator=str(self.android_plugin.executable), read_only=read_only,
                                         sdk_root=self.android_plugin.sdk, avd_home=self.android_plugin.avd_home,
                                         reuse_running=True)
        return AndroidEmulatorDevice(name, self.adb_runtime.ensure(), read_only=read_only)

    def builtin_simulators(self):
        return [s.public() for s in self.sessions.values() if s.config.get('power_managed')]

    def create_builtin_simulator(self, name, account, adapter_id='android_manual'):
        if not name.strip() or not account.strip():
            raise ConfigError('请填写模拟器名称与账号标签')
        if adapter_id not in self.adapters or self.adapters[adapter_id].platform != 'android':
            raise ConfigError('请选择 Android 游戏适配器')
        avd = self.android_plugin.create_instance(name.strip())
        try:
            return self.add_simulator('android', avd, adapter_id, account.strip(), name.strip(), start=False)
        except Exception:
            shutil.rmtree(self.android_plugin.avd_home / f'{avd}.avd', ignore_errors=True)
            (self.android_plugin.avd_home / f'{avd}.ini').unlink(missing_ok=True)
            raise

    def simulator_power(self, key, action):
        session = self.session(key, start_frames=False)
        if not session.config.get('power_managed') or action not in {'on', 'off'}:
            raise ConfigError('请选择内置安卓模拟器和有效的开关机操作')
        with self.lock, session.lock:
            if self.sessions.get(key) is not session:
                raise ConfigError('设备会话不存在')
            if session.running or session.planning or session.installing or session.power_state in {'starting', 'stopping'}:
                raise TaskError('请先停止任务或等待当前操作结束')
            if session.power_state == action:
                return session.public()
            session.power_state = 'starting' if action == 'on' else 'stopping'
        device = session.device.inner
        try:
            if action == 'on':
                with session.device.lock:
                    device.power_enabled = True
                    device.start()
                    self._install_client(session)
                session.power_state = 'on'
            else:
                device.power_enabled = False
                if session.video:
                    session.video.close()
                session.frames.close()
                with session.device.lock:
                    device.close()
                    session.device.frame_size = session.device.latest_input = None
                session.frames = FrameHub(session.device)
                session.video = VideoHub(session.device)
                session.frames.pause_when = session.video.active
                session.power_state = 'off'
            session.last_error = None
        except Exception as exc:
            device.power_enabled = False
            if action == 'on':
                try:
                    with session.device.lock:
                        device.close()
                except DeviceError:
                    logging.getLogger(__name__).warning('模拟器启动失败后的进程清理未完成')
            session.power_state = 'on' if device.is_running() else 'off'
            device.power_enabled = session.power_state == 'on' and action != 'off'
            session.last_error = str(exc)
            raise
        return session.public()

    def _installable_session(self, key):
        session = self.session(key, start_frames=False)
        session.require_power()
        if session.config.get("mode") == "lan":
            raise ConfigError("App 连接模式暂不支持从工作台安装 APK，请在手机上安装后再连接")
        if session.config.get("mode") not in {"adb", "android-emulator"}:
            raise ConfigError("请选择 Android 模拟器或 ADB 设备后安装 APK")
        with session.lock:
            if session.running or session.planning or session.installing:
                raise TaskError("请先停止任务或等待当前安装结束")
            session.installing = True
        return session

    def _install_target(self, session):
        with session.device.lock:
            device = session.device.inner
            adb_device = device._device() if session.config["mode"] == "android-emulator" else device
            return adb_device.serial, adb_device.adb

    def _publish_install(self, session, status, message):
        with session.lock:
            session.apk_install = {"status": status, "message": message[:1000]}

    def _await_install(self, session, serial, adb, argv, timeout, starting, waiting, expired):
        """Run an adb install command and surface Android's confirmation dialog.

        Session and device locks are not held while Android waits for the user, so
        screenshots and manual taps keep working during the confirmation dialog.
        """
        with tempfile.TemporaryFile() as output:
            process = subprocess.Popen(argv, stdout=output, stderr=subprocess.STDOUT, **process_options())
            try:
                deadline = time.monotonic() + timeout
                next_probe = 0
                while process.poll() is None:
                    if time.monotonic() >= deadline:
                        process.terminate()
                        try:
                            process.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait(timeout=5)
                        raise DeviceError(expired)
                    if time.monotonic() >= next_probe:
                        next_probe = time.monotonic() + 3
                        try:
                            activity = ADBDevice(serial, adb, timeout=3)._run("shell", "dumpsys", "activity", "activities").decode(errors="replace")
                            foreground = "\n".join(line for line in activity.splitlines()
                                                     if "ResumedActivity" in line or "topResumedActivity" in line)
                            confirming = any(name in foreground.lower() for name in
                                             ("packageinstaller", "permissioncontroller", "installconfirm", "installactivity"))
                            self._publish_install(session, "waiting_confirmation" if confirming else "installing",
                                                  waiting if confirming else starting)
                        except DeviceError:
                            pass
                    time.sleep(.3)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=5)
            output.seek(0)
            result = output.read().decode(errors="replace").strip()
        if "Success" not in result.splitlines():
            raise DeviceError(result[-1000:] or "ADB 未返回安装成功结果")
        return result

    def _push_obb(self, adb, serial, local):
        local = Path(local)
        if not local.is_dir():
            return
        remote = f"/sdcard/{OBB_ROOT}/"
        try:
            subprocess.run([adb, "-s", serial, "shell", "mkdir", "-p", remote + local.name],
                           capture_output=True, timeout=60, **process_options())
            result = subprocess.run([adb, "-s", serial, "push", str(local), remote],
                                    capture_output=True, timeout=1800, **process_options())
        except subprocess.TimeoutExpired:
            raise DeviceError("推送 OBB 资源超时，请检查数据线或无线连接后重试")
        if result.returncode:
            detail = (result.stderr or result.stdout).decode(errors="replace").strip()
            raise DeviceError(detail[-1000:] or "推送 OBB 资源失败")

    def install_apk(self, key, path):
        session = self._installable_session(key)
        try:
            self._publish_install(session, "installing", "正在安装 APK，手机可能要求确认安装")
            serial, adb = self._install_target(session)
            self._await_install(session, serial, adb,
                                [adb, "-s", serial, "install", "--no-streaming", "-r", str(Path(path))],
                                300,
                                starting="正在安装 APK，手机可能要求确认安装",
                                waiting="手机正在显示安装确认，请在手机或实时画面中点击继续安装；密码或验证需要在手机上完成",
                                expired="APK 安装超时。请在手机上确认安装或取消提示后重试")
            self._publish_install(session, "installed", "APK 安装完成")
            return {"status": "installed"}
        except Exception as exc:
            self._publish_install(session, "failed", str(exc))
            raise
        finally:
            with session.lock:
                session.installing = False

    def install_bundle(self, key, path):
        """Install an XAPK/APKS/APKM container: every split APK plus its OBB payload."""
        session = self._installable_session(key)
        try:
            self._publish_install(session, "installing", "正在读取安装包…")
            serial, adb = self._install_target(session)
            with tempfile.TemporaryDirectory(prefix="playops-bundle-") as folder:
                self._publish_install(session, "installing", f"正在解包 {Path(path).name}（{describe_bundle(path)}）")
                bundle = extract_bundle(path, Path(folder))
                detail = f"{len(bundle.apks)} 个 APK（主包 + {bundle.splits} 个分包）"
                self._publish_install(session, "installing", f"正在安装 {detail}，手机可能要求确认安装")
                self._await_install(session, serial, adb,
                                    [adb, "-s", serial, "install-multiple", "-r", "--no-streaming",
                                     *[str(apk) for apk in bundle.apks]],
                                    900,
                                    starting=f"正在安装 {detail}，手机可能要求确认安装",
                                    waiting="手机正在显示安装确认，请在手机或实时画面中点击继续安装；密码或验证需要在手机上完成",
                                    expired="分包装载包安装超时。请在手机上确认安装或取消提示后重试")
                for directory in bundle.obb:
                    size = sum(item.stat().st_size for item in Path(directory).rglob("*") if item.is_file())
                    self._publish_install(session, "installing",
                                          f"正在推送资源 {Path(directory).name}（{size / 1024**2:.0f} MiB），请勿断开连接")
                    self._push_obb(adb, serial, directory)
            message = "安装完成" + ("，资源已推送" if bundle.obb else "")
            self._publish_install(session, "installed", message)
            return {"status": "installed", **bundle.public()}
        except Exception as exc:
            self._publish_install(session, "failed", str(exc))
            raise
        finally:
            with session.lock:
                session.installing = False

    def simulators(self):
        android = {"available": False, "avds": [], "error": None}
        sdk = Path(os.getenv("ANDROID_HOME") or os.getenv("ANDROID_SDK_ROOT") or android_sdk())
        emulator = shutil.which("emulator") or str(sdk / "emulator" / ("emulator.exe" if os.name == "nt" else "emulator"))
        if Path(emulator).is_file():
            try:
                output = subprocess.run([emulator, "-list-avds"], capture_output=True, timeout=10)
                android = {"available": output.returncode == 0,
                           "avds": output.stdout.decode(errors="replace").splitlines(), "error": None}
            except (OSError, subprocess.TimeoutExpired):
                android["error"] = "Android Emulator 扫描超时"
        else:
            android["error"] = "未安装 Android SDK Emulator"
        if self.android_plugin.valid():
            android["available"] = True
            android["error"] = None
            builtin = sorted(p.stem for p in self.android_plugin.avd_home.glob('*.ini') if self.android_plugin.owns_avd(p.stem))
            android["avds"] = builtin + [a for a in android["avds"] if a not in builtin]
        ios = {"available": False, "devices": [], "error": None}
        if shutil.which("xcrun"):
            try:
                raw = run_simulator(["xcrun", "simctl", "list", "devices", "available", "-j"], timeout=15)
                listing = json.loads(raw)
                ios["devices"] = [{"udid": d["udid"], "name": d["name"], "state": d["state"],
                                    "runtime": runtime.rsplit(".", 1)[-1].replace("-", " ", 1)}
                                   for runtime, group in listing.get("devices", {}).items()
                                   if ".iOS-" in runtime for d in group]
                ios["available"] = True
            except (AgentError, ValueError):
                ios["error"] = "iOS Simulator 设备扫描失败"
        else:
            ios["error"] = "iOS Simulator 需要 macOS 和 Xcode"
        return {"android": android, "ios": ios,
                "ios_input": bool(idb_executable() and shutil.which("idb_companion"))}

    def input_simulator(self, key, action, x, y, x2=None, y2=None, duration_ms=450, acceleration=0):
        session = self.session(key, start_frames=False)
        if session.config.get("mode") not in {"adb", "android-emulator", "ios-simulator"}:
            raise ConfigError("当前会话不支持网页直接输入")
        with session.lock, session.device.lock:
            session.require_power()
            if session.running or session.planning:
                raise TaskError("任务执行或规划期间不能手动操作模拟器")
            values = [x, y] + ([x2, y2] if action == "swipe" else [])
            if action not in {"tap", "swipe"} or any(type(v) is not int or v < 0 for v in values):
                raise ConfigError("无效的模拟器输入")
            frame = session.device.screenshot()
            if x >= frame.width or y >= frame.height or (action == "swipe" and (x2 >= frame.width or y2 >= frame.height)):
                raise ConfigError("输入坐标超出模拟器画面")
            if action == "tap":
                session.device.tap(x, y)
            else:
                acceleration = swipe_acceleration(acceleration)
                if type(duration_ms) is not int or not 100 <= duration_ms <= 5000:
                    raise ConfigError('滑动时长必须为 100 到 5000 毫秒')
                extra = {'acceleration': acceleration} if acceleration else {}
                session.device.swipe(x, y, x2, y2, duration_ms, **extra)
        return {"status": "sent"}

    def add_simulator(self, platform, identifier, adapter_id, account, name, read_only=False, start=True):
        if adapter_id not in self.adapters:
            raise ConfigError("请选择已加载的游戏适配器")
        adapter = self.adapters[adapter_id]
        if adapter.platform != platform:
            raise ConfigError("模拟器平台与游戏适配器的 game.platform 不一致")
        if adapter.package.startswith("com.example.") or any(s.kind == "demo" for s in adapter.selectors.values()):
            raise ConfigError("请选择对应游戏的适配器")
        if not account.strip() or not name.strip():
            raise ConfigError("请填写模拟器名称与账号标签")
        with self.lock:
            if any(s.config.get("avd") == identifier or s.config.get("udid") == identifier for s in self.sessions.values()):
                raise ConfigError("该模拟器已经连接")
        if platform == "android":
            device = self._android_device(identifier, read_only)
            config = {"mode": "android-emulator", "avd": identifier, "read_only": read_only}
            if self.android_plugin.owns_avd(identifier):
                config['power_managed'] = True
                device.power_enabled = start
        elif platform == "ios":
            device = IOSSimulatorDevice(identifier)
            config = {"mode": "ios-simulator", "udid": identifier}
        else:
            raise ConfigError("不支持的模拟器平台")
        try:
            if start:
                device.screenshot()
        except Exception:
            device.close()
            raise
        with self.lock:
            if any(s.config.get("avd") == identifier or s.config.get("udid") == identifier for s in self.sessions.values()):
                device.close()
                raise ConfigError("该模拟器已经连接")
            config.update({"id": uuid.uuid4().hex[:12], "name": name, "account": account,
                           "adapter_id": adapter_id, "serial": identifier, "platform": platform})
            session = Session(self, config, adapter, device)
            if config.get('power_managed'):
                session.power_state = 'on' if start else 'off'
            self.sessions[config["id"]] = session
            self.settings["sessions"].append(config)
            self.save()
        if start:
            self._install_client(session)
        return session

    def simulator_action(self, key, action, path=None):
        session = self.session(key, start_frames=False)
        session.require_power()
        if session.config["mode"] not in {"android-emulator", "ios-simulator"}:
            raise ConfigError("请选择模拟器会话")
        if action == "install" and session.config["mode"] == "android-emulator":
            source = Path(path or "").expanduser().resolve()
            if source.is_file() and is_bundle_name(source.name):
                # Container installs need the multi-step flow; keep the action lock free meanwhile.
                return self.install_bundle(key, source)
        with session.lock, session.device.lock:
            if session.running or session.planning or session.installing:
                raise TaskError("请先停止任务或等待规划、安装结束")
            if action == "launch":
                session.device.launch(session.adapter.package)
            elif action == "back":
                session.device.back()
            elif action == "install":
                source = Path(path or "").expanduser().resolve()
                device = session.device.inner
                if session.config["mode"] == "android-emulator":
                    if not source.is_file() or source.suffix.lower() != ".apk":
                        raise ConfigError("请选择本机 APK 文件")
                    device._device()._run("install", "-r", str(source))
                else:
                    if not source.is_dir() or source.suffix.lower() != ".app":
                        raise ConfigError("请选择为 iOS Simulator 编译的 .app 目录")
                    device.start()
                    run_simulator(["xcrun", "simctl", "install", device.udid, str(source)], timeout=120)
            else:
                raise ConfigError("不支持的模拟器操作")
        return {"status": "sent"}

    def remove_simulator(self, key):
        with self.lock:
            session = self.session(key, start_frames=False)
            if session.config["mode"] not in {"android-emulator", "ios-simulator"}:
                raise ConfigError("请选择模拟器会话")
            with session.lock:
                if session.power_state in {'starting', 'stopping'}:
                    raise TaskError('请等待模拟器开关机完成')
                if session.running or session.planning or session.installing:
                    raise TaskError("请先停止任务或等待规划、安装结束")
                session.close()
                del self.sessions[key]
                self.settings["sessions"] = [s for s in self.settings["sessions"] if s["id"] != key]
                self.save()
        return {"status": "closed"}

    def install_client(self, key):
        session = self.session(key, start_frames=False)
        session.require_power()
        if session.config.get("mode") not in {"adb", "android-emulator"}:
            raise ConfigError("仅 Android ADB / 模拟器会话支持安装 PLAYOPS Link")
        with session.lock:
            if session.running or session.planning or session.installing:
                raise TaskError("请先停止任务或等待安装结束，再安装客户端")
            session.installing = True
        try:
            with session.device.lock:
                self._install_client(session)
        finally:
            with session.lock:
                session.installing = False
        return session.public()

    def remove_session(self, key):
        with self.lock:
            session = self.session(key, start_frames=False)
            with session.lock:
                if getattr(session, 'power_state', None) in {'starting', 'stopping'}:
                    raise TaskError('请等待模拟器开关机完成')
                if session.running or session.planning or session.installing:
                    raise TaskError("请先停止任务或等待规划、安装结束，再删除连接")
                session.close()
                del self.sessions[key]
                self.settings["sessions"] = [item for item in self.settings["sessions"] if item.get("id") != key]
                if session.config.get('mode') == 'demo':
                    self.settings['demo_deleted'] = True
                self.save()
        return {"closed": key}

    def detector_status(self):
        return self.detector_plugin.status()

    def install_detector(self, accepted=False):
        return self.detector_plugin.start(accepted)

    def agent_plugins(self):
        enabled = set(resolve_plugin_ids(self.settings.get('agent_plugins', DEFAULT_PLUGIN_IDS)))
        if 'region_detect' in enabled and not self.detector_status()['ready']:
            enabled.remove('region_detect')
        return [{**item, 'enabled': item['id'] in enabled} for item in plugin_catalog()]

    def set_agent_plugins(self, ids):
        selected = resolve_plugin_ids(ids)
        model = self.detector_plugin.require_model() if 'region_detect' in selected else None
        with self.lock:
            self.settings['agent_plugins'] = selected
            if model:
                self.settings['agent_model'] = dict(self.settings.get('agent_model') or {},
                                                    detector_model=model['path'], detector_labels=model['labels'])
            self.save()
        return self.agent_plugins()

    def device_link_snapshot(self):
        snapshot = self.device_link.snapshot()
        snapshot['latest'] = {'versionCode': CLIENT_VERSION_CODE, 'versionName': CLIENT_VERSION_NAME}
        for device in snapshot.get('devices', []):
            device['needsUpdate'] = int(device.get('versionCode') or 0) < CLIENT_VERSION_CODE
        return snapshot

    def device_link_pairing(self):
        return self.device_link.new_pairing()

    def device_link_remove(self, device_id):
        with self.lock:
            for key, session in list(self.sessions.items()):
                if session.config.get("mode") == "lan" and session.config.get("serial") == device_id:
                    session.close()
                    del self.sessions[key]
                    self.settings["sessions"] = [item for item in self.settings["sessions"] if item.get("id") != key]
        self.device_link.remove(device_id)
        self.save()

    def add_lan_session(self, device_id, adapter_id, account, name):
        linked = self.device_link.get(device_id)
        if linked is None:
            raise ConfigError("App 设备不存在，请先配对")
        if not linked.connected:
            raise ConfigError("App 设备未连接，请打开手机上的 PlayOps Link")
        adapter = self.adapters.get(adapter_id)
        if adapter is None:
            raise ConfigError("请选择已加载的游戏适配器")
        if adapter.platform != "android":
            raise ConfigError("App 连接仅支持 Android 适配器")
        if not account.strip() or len(account) > 128 or not name.strip():
            raise ConfigError("请填写设备名称与账号标签")
        with self.lock:
            if any(s.config.get("mode") == "lan" and s.config.get("serial") == device_id
                   for s in self.sessions.values()):
                raise ConfigError("该 App 设备已经加入工作台")
        device = LanDevice(linked)
        device.screenshot()
        with self.lock:
            config = {"id": uuid.uuid4().hex[:12], "name": name, "account": account,
                      "mode": "lan", "serial": device_id, "adapter_id": adapter_id, "platform": "android"}
            session = Session(self, config, adapter, device)
            self.sessions[config["id"]] = session
            self.settings["sessions"].append(config)
            self.save()
            return session

    def set_session_adapter(self, key, adapter_id):
        return self.adapter_service.set_session_adapter(key, adapter_id)

    def client_apk(self):
        for candidate in (self.root / "android-app" / "build-output" / "playops-link-debug.apk",
                          Path(__file__).parent / "assets" / "playops-link.apk"):
            if candidate.is_file():
                return candidate
        return None

    def client_update_info(self):
        return {'versionCode': CLIENT_VERSION_CODE, 'versionName': CLIENT_VERSION_NAME,
                'available': self.client_apk() is not None}

    def update_lan_client(self, device_id):
        linked = self.device_link.get(device_id)
        if linked is None:
            raise ConfigError('App 设备不存在，请先配对')
        if not linked.connected:
            raise ConfigError('App 设备未连接，请先打开手机上的 PlayOps Link')
        apk = self.client_apk()
        if apk is None:
            raise ConfigError('找不到 PLAYOPS Link 新版本 APK')
        payload = base64.b64encode(apk.read_bytes()).decode()
        result = LanDevice(linked).update(payload, CLIENT_VERSION_CODE, CLIENT_VERSION_NAME)
        return {'status': 'sent', 'message': result.get('message') or '更新已发送，请在手机上确认安装',
                'versionCode': CLIENT_VERSION_CODE, 'versionName': CLIENT_VERSION_NAME}

    def install_client_serial(self, serial):
        serial = str(serial or '').strip()
        if not serial or serial.startswith('-'):
            raise ConfigError('请选择一台 ADB 设备')
        apk = self.client_apk()
        if apk is None:
            raise ConfigError('找不到 PLAYOPS Link 新版本 APK')
        adb = self.adb_runtime.ensure()
        try:
            process = subprocess.run(
                [adb, '-s', serial, 'install', '-r', '--no-streaming', str(apk)],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=90,
                **process_options())
        except subprocess.TimeoutExpired as exc:
            raise ConfigError('ADB 安装超时，请确认手机已解锁并允许安装') from exc
        output = (process.stdout or '').strip()
        if process.returncode == 0 and 'Success' in output:
            return {'status': 'installed', 'message': 'PLAYOPS Link 已更新',
                    'versionCode': CLIENT_VERSION_CODE, 'versionName': CLIENT_VERSION_NAME}
        raise ConfigError(output[-400:] or 'ADB 安装失败')

    def _install_client(self, session):
        """Install/update the bundled PLAYOPS Link app; never fail the device session."""
        if session.config.get("mode") not in {"adb", "android-emulator"}:
            session.client_install = {"status": "skipped", "message": "仅 Android ADB / 模拟器自动安装客户端"}
            return
        apk = self.client_apk()
        if apk is None:
            session.client_install = {"status": "error", "message": "找不到 PLAYOPS Link APK"}
            return
        try:
            inner = session.device.inner
            transport = inner._device() if hasattr(inner, "_device") else inner
            adb, serial = transport.adb, transport.serial
            process = subprocess.run(
                [adb, "-s", serial, "install", "-r", "--no-streaming", str(apk)],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=45,
                **process_options())
            output = (process.stdout or "").strip()
            if process.returncode == 0 and "Success" in output:
                session.client_install = {"status": "installed", "package": "com.playops.link",
                                          "message": "PLAYOPS Link 客户端已自动安装"}
            else:
                session.client_install = {"status": "error",
                                          "message": (output[-400:] or "ADB 安装客户端失败")}
        except subprocess.TimeoutExpired:
            session.client_install = {"status": "error", "message": "PLAYOPS Link 安装超时；设备已连接，可稍后重试"}
        except Exception as exc:
            session.client_install = {"status": "error", "message": f"PLAYOPS Link 安装失败：{str(exc)[:300]}"}

    def add_session(self, serial, adapter_id, account, name):
        if adapter_id not in self.adapters:
            raise ConfigError("请选择已加载的游戏适配器")
        adapter = self.adapters[adapter_id]
        if adapter.platform != "android":
            raise ConfigError("ADB 仅支持 Android 适配器")
        if adapter.package.startswith("com.example.") or any(s.kind == "demo" for s in adapter.selectors.values()):
            raise ConfigError("请选择对应游戏的适配器")
        if not account.strip() or len(account) > 128 or not name.strip():
            raise ConfigError("请填写设备名称与账号标签")
        device = ADBDevice(serial, self.adb_runtime.ensure(), keep_awake=True, display_settings_path=self.display_settings_path(serial))
        try:
            device.screenshot()  # Validate authorization and connectivity before saving.
        except Exception:
            close = getattr(device, "close", None)
            if close:
                close()
            raise
        with self.lock:
            if any(s.config["serial"] == serial for s in self.sessions.values()):
                raise ConfigError("该设备已经连接")
            config = {"id": uuid.uuid4().hex[:12], "name": name, "account": account,
                      "mode": "adb", "serial": serial, "adapter_id": adapter_id}
            session = Session(self, config, adapter, device)
            self.sessions[config["id"]] = session
            self.settings["sessions"].append(config)
            self.save()
        self._install_client(session)
        return session

    def disconnect_wireless(self, address):
        address = endpoint(address)
        # Block a race with starting a task on this transport while disconnecting.
        with self.lock, ExitStack() as stack:
            matching = [s for s in self.sessions.values() if s.config.get("serial") == address]
            for session in matching:
                stack.enter_context(session.lock)
                if session.running or session.planning or session.installing:
                    raise TaskError("请先停止该设备的任务或等待安装结束，再断开 Wi-Fi")
            for session in matching:
                close = getattr(session.device.inner, "close", None)
                if close:
                    with session.device.lock:
                        close()
            return self.wireless.disconnect(address)

    def enable_wireless_tcpip(self, serial, port):
        with self.lock, ExitStack() as stack:
            for session in self.sessions.values():
                if session.config.get("serial") == serial:
                    stack.enter_context(session.lock)
                    if session.running or session.planning or session.installing:
                        raise TaskError("请先停止该 USB 设备的任务或等待安装结束，再切换 TCP/IP")
            return self.wireless.enable_tcpip(serial, port)

    def start_automatic_adapter(self, key, title=''):
        return self.adapter_service.start_automatic_adapter(key, title)

    def stop_automatic_adapter(self, key):
        return self.adapter_service.stop_automatic_adapter(key)

    def adapter_generation_status(self, key):
        return self.adapter_service.status(key)

    def publish_adapter(self, key, adapter_id, revision):
        return self.adapter_service.publish_adapter(key, adapter_id, revision)

    def adapter_delete_reason(self, key):
        return self.adapter_service.delete_reason(key)

    def delete_adapter(self, key):
        return self.adapter_service.delete_adapter(key)

    def delete_adapter_task(self, adapter_id, task_id):
        return self.adapter_service.delete_task(adapter_id, task_id)

    def session(self, key, start_frames=True):
        with self.lock:
            if key not in self.sessions:
                raise ConfigError("设备会话不存在")
            session = self.sessions[key]
        if start_frames and session.power_state not in {'off', 'starting', 'stopping'}:
            session.frames.touch()
            session.frames.start()
        return session

    def catalog(self):
        return self.adapter_service.catalog()

    def detail(self, key):
        session = self.session(key)
        with StoreContext(self.db_path) as store:
            runs = [r for r in store.status(session.config["account"]) if r["game"] == session.adapter.id]
            events = store.db.execute("SELECT * FROM events WHERE account=? AND game=? ORDER BY id DESC LIMIT 60",
                                      (session.config["account"], session.adapter.id)).fetchall()
            count = store.db.execute("SELECT COUNT(*) FROM actions WHERE account=? AND game=? AND status='verified'",
                                     (session.config["account"], session.adapter.id)).fetchone()[0]
        by_window = {(r["task"], r["window"]): r for r in runs}
        now = time.time()
        tasks = []
        for t in session.adapter.tasks:
            window = task_window(session.adapter, t, now)
            row = by_window.get((t.id, window))
            delete_reason = self.adapter_service.task_delete_reason(session.adapter, t.id)
            tasks.append({"id": t.id, "description": t.description, "schedule": t.schedule,
                          "interval_seconds": t.interval_seconds, "steps": len(t.steps),
                          "status": row["status"] if row else "pending", "window": window,
                          "attempts": row["attempts"] if row else 0, "error": row["error"] if row else None,
                          "risks": sorted(set(s.risk for s in t.steps)), "depends_on": t.depends_on,
                          "enabled": all(s.risk in session.adapter.allowed_risks for s in t.steps),
                          "deletable": not delete_reason, "delete_reason": delete_reason})
        public = session.public()
        public.update({"tasks": tasks, "runs": runs, "events": [{**dict(e), "detail": json.loads(e["detail"])} for e in events],
                       "verified_actions": count, "timezone": session.adapter.timezone, "reset_hour": session.adapter.reset_hour})
        return public

    def reset_demo(self):
        session = self.session('demo', start_frames=False)
        with session.lock:
            if session.running or session.planning:
                raise TaskError("请等待演示任务停止后重置")
            with session.device.lock:
                device = session.device.inner
                device.state = {"screen": "city", "daily_done": False, "help_done": False, "build_busy": False, "train_busy": False, "march_busy": False}
                device.actions.clear()
                device._save()
            with StoreContext(self.db_path) as store, store.transaction():
                key = (session.config["account"], session.adapter.id)
                for table in ["runs", "actions", "events"]:
                    store.db.execute(f"DELETE FROM {table} WHERE account=? AND game=?", key)
                store.event(*key, "platform", "demo_reset", {"message": "演示环境已重置"})
            session.result = []
            session.last_error = None
            session.latest_match = None
            session.started_at = None

    def close(self):
        for session in list(self.sessions.values()):
            session.close()
        self.device_link.close()


class StoreContext:
    def __init__(self, path):
        self.store = Store(path)

    def __enter__(self):
        return self.store

    def __exit__(self, *args):
        self.store.close()

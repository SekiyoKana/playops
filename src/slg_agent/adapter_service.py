"""Adapter catalog, automatic per-game YOLO task generation, publishing, and deletion."""
from __future__ import annotations

import logging
import re
import tempfile
import threading
from contextlib import ExitStack
from pathlib import Path

from .adapter_generation import (
    adapter_id_for_package,
    automatic_sources,
    generate,
    remove_task_from_bundle,
    require_training,
    task_id_for_title,
    verified_bundle,
)
from .agent_memory import AgentMemory
from .config import identifier, load_adapter
from .errors import AgentError, ConfigError, TaskCancelled, TaskError
from .game_identity import identify_game


class AdapterService:
    """Coordinate versioned adapters and automatic multi-task generation for Platform."""

    def __init__(self, platform):
        self.platform = platform

    def refresh_adapters(self):
        deleted = set(self.platform.settings.get("deleted_adapters", [])) - {"demo_slg", "android_manual"}
        builtins = Path(__file__).parent / "adapters"
        for name in ("demo_slg", "android_manual"):
            adapter = load_adapter(builtins / f"{name}.json")
            self.platform.adapters[adapter.id] = adapter
        for key, revision in self.platform.settings.get("adapter_revisions", {}).items():
            if key in deleted:
                continue
            try:
                identifier(key, "adapter ID")
                if type(revision) is not int or revision < 1:
                    continue
                folder = self.platform.runtime / "adapters" / key / f"v{revision}"
                adapter, _ = verified_bundle(folder)
                if adapter.id == key and adapter.revision == revision:
                    self.platform.adapters[key] = adapter
            except (AgentError, OSError, ValueError):
                logging.getLogger(__name__).warning("Could not restore YOLO adapter %s", key)

    def _existing_verified_folder(self, adapter_id: str) -> Path | None:
        current = self.platform.adapters.get(adapter_id)
        if current is not None and current.is_yolo:
            return current.path.parent
        return None

    def start_automatic_adapter(self, key: str, title: str = ""):
        platform = self.platform
        session = platform.session(key, start_frames=False)
        if session.config["mode"] not in {"adb", "android-emulator", "lan"}:
            raise ConfigError("请选择 Android 设备")
        require_training()
        title = title.strip()
        discover = not title
        title = title or "打开有明确每日刷新标识的任务页面"
        job = dict(status="running", stage="识别当前游戏", title=title, automatic=True)
        with platform.lock, session.lock:
            session.require_power()
            if (
                session.running
                or session.planning
                or session.installing
                or platform.adapter_jobs.get(key, {}).get("status") == "running"
            ):
                raise TaskError("请等待当前设备空闲")
            session.planning = True
            session.stop.clear()
            platform.adapter_jobs[key] = job

        def emit(stage):
            if session.stop.is_set():
                raise TaskCancelled("已停止生成适配器")
            with platform.lock:
                job["stage"] = stage

        def worker():
            try:
                self._generate_automatic_adapter(session, key, title, discover, job, emit)
            except TaskCancelled as exc:
                with platform.lock:
                    job.update(status="cancelled", stage=str(exc))
            except Exception as exc:
                if not isinstance(exc, AgentError):
                    logging.getLogger(__name__).exception("Automatic adapter generation failed")
                with platform.lock:
                    job.update(status="failed", stage=str(exc) if isinstance(exc, AgentError) else "生成失败，请检查服务日志")
            finally:
                with platform.lock, session.lock:
                    if platform.adapter_jobs.get(key) is job:
                        session.planning = False

        thread = threading.Thread(target=worker, daemon=True, name=f"auto-adapter-{key}")
        try:
            thread.start()
        except Exception:
            with platform.lock, session.lock:
                session.planning = False
                job.update(status="failed", stage="生成任务未能启动")
            raise
        return dict(job)

    def stop_automatic_adapter(self, key: str):
        platform = self.platform
        session = platform.session(key, start_frames=False)
        with platform.lock, session.lock:
            job = platform.adapter_jobs.get(key, {})
            if job.get("automatic") and job.get("status") == "running":
                session.request_stop()
                job["stage"] = "正在停止生成"
            return dict(job)

    def _generate_automatic_adapter(self, session, key, title, discover, job, emit):
        platform = self.platform
        try:
            aid, package, name = platform.assistant_identity(session, key)
        except ConfigError:
            identity = identify_game(session.device, platform.agent_model_client(), title)
            with session.lock:
                session.detected_game = identity
            aid, package, name = platform.assistant_identity(session, key)
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+", package):
            raise ConfigError("无法确认当前游戏的包名")
        adapter_id = adapter_id_for_package(package)
        tid = task_id_for_title(title)
        identifier(adapter_id, "adapter ID")
        with platform.lock, session.lock:
            if any(
                item is not job and item.get("status") == "running" and item.get("adapter") == adapter_id
                for item in platform.adapter_jobs.values()
            ):
                raise TaskError("此适配器已有版本正在生成")
            configured = (
                session.adapter
                if session.adapter.package == package
                else next((item for item in platform.adapters.values() if item.package == package), None)
            )
            timezone, reset_hour = (configured.timezone, configured.reset_hour) if configured else ("Asia/Shanghai", 0)
            existing_folder = self._existing_verified_folder(adapter_id)
            parent = platform.runtime / "adapters" / adapter_id
            parent.mkdir(parents=True, exist_ok=True)
            revision = max((int(p.name[1:]) for p in parent.glob("v*") if p.name[1:].isdigit()), default=0) + 1
            job.update(
                adapter=adapter_id,
                task_id=tid,
                revision=revision,
                game=name,
                package=package,
                timezone=timezone,
                reset_hour=reset_hour,
                schedule_source="adapter" if configured else "local",
            )

        directory = platform.agent_directory(aid)
        planner = platform.planner_model_factory()
        for attempt in range(7):
            emit("筛选已完成的导航记录")
            with AgentMemory(directory) as memory:
                sources = automatic_sources(memory, title)
            if sources:
                break
            if attempt == 6:
                raise ConfigError("已完成 6 次采集，仍缺少 3 条可独立回放的同路线记录")
            emit(f"自动采集导航轨迹 · 第 {attempt + 1}/6 次")
            if session.device.foreground_package() != package:
                session.device.launch(package)
                for _ in range(10):
                    if session.stop.wait(1):
                        raise TaskCancelled("已停止生成适配器")
                    if session.device.foreground_package() == package:
                        break
                else:
                    raise TaskError("未能打开目标游戏")
            platform.start_agent(
                key,
                dict(
                    goal=f"采集导航：{title}",
                    package=package,
                    game_name=name,
                    mode="task",
                    goal_mode=False,
                    inherit_context=False,
                    minutes=2,
                    max_actions=16,
                    max_model_calls=24,
                    plugins=["mobile_use"],
                    allowed_risks=["navigation"],
                    allowed_actions=["tap", "back"],
                    navigation_capture=True,
                    capture_title=title,
                    capture_daily=discover,
                ),
                capture_job=job,
            )
            session.worker.join()
            if session.stop.is_set():
                raise TaskCancelled("已停止生成适配器")
            with session.lock:
                state = session.agent_state or {}
                if state.get("status") != "completed":
                    raise TaskError(state.get("error") or state.get("phase") or "导航采集未完成")

        with tempfile.TemporaryDirectory(prefix=".build-", dir=parent) as temp:
            folder = Path(temp) / "bundle"
            with AgentMemory(directory, initialize=False) as memory:
                _, report = generate(
                    memory,
                    sources,
                    title,
                    package,
                    timezone,
                    reset_hour,
                    folder,
                    planner,
                    emit,
                    revision,
                    require_daily=discover,
                    stop=session.stop,
                    existing_folder=existing_folder,
                    task_id=tid,
                )
            emit("正在启用已通过回放的适配器")
            with platform.lock, session.lock:
                if session.stop.is_set():
                    raise TaskCancelled("已停止生成适配器")
                folder.rename(parent / f"v{revision}")
                job["report"] = report
                session.planning = False
                try:
                    self.publish_adapter(key, adapter_id, revision)
                finally:
                    # The outer worker releases the reservation with the final job status.
                    session.planning = True

    def status(self, key: str):
        platform = self.platform
        session = platform.session(key, start_frames=False)
        with platform.lock:
            if key in platform.adapter_jobs:
                return dict(platform.adapter_jobs[key])
        if session.config["mode"] not in {"adb", "android-emulator", "lan"}:
            return {"status": "idle"}
        try:
            _, package, name = platform.assistant_identity(session, key)
        except ConfigError:
            return {"status": "idle"}
        adapter_root = platform.runtime / "adapters"
        choices = sorted(
            [
                *adapter_root.glob(f"yolo.{package}/v*/verification.json"),
                *adapter_root.glob(f"yolo.{package}.*/v*/verification.json"),
            ],
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
        for path in choices:
            try:
                adapter, report = verified_bundle(path.parent)
            except (AgentError, OSError, ValueError):
                continue
            active = platform.adapters.get(adapter.id)
            if active and active.revision >= adapter.revision:
                continue
            if adapter.id in platform.settings.get("deleted_adapters", []):
                continue
            return dict(
                status="validated",
                stage="独立记录回放通过",
                adapter=adapter.id,
                revision=adapter.revision,
                game=name,
                package=package,
                report=report,
            )
        return {"status": "idle"}

    def publish_adapter(self, key: str, adapter_id: str, revision: int):
        platform = self.platform
        identifier(adapter_id, "adapter ID")
        session = platform.session(key, start_frames=False)
        _, package, _ = platform.assistant_identity(session, key)
        with platform.lock, ExitStack() as stack:
            current = platform.adapters.get(adapter_id)
            if current and revision < current.revision:
                raise ConfigError("已有更新的适配器版本")
            affected = [s for s in platform.sessions.values() if s is session or s.adapter.id == adapter_id]
            for item in affected:
                stack.enter_context(item.lock)
                if item.running or item.planning or item.installing or item.power_state in {"starting", "stopping"}:
                    raise TaskError("请等待关联设备空闲后启用适配器")
            folder = platform.runtime / "adapters" / adapter_id / f"v{revision}"
            if not (folder / "verification.json").is_file():
                raise ConfigError("适配器版本尚未通过回放验证")
            adapter, _ = verified_bundle(folder)
            if adapter.id != adapter_id or adapter.revision != revision or adapter.package != package:
                raise ConfigError("适配器版本与当前游戏不一致")
            if session.config["mode"] not in {"adb", "android-emulator", "lan"}:
                raise ConfigError("请选择 Android 设备")
            versions = platform.settings.setdefault("adapter_revisions", {})
            old_revision = versions.get(adapter_id)
            old_binding = session.config["adapter_id"]
            deleted = platform.settings.get("deleted_adapters", [])
            versions[adapter_id] = revision
            platform.settings["deleted_adapters"] = [item for item in deleted if item != adapter_id]
            session.config["adapter_id"] = adapter_id
            try:
                platform.save()
            except OSError:
                session.config["adapter_id"] = old_binding
                platform.settings["deleted_adapters"] = deleted
                if old_revision is None:
                    del versions[adapter_id]
                else:
                    versions[adapter_id] = old_revision
                raise
            platform.adapters[adapter_id] = adapter
            for item in affected:
                item.adapter = adapter
                item.selection = [task.id for task in adapter.tasks]
                item.result = []
                item.last_error = None
                item.latest_match = None
                item.current_task = item.current_step = None
            job = platform.adapter_jobs.get(key)
            if job and job.get("adapter") == adapter_id and job.get("revision") == revision:
                job.update(status="published", stage="已启用到当前设备")
        return adapter

    def delete_reason(self, key: str) -> str:
        platform = self.platform
        if key in {"demo_slg", "android_manual"}:
            return "系统适配器不可删除"
        names = {s.config.get("name", s.config["id"]) for s in platform.sessions.values() if s.adapter.id == key}
        names.update(s.get("name", s["id"]) for s in platform.settings["sessions"] if s.get("adapter_id") == key)
        return "请先为关联设备更换适配器或移除设备：" + "、".join(sorted(names)) if names else ""

    def delete_adapter(self, key: str):
        platform = self.platform
        with platform.lock:
            adapter = platform.adapters.get(key)
            if adapter is None:
                raise ConfigError("适配器不存在")
            reason = self.delete_reason(key)
            if reason:
                raise ConfigError(reason)
            previous = list(platform.settings.get("deleted_adapters", []))
            platform.settings["deleted_adapters"] = sorted(set(previous) | {key})
            try:
                platform.save()
            except Exception:
                platform.settings["deleted_adapters"] = previous
                platform.save()
                raise
            del platform.adapters[key]

    def task_delete_reason(self, adapter, task_id: str) -> str:
        if adapter.id in {"demo_slg", "android_manual"}:
            return "系统适配器任务不可删除"
        if not adapter.is_yolo:
            return "当前适配器不支持单独删除任务"
        dependents = [t.id for t in adapter.tasks if task_id in t.depends_on]
        if dependents:
            return "存在依赖任务：" + "、".join(dependents)
        if len(adapter.tasks) <= 1:
            return "最后一项任务不可单独删除，请删除整个适配器"
        busy = [
            s.config.get("name", s.config["id"])
            for s in self.platform.sessions.values()
            if s.adapter.id == adapter.id and (s.running or s.planning or s.installing)
        ]
        if busy:
            return "请先停止正在运行此适配器的设备：" + "、".join(sorted(busy))
        return ""

    def delete_task(self, adapter_id: str, task_id: str):
        platform = self.platform
        identifier(adapter_id, "adapter ID")
        identifier(task_id, "task ID")
        with platform.lock, ExitStack() as stack:
            adapter = platform.adapters.get(adapter_id)
            if adapter is None:
                raise ConfigError("适配器不存在")
            if adapter_id in {"demo_slg", "android_manual"} or not adapter.is_yolo:
                raise ConfigError("系统适配器不支持单独删除任务")
            affected = [s for s in platform.sessions.values() if s.adapter.id == adapter_id]
            for item in affected:
                stack.enter_context(item.lock)
                if item.running or item.planning or item.installing or item.power_state in {"starting", "stopping"}:
                    raise TaskError("请等待关联设备空闲后再删除任务")
            parent = platform.runtime / "adapters" / adapter_id
            revision = max((int(p.name[1:]) for p in parent.glob("v*") if p.name[1:].isdigit()), default=adapter.revision or 1) + 1
            with tempfile.TemporaryDirectory(prefix=".delete-", dir=parent) as temp:
                folder = Path(temp) / "bundle"
                remove_task_from_bundle(adapter.path.parent, task_id, folder, revision)
                final_folder = parent / f"v{revision}"
                folder.rename(final_folder)
            updated, _ = verified_bundle(final_folder)
            versions = platform.settings.setdefault("adapter_revisions", {})
            old_revision = versions.get(adapter_id)
            versions[adapter_id] = revision
            try:
                platform.save()
            except OSError:
                if old_revision is None:
                    del versions[adapter_id]
                else:
                    versions[adapter_id] = old_revision
                raise
            platform.adapters[adapter_id] = updated
            for item in affected:
                item.adapter = updated
                item.selection = [t.id for t in updated.tasks if t.id in item.selection] or [t.id for t in updated.tasks]
                item.result = []
                item.last_error = None
                item.latest_match = None
                item.current_task = item.current_step = None
        return updated

    def set_session_adapter(self, key: str, adapter_id: str):
        platform = self.platform
        with platform.lock:
            session = platform.session(key, start_frames=False)
            adapter = platform.adapters.get(adapter_id)
            if adapter is None:
                raise ConfigError("请选择已启用的游戏适配器")
            if session.config["mode"] == "demo":
                raise ConfigError("演示环境不支持更换游戏适配器")
            expected = "ios" if session.config["mode"] == "ios-simulator" else "android"
            if adapter.platform != expected:
                raise ConfigError("游戏适配器平台与当前设备不一致")
            if adapter.package.startswith("com.example.") or any(s.kind == "demo" for s in adapter.selectors.values()):
                raise ConfigError("请先配置真实游戏包名和识别条件")
            with session.lock:
                if session.power_state in {"starting", "stopping"}:
                    raise TaskError("请等待模拟器开关机完成")
                if session.running or session.planning or session.installing:
                    raise TaskError("请等待当前任务、规划或安装结束，再更换适配器")
                old = session.adapter
                old_config = dict(session.config)
                session.adapter = adapter
                session.config["adapter_id"] = adapter.id
                try:
                    platform.save()
                except Exception:
                    session.adapter = old
                    session.config.clear()
                    session.config.update(old_config)
                    raise
                session.selection = [t.id for t in adapter.tasks]
                session.result = []
                session.last_error = None
                session.latest_match = None
                session.current_task = session.current_step = None
            return session

    def catalog(self) -> list[dict]:
        return [
            {
                "id": a.id,
                "package": a.package,
                "platform": a.platform,
                "timezone": a.timezone,
                "reset_hour": a.reset_hour,
                "tasks": len(a.tasks),
                "selectors": len(a.selectors),
                "allowed_risks": sorted(a.allowed_risks),
                "demo": a.id == "demo_slg" or any(s.kind == "demo" for s in a.selectors.values()),
                "manual_only": not a.tasks,
                "ready": bool(a.is_yolo),
                "revision": a.revision,
                "schema": a.schema,
                "deletable": not self.delete_reason(a.id),
                "delete_reason": self.delete_reason(a.id),
            }
            for a in self.platform.adapters.values()
        ]

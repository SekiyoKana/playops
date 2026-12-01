from __future__ import annotations

import json
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

from .config import Adapter, Step, Task
from .device import Device, Frame
from .errors import AgentError, AttentionRequired, ConfigError, TaskError, TaskCancelled
from .store import Store
from .vision import Match, Vision


def task_window(adapter: Adapter, task: Task, now: float | None = None) -> str:
    now = time.time() if now is None else now
    if task.schedule == "interval":
        return f"interval:{int(now // task.interval_seconds)}"
    local = datetime.fromtimestamp(now, timezone.utc).astimezone(ZoneInfo(adapter.timezone))
    day = local.date() if local.hour >= adapter.reset_hour else local.date() - timedelta(days=1)
    return f"daily:{day.isoformat()}"


def select_tasks(adapter: Adapter, selected: list[str] | None = None) -> list[Task]:
    tasks = {t.id: t for t in adapter.tasks}
    chosen = set(tasks if selected is None else selected)
    if not chosen <= tasks.keys():
        raise ConfigError(f"Unknown tasks: {sorted(chosen - tasks.keys())}")
    def include(key):
        for dep in tasks[key].depends_on:
            chosen.add(dep)
            include(dep)
    for key in list(chosen):
        include(key)
    return [t for t in adapter.tasks if t.id in chosen]


class Runner:
    def __init__(self, adapter: Adapter, device: Device, vision: Vision, store: Store,
                 account: str, artifact_dir: Path, emit: Callable[[dict], None] | None = None,
                 should_stop: Callable[[], bool] | None = None):
        if not account or len(account) > 128:
            raise ConfigError("Account must be a nonempty label of at most 128 characters")
        self.adapter, self.device, self.vision, self.store = adapter, device, vision, store
        self.account, self.artifact_dir = account, artifact_dir
        self.emit = emit or (lambda event: print(json.dumps(event, ensure_ascii=False), flush=True))
        self.owner = uuid.uuid4().hex
        self.should_stop = should_stop or (lambda: False)
        self.resources = [device.identity, "account:" + json.dumps([adapter.id, account])]
        self.last_frame: Frame | None = None

    def _heartbeat(self):
        if self.should_stop():
            raise TaskCancelled("Stopped by user")
        for resource in self.resources:
            self.store.heartbeat(resource, self.owner, self.adapter.lease_seconds)

    def _event(self, task: str, kind: str, **detail):
        self.store.event(self.account, self.adapter.id, task, kind, detail)
        self.emit({"time": datetime.now(timezone.utc).isoformat(), "account": self.account,
                   "task": task, "event": kind, **detail})

    def _find(self, name: str, frame: Frame) -> Match | None:
        self._heartbeat()
        result = self.vision.find(name, frame)
        self._heartbeat()
        return result

    def _observe(self) -> Frame:
        self._heartbeat()
        if self.adapter.is_yolo and not self._target_game_in_foreground():
            raise AttentionRequired('请先打开适配器对应的游戏')
        frame = self.device.screenshot()
        self.last_frame = frame
        for selector in self.adapter.blocked:
            if self._find(selector, frame):
                raise AttentionRequired(f"Blocked screen detected: {selector}")
        return frame

    def _target_game_in_foreground(self):
        identify = getattr(self.device, 'foreground_package', None)
        return identify is not None and identify() == self.adapter.package

    def _await(self, name: str, timeout: float, alternatives=()) -> bool:
        end = time.monotonic() + timeout
        while True:
            frame = self._observe()
            if self._find(name, frame) and not any(self._find(other, frame) for other in alternatives):
                return True
            remaining = end - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(min(self.adapter.step_poll_seconds, remaining))

    def _evidence(self, task: str) -> str | None:
        if not self.last_frame:
            return None
        folder = self.artifact_dir / self.owner
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"{task}.png"
        target.write_bytes(self.last_frame.png)
        return str(target.resolve())

    def _step(self, task: Task, key, step: Step, frame=None):
        frame = self._observe() if frame is None else frame
        prior = self.store.last_action(key, step.id)
        if self._find(step.expect, frame):
            if prior and prior["status"] == "pending":
                self.store.verify_action(prior["id"])
            self._event(task.id, "step_satisfied", step=step.id)
            return
        if prior and prior["status"] != "resolved_by_operator" and not step.replay_safe:
            raise AttentionRequired(f"Previous input for {step.id} exists, but its result cannot be verified")
        if step.action == "wait":
            if not self._await(step.expect, step.timeout):
                raise TaskError(f"Timed out waiting for {step.expect}")
            return
        match = None
        if step.target:
            match = self._find(step.target, frame)
            if not match:
                if task.routes:
                    raise AttentionRequired(f'目标缺失或不唯一 {step.target}')
                if step.optional:
                    self._event(task.id, "step_skipped", step=step.id, reason="optional target absent")
                    return
                # Re-observe slow-loading UI; never click a remembered coordinate.
                if not self._await(step.target, step.timeout):
                    raise TaskError(f"Target not found: {step.target}")
                frame = self._observe()
                match = self._find(step.target, frame)
                if not match:
                    raise TaskError(f"Target changed before input: {step.target}")
        if self.store.action_count(key) >= self.adapter.max_actions:
            raise AttentionRequired("Maximum actions per task window exceeded")
        if task.routes and task_window(self.adapter, task) != key[3]:
            raise AttentionRequired('任务周期已重置，请核实后按新周期运行')
        if task.routes and not self._target_game_in_foreground():
            raise AttentionRequired('游戏已离开前台，操作暂停')
        self._heartbeat()
        detail = {"action": step.action, "target": step.target, "risk": step.risk}
        if task.routes:
            detail.update(expect=step.expect, adapter_revision=self.adapter.revision)
        if match:
            detail.update({"box": match.box, "confidence": match.confidence})
        action_id = self.store.begin_action(key, step.id, detail)
        self._event(task.id, "action_pending", step=step.id, action_id=action_id, **detail)
        try:
            self._heartbeat()
            if step.action == "tap":
                self.device.tap(*match.center(frame))
            elif step.action == "launch":
                self.device.launch(self.adapter.package)
            elif step.action == "back":
                self.device.back()
            elif step.action == "swipe":
                b = step.data["path"]
                coordinates = [min((frame.width if i % 2 == 0 else frame.height) - 1,
                                   int(v * (frame.width if i % 2 == 0 else frame.height))) for i, v in enumerate(b)]
                acceleration = step.data.get('acceleration', 0)
                extra = {'acceleration': acceleration} if acceleration else {}
                self.device.swipe(*coordinates, int(step.data.get("duration_ms", 400)), **extra)
            alternatives = tuple(state for state in (task.final, *(state for state, _ in task.routes))
                                 if task.routes and state != step.expect)
            if not self._await(step.expect, step.timeout, alternatives):
                raise TaskError(f"Action result not confirmed: {step.expect}")
        except AgentError as e:
            if not step.replay_safe:
                raise AttentionRequired(f"Input {step.id} may have executed; verification failed: {e}") from e
            raise
        self.store.verify_action(action_id)
        self._event(task.id, "action_verified", step=step.id, action_id=action_id)

    def _run_routes(self, task, key):
        steps = {step.id: step for step in task.steps}
        frame = self._observe()
        routes = dict(task.routes)
        state_selectors = (task.final, *routes)
        for pending in self.store.pending_actions(key):
            step = steps.get(pending['step'])
            prior_detail = json.loads(pending['detail'])
            if (not step or prior_detail.get('expect') != step.expect
                    or prior_detail.get('adapter_revision') != self.adapter.revision):
                raise AttentionRequired('当前版本缺少原动作的结果校验条件')
            if self._find(step.expect, frame) and not any(
                    self._find(state, frame) for state in state_selectors if state != step.expect):
                self.store.verify_action(pending['id'])
            elif not step.replay_safe or prior_detail.get('risk') != 'navigation':
                raise AttentionRequired(f'未能核实动作 {step.id}')
            else:
                self.store.supersede_action(pending['id'])
        visited = set()
        while True:
            matches = [selector for selector in state_selectors if self._find(selector, frame)]
            if len(matches) != 1:
                raise AttentionRequired('界面状态未识别' if not matches else '多个界面状态同时匹配')
            state = matches[0]
            if state == task.final:
                return
            if state in visited:
                raise AttentionRequired(f'检测到重复任务状态 {state}')
            visited.add(state)
            step = steps[routes[state]]
            self._event(task.id, 'decision_branch', state=state, step=step.id)
            self._step(task, key, step, frame)
            frame = self._observe()

    def run(self, selected: list[str] | None = None) -> list[dict]:
        tasks = select_tasks(self.adapter, selected)
        # Validate the complete selection before any device input.
        for task in tasks:
            for step in task.steps:
                if step.risk not in self.adapter.allowed_risks:
                    raise ConfigError(f"Task {task.id} uses disallowed risk {step.risk}; select other tasks or configure policy.allowed_risks")
        acquired = []
        try:
            for resource in self.resources:
                if not self.store.lock_device(resource, self.owner, self.adapter.lease_seconds):
                    raise TaskError(f"Device or account already has an active worker: {resource}")
                acquired.append(resource)
            results = []
            cycle_time = time.time()
            windows = {t.id: task_window(self.adapter, t, cycle_time) for t in self.adapter.tasks}
            unresolved = self.store.unresolved(self.account, self.adapter.id, windows)
            if unresolved:
                return [{"task": r["task"], "window": r["window"], "status": "attention",
                         "error": "An unresolved operation requires retry or explicit operator resolution"} for r in unresolved]
            for task in tasks:
                self._heartbeat()
                key = (self.account, self.adapter.id, task.id, task_window(self.adapter, task, cycle_time))
                dependencies = [next(t for t in self.adapter.tasks if t.id == d) for d in task.depends_on]
                if any(not self.store.completed((self.account, self.adapter.id, d.id, task_window(self.adapter, d, cycle_time))) for d in dependencies):
                    results.append({"task": task.id, "status": "dependency_pending"})
                    continue
                if not self.store.claim(key, self.owner, self.adapter.lease_seconds, task.max_attempts):
                    row = self.store.db.execute("SELECT status, attempts FROM runs WHERE account=? AND game=? AND task=? AND window=?", key).fetchone()
                    status = "already_complete" if row and row["status"] == "complete" else (row["status"] if row else "unavailable")
                    results.append({"task": task.id, "status": status, "skipped": True})
                    continue
                self._event(task.id, "task_started", window=key[3], **(
                    {'adapter_revision': self.adapter.revision} if self.adapter.revision else {}))
                try:
                    if task.routes:
                        self._run_routes(task, key)
                    else:
                        for step in task.steps:
                            self._step(task, key, step)
                        if not self._await(task.final, 5):
                            raise TaskError(f"Final task result not confirmed: {task.final}")
                    self._heartbeat()
                    self.store.finish(key, self.owner, "complete")
                    self._event(task.id, "task_complete", window=key[3], screenshot=self._evidence(task.id))
                    results.append({"task": task.id, "status": "complete"})
                except AgentError as e:
                    status = "attention" if isinstance(e, AttentionRequired) else ("cancelled" if isinstance(e, TaskCancelled) else "failed")
                    evidence = self._evidence(task.id)
                    self.store.finish(key, self.owner, status, str(e))
                    self._event(task.id, "task_" + status, error=str(e), screenshot=evidence)
                    results.append({"task": task.id, "status": status, "error": str(e), "screenshot": evidence})
                    # No other tasks run after an unverified side effect or blocked screen.
                    if status in {"attention", "cancelled"}:
                        break
            return results
        finally:
            for resource in reversed(acquired):
                self.store.unlock_device(resource, self.owner)


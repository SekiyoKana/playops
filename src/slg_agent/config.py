from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .errors import ConfigError

RISKS = {"navigation", "reward", "alliance_help", "construction", "training", "gather", "premium", "combat", "account"}
ACTIONS = {"tap", "swipe", "back", "launch", "wait"}


def number(value: Any, name: str, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
        raise ConfigError(f"{name} must be between {low} and {high}")
    return float(value)


def unit_box(value: Any, name: str) -> tuple[float, float, float, float]:
    if not isinstance(value, list) or len(value) != 4:
        raise ConfigError(f"{name} must be [left, top, right, bottom] in normalized coordinates")
    b = tuple(number(x, name, 0, 1) for x in value)
    if b[0] >= b[2] or b[1] >= b[3]:
        raise ConfigError(f"{name} has an empty or reversed rectangle")
    return b


def identifier(value: Any, name: str) -> str:
    if not isinstance(value, str) or value in {".", ".."} or not re.fullmatch(r"[a-zA-Z0-9_.-]+", value):
        raise ConfigError(f"Invalid {name}: {value!r}")
    return value


@dataclass(frozen=True)
class Selector:
    id: str
    kind: str
    data: dict[str, Any]


@dataclass(frozen=True)
class Step:
    id: str
    action: str
    target: str | None
    expect: str
    risk: str
    replay_safe: bool
    timeout: float
    optional: bool
    data: dict[str, Any]


@dataclass(frozen=True)
class Task:
    id: str
    description: str
    schedule: str
    interval_seconds: int
    max_attempts: int
    steps: tuple[Step, ...]
    final: str
    depends_on: tuple[str, ...]
    routes: tuple[tuple[str, str], ...] = ()
    detector: Path | None = None
    labels: tuple[str, ...] = ()


@dataclass(frozen=True)
class Adapter:
    path: Path
    id: str
    package: str
    timezone: str
    reset_hour: int
    selectors: dict[str, Selector]
    tasks: tuple[Task, ...]
    allowed_risks: frozenset[str]
    min_confidence: float
    blocked: tuple[str, ...]
    lease_seconds: int
    step_poll_seconds: float
    max_actions: int
    platform: str = "android"
    detector: Path | None = None
    labels: tuple[str, ...] = ()
    revision: int | None = None
    schema: int | None = None

    @property
    def is_yolo(self) -> bool:
        return bool(self.detector or any(task.detector for task in self.tasks))


def _resolve_detector(parent: Path, relative: Any, raw_labels: Any) -> tuple[str, Path, tuple[str, ...]]:
    if not isinstance(relative, str) or not relative.strip():
        raise ConfigError("适配器目录中缺少 ONNX 模型")
    resolved = (parent / relative).resolve()
    if not resolved.is_relative_to(parent) or not resolved.is_file() or resolved.suffix != ".onnx":
        raise ConfigError("适配器目录中缺少 ONNX 模型")
    if not isinstance(raw_labels, list) or not 1 <= len(raw_labels) <= 128:
        raise ConfigError("无效的 YOLO 类别列表")
    labels = tuple(identifier(name, "YOLO 类别") for name in raw_labels)
    if len(set(labels)) != len(labels):
        raise ConfigError("YOLO 类别重复")
    return relative, resolved, labels


def load_adapter(path: str | Path) -> Adapter:
    path = Path(path).resolve()
    try:
        with path.open("rb") as f:
            raw = json.load(f)
        return _parse(path, raw)
    except (OSError, KeyError, TypeError, ValueError, ZoneInfoNotFoundError) as e:
        raise ConfigError(f"Invalid adapter {path}: {e}") from e


def _parse(path: Path, raw: dict) -> Adapter:
    if not isinstance(raw, dict):
        raise ConfigError("适配器必须为 JSON 对象")
    for section in ["game", "selectors", "policy", "runtime"]:
        if section in raw and not isinstance(raw[section], dict):
            raise ConfigError(f"{section} must be a JSON object")
    if not isinstance(raw.get("tasks"), list):
        raise ConfigError("tasks must be a list of JSON objects")
    game = raw["game"]
    game_id = identifier(game["id"], "game.id")
    package = game["package"]
    platform = game.get("platform", "android")
    if platform not in {"android", "ios"}:
        raise ConfigError("game.platform must be android or ios")
    pattern = r"[a-zA-Z][a-zA-Z0-9_-]*(\.[a-zA-Z0-9_-]+)+" if platform == "ios" else r"[a-zA-Z][a-zA-Z0-9_]*(\.[a-zA-Z0-9_]+)+"
    if not isinstance(package, str) or not re.fullmatch(pattern, package):
        raise ConfigError("game.package must be a valid application identifier")
    timezone = game.get("timezone", "Asia/Shanghai")
    ZoneInfo(timezone)
    reset_hour = game.get("reset_hour", 0)
    if type(reset_hour) is not int or not 0 <= reset_hour <= 23:
        raise ConfigError("game.reset_hour must be an integer from 0 to 23")

    builtin = (
        path == (Path(__file__).parent / "adapters" / f"{game_id}.json").resolve()
        and game_id in {"demo_slg", "android_manual"}
    )
    detector: Path | None = None
    labels: tuple[str, ...] = ()
    revision: int | None = None
    schema: int | None = None
    default_detector_rel: str | None = None
    detector_registry: dict[str, tuple[Path, tuple[str, ...]]] = {}

    if not builtin:
        schema = raw.get("schema")
        if schema not in {1, 2} or type(raw.get("revision")) is not int or raw["revision"] < 1:
            raise ConfigError("无效的 YOLO 适配器版本")
        revision = raw["revision"]
        if schema == 1 or "detector" in raw:
            rel, resolved, parsed_labels = _resolve_detector(path.parent, raw.get("detector"), raw.get("labels"))
            default_detector_rel = rel
            detector, labels = resolved, parsed_labels
            detector_registry[rel] = (resolved, parsed_labels)
        if schema == 2:
            for item in raw["tasks"]:
                if not isinstance(item, dict):
                    raise ConfigError("Every task must be a JSON object with a steps list")
                if "detector" in item:
                    rel, resolved, parsed_labels = _resolve_detector(path.parent, item.get("detector"), item.get("labels"))
                    existing = detector_registry.get(rel)
                    if existing and existing != (resolved, parsed_labels):
                        raise ConfigError(f"YOLO 模型类别定义不一致：{rel}")
                    detector_registry[rel] = (resolved, parsed_labels)
                elif default_detector_rel is None:
                    raise ConfigError("每个 YOLO 任务都需要绑定 ONNX 模型与类别列表")
            if not detector_registry:
                raise ConfigError("适配器目录中缺少 ONNX 模型")

    is_yolo_bundle = not builtin
    selectors: dict[str, Selector] = {}
    for key, d in raw["selectors"].items():
        if not isinstance(d, dict):
            raise ConfigError(f"Selector {key} must be a JSON object")
        identifier(key, "selector ID")
        kind = d["kind"]
        if kind not in ({"yolo", "all", "any"} if is_yolo_bundle else {"demo", "template", "ocr", "vlm", "all", "any"}):
            raise ConfigError(f"Unknown selector kind: {kind}")
        if kind == "yolo":
            det_rel = d.get("detector", default_detector_rel)
            if det_rel not in detector_registry:
                raise ConfigError(f"无效的 YOLO 识别条件 {key}")
            _, det_labels = detector_registry[det_rel]
            if d.get("label") not in det_labels or type(d.get("unique", False)) is not bool:
                raise ConfigError(f"无效的 YOLO 识别条件 {key}")
        number(d.get("threshold", 0.85), f"{key}.threshold", 0.01, 1)
        if "roi" in d:
            unit_box(d["roi"], f"{key}.roi")
        if kind == "template":
            if not isinstance(d.get("image"), str):
                raise ConfigError(f"{key}.image is required")
            image = (path.parent / d["image"]).resolve()
            if not image.is_file():
                raise ConfigError(f"Template does not exist: {image}")
            scales = d.get("scales", [1.0])
            if not isinstance(scales, list) or not 1 <= len(scales) <= 20:
                raise ConfigError(f"{key}.scales must contain 1 to 20 scale factors")
            for scale in scales:
                number(scale, f"{key}.scales", 0.1, 10)
        if kind in {"ocr", "vlm"} and (not isinstance(d.get("text"), str) or not d["text"].strip()):
            raise ConfigError(f"{key}.text is required")
        if kind == "demo":
            unit_box(d["box"], f"{key}.box")
        if kind in {"all", "any"} and (not isinstance(d.get("selectors"), list) or not d["selectors"]):
            raise ConfigError(f"{key}.selectors must be a nonempty list")
        selectors[key] = Selector(key, kind, d)

    def check_selector(key: str, visiting: set[str]):
        if key not in selectors:
            raise ConfigError(f"Unknown composite selector reference: {key}")
        if key in visiting:
            raise ConfigError(f"Composite selector cycle: {key}")
        s = selectors[key]
        if s.kind in {"all", "any"}:
            for child in s.data["selectors"]:
                check_selector(child, visiting | {key})

    for key in selectors:
        check_selector(key, set())

    def selector_matches_detector(key: str, expected_rel: str) -> bool:
        s = selectors[key]
        if s.kind == "yolo":
            return s.data.get("detector", default_detector_rel) == expected_rel
        if s.kind in {"all", "any"}:
            return all(selector_matches_detector(child, expected_rel) for child in s.data["selectors"])
        return False

    policy = raw.get("policy", {})
    allowed = frozenset(policy.get("allowed_risks", ["navigation", "reward", "alliance_help"]))
    if not allowed <= RISKS:
        raise ConfigError(f"Unknown allowed risks: {allowed - RISKS}")
    blocked = tuple(policy.get("blocked_selectors", []))
    if any(x not in selectors for x in blocked):
        raise ConfigError("Unknown blocked selector")

    tasks: list[Task] = []
    ids: set[str] = set()
    for d in raw["tasks"]:
        if not isinstance(d, dict) or not isinstance(d.get("steps"), list):
            raise ConfigError("Every task must be a JSON object with a steps list")
        key = identifier(d["id"], "task ID")
        if key in ids:
            raise ConfigError(f"Duplicate task: {key}")
        ids.add(key)
        schedule = d.get("schedule", "daily")
        if schedule not in {"daily", "interval"}:
            raise ConfigError(f"Unknown schedule: {schedule}")
        interval = d.get("interval_seconds", 1800)
        if type(interval) is not int or interval < 1:
            raise ConfigError("interval_seconds must be a positive integer")
        attempts = d.get("max_attempts", 2)
        if type(attempts) is not int or not 1 <= attempts <= 20:
            raise ConfigError("max_attempts must be an integer from 1 to 20")

        task_detector_rel = d.get("detector", default_detector_rel) if is_yolo_bundle else None
        task_detector: Path | None = None
        task_labels: tuple[str, ...] = ()
        if is_yolo_bundle:
            if task_detector_rel not in detector_registry:
                raise ConfigError(f"任务 {key} 缺少有效的 YOLO 模型")
            task_detector, task_labels = detector_registry[task_detector_rel]

        steps: list[Step] = []
        step_ids: set[str] = set()
        for s in d["steps"]:
            if not isinstance(s, dict):
                raise ConfigError(f"Every step of {key} must be a JSON object")
            sid = identifier(s["id"], "step ID")
            if sid in step_ids:
                raise ConfigError(f"Duplicate step in {key}: {sid}")
            step_ids.add(sid)
            action = s["action"]
            if action not in ACTIONS:
                raise ConfigError(f"Unsupported action: {action}")
            if platform == "ios" and action == "back":
                raise ConfigError("iOS adapters must tap an application back button instead of action=back")
            target = s.get("target")
            if (action == "tap" and target not in selectors) or (target is not None and target not in selectors):
                raise ConfigError(f"Unknown or missing target in {key}.{sid}")
            if action == "tap" and selectors[target].kind in {"all", "any"}:
                raise ConfigError(f"Tap target must identify one element: {key}.{sid}")
            expect = s["expect"]
            if expect not in selectors:
                raise ConfigError(f"Unknown expectation in {key}.{sid}: {expect}")
            risk = s.get("risk", "navigation" if action in {"launch", "back", "wait", "swipe"} else "")
            if risk not in RISKS:
                raise ConfigError(f"Explicit risk is required in {key}.{sid}")
            replay = s.get("replay_safe", False)
            optional = s.get("optional", False)
            if type(replay) is not bool or type(optional) is not bool:
                raise ConfigError("replay_safe and optional must be booleans")
            if is_yolo_bundle and (risk not in allowed or (replay and risk != "navigation") or optional):
                raise ConfigError(f"无效的生成任务动作策略 {key}.{sid}")
            if is_yolo_bundle and action != "tap":
                raise ConfigError(f"生成任务暂只支持识别目标后点击 {key}.{sid}")
            timeout = number(s.get("timeout", 15), f"{key}.{sid}.timeout", 0.05, 300)
            if action == "swipe":
                path_value = s["path"]
                if not isinstance(path_value, list) or len(path_value) != 4:
                    raise ConfigError(f"{key}.{sid}.path must be [x1, y1, x2, y2]")
                for coordinate in path_value:
                    number(coordinate, f"{key}.{sid}.path", 0, 1)
                if path_value[:2] == path_value[2:]:
                    raise ConfigError(f"{key}.{sid}.path must have different endpoints")
                number(s.get("duration_ms", 400), "duration_ms", 50, 5000)
                number(s.get("acceleration", 0), "acceleration", -1, 1)
            steps.append(Step(sid, action, target, expect, risk, replay, timeout, optional, s))
        final = d["final"]
        if not steps or final not in selectors:
            raise ConfigError(f"Task {key} needs steps and a valid final selector")
        routes: tuple[tuple[str, str], ...] = ()
        if is_yolo_bundle:
            if len(steps) > 40:
                raise ConfigError(f"任务分支过多 {key}")
            routes = tuple((step.data["when"], step.id) for step in steps)
            conditions = [condition for condition, _ in routes]
            if (
                any(condition not in selectors for condition in conditions)
                or len(set(conditions)) != len(conditions)
                or final in conditions
            ):
                raise ConfigError(f"无效的任务分支 {key}")
            if not selector_matches_detector(final, task_detector_rel):
                raise ConfigError(f"任务完成条件与任务模型不匹配 {key}")
            next_state = {step.data["when"]: step.expect for step in steps}
            for step in steps:
                if (
                    not selector_matches_detector(step.data["when"], task_detector_rel)
                    or not selector_matches_detector(step.expect, task_detector_rel)
                    or (step.target and not selector_matches_detector(step.target, task_detector_rel))
                ):
                    raise ConfigError(f"任务步骤引用了其他模型的识别条件 {key}.{step.id}")
                if step.action == "tap" and (
                    selectors[step.target].kind != "yolo" or not selectors[step.target].data.get("unique")
                ):
                    raise ConfigError(f"动作需要唯一目标 {key}.{step.id}")
                state, visited = step.data["when"], set()
                while state != final:
                    if state in visited or state not in next_state:
                        raise ConfigError(f"任务分支无法到达完成状态 {key}.{step.id}")
                    visited.add(state)
                    state = next_state[state]
        tasks.append(
            Task(
                key,
                d.get("description", key),
                schedule,
                interval,
                attempts,
                tuple(steps),
                final,
                tuple(d.get("depends_on", [])),
                routes,
                task_detector,
                task_labels,
            )
        )

    manual_only = game.get("manual_only", False)
    if type(manual_only) is not bool or (manual_only and tasks):
        raise ConfigError("game.manual_only must be boolean and requires an empty tasks list")
    if not tasks and not manual_only:
        raise ConfigError("At least one task is required")
    seen: set[str] = set()
    for t in tasks:
        # Ordering dependencies in the file makes CLI and model plans deterministic.
        if not set(t.depends_on) <= seen:
            raise ConfigError(f"Dependencies of {t.id} must appear before it")
        seen.add(t.id)
    runtime = raw.get("runtime", {})
    lease = runtime.get("lease_seconds", 120)
    if type(lease) is not int or not 30 <= lease <= 3600:
        raise ConfigError("lease_seconds must be an integer from 30 to 3600")
    actions = runtime.get("max_actions_per_task", 100)
    if type(actions) is not int or not 1 <= actions <= 1000:
        raise ConfigError("max_actions_per_task must be from 1 to 1000")
    return Adapter(
        path,
        game_id,
        package,
        timezone,
        reset_hour,
        selectors,
        tuple(tasks),
        allowed,
        number(policy.get("min_confidence", 0.85), "min_confidence", 0.01, 1),
        blocked,
        lease,
        number(runtime.get("poll_seconds", 0.5), "poll_seconds", 0.01, 30),
        actions,
        platform,
        detector,
        labels,
        revision,
        schema,
    )

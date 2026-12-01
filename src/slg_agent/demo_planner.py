"""Deterministic demo planner used by the built-in IRONHAVEN simulator."""
from __future__ import annotations

from dataclasses import dataclass

from .device import DemoDevice, Frame

NAVIGATION = "navigation"


@dataclass(frozen=True)
class Action:
    type: str
    label: str
    risk: str
    confidence: float
    box: tuple[float, float, float, float] | None = None
    reason: str = ""

    def to_dict(self) -> dict:
        return {
            "type": self.type,
            "label": self.label,
            "risk": self.risk,
            "confidence": self.confidence,
            "box": list(self.box) if self.box else None,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class Plan:
    screen: str
    actions: tuple[Action, ...] = ()
    rejected: tuple[tuple[dict, str], ...] = ()
    stop: bool = False
    note: str = ""


@dataclass(frozen=True)
class PlanContext:
    frame: Frame
    visited: tuple[str, ...]
    edges: tuple[tuple[str, str, str], ...]
    remaining_actions: int
    remaining_model_calls: int


class DemoPlanner:
    """Deterministic navigation planner for the built-in demo simulator."""

    uses_model = False
    TABS = (
        ("daily_tab", "每日任务"),
        ("alliance_tab", "联盟"),
        ("queues_tab", "建造与训练"),
        ("world_tab", "世界地图"),
    )

    def plan(self, context: PlanContext) -> Plan:
        visible = set(context.frame.metadata.get("visible", ()))
        screen = "未知界面"
        for key, title in (
            ("daily", "每日任务"),
            ("alliance", "联盟"),
            ("queues", "建造与训练"),
            ("world", "世界地图"),
            ("city", "主城"),
        ):
            if key in visible:
                screen = title
                break
        if "city" in visible:
            for tab, title in self.TABS:
                if title not in context.visited:
                    box = DemoDevice.boxes[tab]
                    action = Action("tap", title, NAVIGATION, 1.0, box, f"未访问入口：{title}")
                    return Plan(screen, (action,), (), False, "")
            return Plan(screen, (), (), True, "所有入口已访问")
        if screen != "未知界面":
            return Plan(screen, (Action("back", "返回", NAVIGATION, 1.0, None, "回到主城"),), (), False, "")
        return Plan(screen, (), (), True, "无法识别界面")

"""Unified model configuration across main assistant, watchdogs, and task planner."""
from __future__ import annotations

import os
from pathlib import Path

from .errors import ConfigError
from .model import ModelClient, validate_reasoning_effort

TASK_PLANNER_ROLE = "task_planner"
MODEL_OVERRIDE_ROLES = ("loop_watchdog", "progress_watchdog", TASK_PLANNER_ROLE)


class ModelConfigManager:
    """Manage single-source model settings persisted in platform.json."""

    def __init__(self, settings: dict, lock, save):
        self.settings = settings
        self.lock = lock
        self.save = save

    def main_settings(self) -> dict:
        """Resolve one main model, retaining legacy configuration until the next save."""
        agent = self.settings.get("agent_model")
        agent = agent if isinstance(agent, dict) else {}
        if agent.get("base_url") and agent.get("name"):
            return dict(agent)
        legacy = self.settings.get("model")
        legacy = legacy if isinstance(legacy, dict) else {}
        return {
            **agent,
            "base_url": legacy.get("base_url") or os.getenv("SLG_MODEL_BASE_URL", ""),
            "name": legacy.get("name") or os.getenv("SLG_MODEL_NAME", ""),
            "reasoning_effort": agent.get("reasoning_effort", legacy.get("reasoning_effort", "default")),
            "api_key": legacy.get("api_key") or os.getenv("SLG_MODEL_API_KEY", ""),
        }

    def model_public(self) -> dict:
        model = self.main_settings()
        return dict(
            base_url=model.get("base_url", ""),
            name=model.get("name", ""),
            has_key=bool(model.get("api_key")),
            reasoning_effort=model.get("reasoning_effort", "default"),
        )

    def model_client(self) -> ModelClient:
        model = self.main_settings()
        return ModelClient(
            model.get("base_url") or "https://api.openai.com/v1",
            model.get("name", ""),
            model.get("api_key", ""),
            reasoning_effort=model.get("reasoning_effort", "default"),
        )

    def set_model(self, base_url: str, name: str, api_key: str, reasoning_effort=None):
        metadata = {} if reasoning_effort is None else {"reasoning_effort": validate_reasoning_effort(reasoning_effort)}
        self._store_main(base_url, name, api_key, **metadata)

    def _store_main(self, base_url: str, name: str, api_key: str, **metadata):
        base_url, name = base_url.strip().rstrip("/"), name.strip()
        ModelClient(base_url, name)
        with self.lock:
            old = self.main_settings()
            same_endpoint = str(old.get("base_url", "")).strip().rstrip("/") == base_url
            self.settings["agent_model"] = dict(old, **metadata)
            self.settings["agent_model"].update(
                base_url=base_url,
                name=name,
                api_key=api_key or (old.get("api_key", "") if same_endpoint else ""),
            )
            self.settings.pop("model", None)
            self.save()

    def role_settings(self, role: str) -> dict:
        if role == TASK_PLANNER_ROLE:
            return self.settings.get("task_planner_model", {})
        return self.settings.get("agent_watchdog_models", {}).get(role, {})

    def agent_model_public(self) -> dict:
        model = self.main_settings()
        roles = {}
        for role in MODEL_OVERRIDE_ROLES:
            item = self.role_settings(role)
            roles[role] = dict(
                inherit=item.get("inherit", True),
                base_url=item.get("base_url", ""),
                name=item.get("name", ""),
                has_key=bool(item.get("api_key")),
                reasoning_effort=item.get("reasoning_effort", "default"),
            )
        return dict(
            base_url=model.get("base_url", ""),
            name=model.get("name", ""),
            has_key=bool(model.get("api_key")),
            roles=roles,
            unified=True,
            reasoning_effort=model.get("reasoning_effort", "default"),
            reasoning_effort_supported=True,
            user_screenshots_supported=True,
            context_window=model.get("context_window", 32768),
            detector_model=model.get("detector_model", ""),
            detector_labels=model.get("detector_labels", ""),
        )

    def set_agent_model(
        self,
        base_url: str,
        name: str,
        api_key: str,
        context_window: int = 32768,
        detector_model: str = "",
        detector_labels: str = "",
        reasoning_effort=None,
    ):
        if type(context_window) is not int or not 1024 <= context_window <= 1_000_000:
            raise ConfigError("模型上下文长度须为 1024 到 1000000 token")
        detector_model = detector_model.strip()
        if detector_model and (Path(detector_model).suffix.lower() != ".onnx" or not Path(detector_model).expanduser().is_file()):
            raise ConfigError("YOLO 检测模型须为存在的本机 ONNX 文件")
        metadata = {} if reasoning_effort is None else {"reasoning_effort": validate_reasoning_effort(reasoning_effort)}
        self._store_main(
            base_url,
            name,
            api_key,
            context_window=context_window,
            detector_model=detector_model,
            detector_labels=detector_labels.strip(),
            **metadata,
        )

    def set_watchdog_model(self, role: str, inherit=True, base_url="", name="", api_key="", reasoning_effort=None):
        if role not in {"loop_watchdog", "progress_watchdog"}:
            raise ConfigError("无效的 watchdog 模型角色")
        self.set_role_model(role, inherit, base_url, name, api_key, reasoning_effort)

    def set_role_model(self, role: str, inherit=True, base_url="", name="", api_key="", reasoning_effort=None):
        if role not in MODEL_OVERRIDE_ROLES:
            raise ConfigError("无效的模型角色")
        base_url, name = base_url.strip(), name.strip()
        if reasoning_effort is not None:
            validate_reasoning_effort(reasoning_effort)
        if not inherit:
            ModelClient(base_url, name)
        with self.lock:
            old = self.role_settings(role)
            # Never copy the main model's key to another endpoint implicitly.
            config = dict(
                inherit=bool(inherit),
                base_url=base_url,
                name=name,
                reasoning_effort=old.get("reasoning_effort", "default") if reasoning_effort is None else reasoning_effort,
                api_key=api_key or (old.get("api_key", "") if old.get("base_url") == base_url else ""),
            )
            if role == TASK_PLANNER_ROLE:
                self.settings["task_planner_model"] = config
            else:
                self.settings.setdefault("agent_watchdog_models", {})[role] = config
            self.save()

    def client_for_role(self, role: str = "main", fallback=None) -> ModelClient:
        if role != "main":
            if role not in MODEL_OVERRIDE_ROLES:
                raise ConfigError("无效的模型角色")
            override = self.role_settings(role)
            if not override.get("inherit", True):
                return ModelClient(
                    override.get("base_url", ""),
                    override.get("name", ""),
                    override.get("api_key", ""),
                    reasoning_effort=override.get("reasoning_effort", "default"),
                )
        return fallback() if fallback is not None else self.model_client()

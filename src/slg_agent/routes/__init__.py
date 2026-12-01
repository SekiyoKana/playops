"""Modular FastAPI route groups for the PLAYOPS local workbench."""
from __future__ import annotations

from .adapters import build_adapter_router
from .agent import build_agent_router, decode_agent_screenshot
from .devices import build_device_router
from .sessions import build_session_router

__all__ = [
    "build_adapter_router",
    "build_agent_router",
    "build_device_router",
    "build_session_router",
    "decode_agent_screenshot",
]

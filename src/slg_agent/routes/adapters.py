"""Adapter catalog, automatic per-game YOLO task generation, and task deletion routes."""
from __future__ import annotations

from fastapi import APIRouter
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ..errors import ConfigError


class AutomaticAdapterBody(BaseModel):
    title: str = Field(default='', max_length=120)


def build_adapter_router(platform) -> APIRouter:
    router = APIRouter()

    @router.get('/api/sessions/{key}/adapter-generation')
    def adapter_generation(key: str):
        return {**platform.adapter_generation_status(key), 'automatic_supported': True}

    @router.post('/api/sessions/{key}/adapter-generation/automatic', status_code=202)
    def generate_automatic_adapter(key: str, body: AutomaticAdapterBody):
        return platform.start_automatic_adapter(key, body.title)

    @router.post('/api/sessions/{key}/adapter-generation/automatic/stop')
    def stop_automatic_adapter(key: str):
        return platform.stop_automatic_adapter(key)

    @router.get('/api/adapters')
    def adapter_catalog():
        return {'adapters': platform.catalog()}

    @router.get("/api/adapters/{key}/source")
    def adapter_source(key: str):
        if key not in platform.adapters:
            raise ConfigError("适配器不存在")
        return Response(platform.adapters[key].path.read_text(), media_type="text/plain; charset=utf-8")

    @router.delete('/api/adapters/{key}')
    def delete_adapter(key: str):
        platform.delete_adapter(key)
        return {'id': key, 'adapters': platform.catalog()}

    @router.delete('/api/adapters/{key}/tasks/{task_id}')
    def delete_adapter_task(key: str, task_id: str):
        platform.delete_adapter_task(key, task_id)
        return {'adapter': key, 'task': task_id, 'adapters': platform.catalog()}

    return router

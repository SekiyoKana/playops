"""Autonomous game assistant, memory, progress, plugins, and model configuration routes."""
from __future__ import annotations

import base64
import binascii
import io
import re
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from ..agent_memory import AgentMemory, MEMORY_CATEGORIES
from ..agent_progress import TaskJournal
from ..errors import ConfigError
from ..memory_transfer import MAX_MEMORY_BYTES, export_memory, import_memory
from ..model import ReasoningEffort

MAX_SCREENSHOT_BYTES = 8 * 1024 * 1024
MAX_SCREENSHOT_BASE64 = 4 * ((MAX_SCREENSHOT_BYTES + 2) // 3)


def decode_agent_screenshot(encoded):
    if encoded is None:
        return None
    try:
        data = base64.b64decode(encoded, validate=True)
        if len(data) > MAX_SCREENSHOT_BYTES:
            raise ConfigError('截图大小不能超过 8 MiB')
        with Image.open(io.BytesIO(data), formats=['PNG', 'JPEG', 'WEBP']) as source:
            if source.width * source.height > 24_000_000:
                raise ConfigError('截图不能超过 2400 万像素')
            image = ImageOps.exif_transpose(source)
            image.thumbnail((1600, 1600))
            output = io.BytesIO()
            image.convert('RGB').save(output, 'PNG')
        return output.getvalue()
    except (binascii.Error, ValueError, UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ConfigError('请上传有效的 PNG、JPEG 或 WebP 截图') from exc


class GoalBody(BaseModel):
    goal: str = Field(min_length=1, max_length=2000)


class AgentRunBody(BaseModel):
    goal: str = Field(default='', max_length=2000)
    screenshot: str | None = Field(default=None, max_length=MAX_SCREENSHOT_BASE64)
    package: str = Field(default='', max_length=200)
    game_name: str = Field(default='', max_length=200)
    minutes: float = Field(default=5, ge=.1, le=60)
    max_actions: int = Field(default=40, ge=1, le=200)
    max_model_calls: int = Field(default=40, ge=1, le=250)
    allowed_risks: list[str] = Field(default=['navigation', 'reward', 'alliance_help'], min_length=1, max_length=7)
    plugins: list[str] | None = Field(default=None, max_length=16)
    dry_run: bool = False
    resume: bool = False
    goal_mode: bool = True
    inherit_context: bool = True
    mode: Literal['task', 'explore'] = 'task'


class AgentPluginsBody(BaseModel):
    plugins: list[str] = Field(max_length=16)


class AgentSkillBody(BaseModel):
    skill: str = Field(min_length=1, max_length=64)
    goal: str = Field(min_length=1, max_length=2000)


class AgentMessageBody(BaseModel):
    message: str = Field(default='', max_length=2000)
    screenshot: str | None = Field(default=None, max_length=MAX_SCREENSHOT_BASE64)
    message_id: str | None = Field(default=None, min_length=1, max_length=80, pattern=r'^[a-zA-Z0-9-]+$')


class QuestionAnswerBody(BaseModel):
    answers: dict = Field(default_factory=dict)


class StepResolveBody(BaseModel):
    outcome: str
    reviewer: str = Field(min_length=1, max_length=100)
    reason: str = Field(min_length=1, max_length=2000)


class ModelBody(BaseModel):
    base_url: str = Field(min_length=1, max_length=1000)
    name: str = Field(min_length=1, max_length=200)
    api_key: str = Field(default="", max_length=2000)
    reasoning_effort: ReasoningEffort | None = None


class AgentModelBody(ModelBody):
    context_window: int = Field(default=32768, ge=1024, le=1_000_000)
    detector_model: str = Field(default='', max_length=2000)
    detector_labels: str = Field(default='', max_length=4000)


class RoleModelBody(BaseModel):
    inherit: bool = True
    base_url: str = Field(default='', max_length=1000)
    name: str = Field(default='', max_length=200)
    api_key: str = Field(default='', max_length=2000)
    reasoning_effort: ReasoningEffort | None = None


def build_agent_router(platform) -> APIRouter:
    router = APIRouter()

    @router.get("/api/agent-plugins")
    def agent_plugins():
        return {"plugins": platform.agent_plugins()}

    @router.put("/api/agent-plugins")
    def set_agent_plugins(body: AgentPluginsBody):
        return {"plugins": platform.set_agent_plugins(body.plugins)}

    @router.post("/api/sessions/{key}/agent/identify")
    def agent_identify(key: str, body: GoalBody):
        return platform.identify_agent_game(key, body.goal)

    @router.post("/api/sessions/{key}/agent/start")
    def agent_start(key: str, body: AgentRunBody):
        data = body.model_dump(exclude={'screenshot'})
        if 'mode' not in body.model_fields_set:
            data.pop('mode')  # A legacy resume preserves the saved execution mode.
        screenshot = decode_agent_screenshot(body.screenshot)
        if screenshot is None:
            return platform.start_agent(key, data).public()
        return platform.start_agent(key, data, user_screenshot=screenshot).public()

    @router.post("/api/sessions/{key}/agent/skill")
    def agent_skill(key: str, body: AgentSkillBody):
        return platform.run_agent_skill(key, body.skill, body.goal)

    @router.post("/api/sessions/{key}/agent/messages")
    def agent_message(key: str, body: AgentMessageBody):
        screenshot = decode_agent_screenshot(body.screenshot)
        return platform.queue_agent_message(key, body.message, body.message_id, user_screenshot=screenshot)

    @router.get("/api/sessions/{key}/apps")
    def agent_apps(key: str):
        return platform.agent_apps(key)

    @router.get("/api/agents")
    def agents():
        return {"agents": platform.list_agents(), "model": platform.agent_model_public()}

    @router.get('/api/agents/{aid}/memory-export')
    def agent_memory_export(aid: str):
        with AgentMemory(platform.agent_directory(aid), initialize=False) as memory:
            memory.db.execute('BEGIN')
            return Response(export_memory(memory), media_type='application/json',
                            headers={'Content-Disposition': 'attachment'})

    @router.post('/api/agents/memory-import')
    async def agent_memory_import(request: Request):
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > MAX_MEMORY_BYTES:
                raise ConfigError('游戏记忆包超过 16 MiB')
            data.extend(chunk)
        return await run_in_threadpool(import_memory, platform.agents_directory, data)

    @router.post("/api/agents/{aid}/questions/{step}/answer")
    def answer_question(aid: str, step: int, body: QuestionAnswerBody):
        with AgentMemory(platform.agent_directory(aid), initialize=False) as memory:
            result = memory.answer_question(step, body.answers)
        return {**result, 'agent': aid}

    @router.get("/api/agents/{aid}/conversation")
    def agent_conversation(aid: str, limit: int = 28):
        # Read-only chat polling must not contend for schema writes with the running loop.
        with AgentMemory(platform.agent_directory(aid), initialize=False) as memory:
            return dict(messages=memory.conversation(limit), profile=memory.profile(), stats=memory.stats(),
                        latest_run=memory.latest_run(), latest_device_run=memory.latest_run(device_only=True),
                        resumable_run=memory.resumable_run())

    @router.get('/api/agents/{aid}/user-screenshots/{kind}/{item_id}')
    def user_screenshot(aid: str, kind: Literal['run', 'message'], item_id: str):
        with AgentMemory(platform.agent_directory(aid), initialize=False) as memory:
            png = memory.user_screenshot(kind, item_id)
        if png is None:
            return Response(status_code=404)
        return Response(png, media_type='image/png', headers={'Cross-Origin-Resource-Policy': 'same-origin'})

    @router.get("/api/agents/{aid}/model-outputs/{request_id}")
    def agent_model_output(aid: str, request_id: str):
        with AgentMemory(platform.agent_directory(aid), initialize=False) as memory:
            return memory.model_output(request_id)

    @router.get('/api/agents/{aid}/model-outputs/{request_id}/input')
    def agent_model_input(aid: str, request_id: str):
        with AgentMemory(platform.agent_directory(aid), initialize=False) as memory:
            return memory.model_input(request_id)

    @router.get('/api/agents/{aid}/model-outputs/{request_id}/input/image')
    def agent_model_input_image(aid: str, request_id: str):
        with AgentMemory(platform.agent_directory(aid), initialize=False) as memory:
            return Response(memory.model_input(request_id, image=True), media_type='image/png',
                            headers={'Cross-Origin-Resource-Policy': 'same-origin'})

    @router.get("/api/agents/{aid}")
    def agent_detail(aid: str, status: str = 'approved', query: str = ''):
        with AgentMemory(platform.agent_directory(aid), initialize=False) as memory:
            return dict(profile=memory.profile(), stats=memory.stats(), latest_run=memory.latest_run(),
                        steps=memory.recent(30), candidates=memory.candidates(status),
                        knowledge=memory.retrieve(query) if query else [], unresolved=memory.unresolved(),
                        navigation_memories=memory.navigation_memories(), memory_categories=MEMORY_CATEGORIES,
                        subtasks=memory.subtasks())

    @router.get('/api/agents/{aid}/progress')
    def agent_progress(aid: str):
        with AgentMemory(platform.agent_directory(aid), initialize=False) as memory:
            journal = TaskJournal(memory)
            latest = memory.latest_run(device_only=True)
            return dict(tasks=journal.tasks(), report=journal.report(latest['id']) if latest else None,
                        scripts=[s for s in journal.scripts() if s['enabled']], interval_seconds=300,
                        stats={**memory.stats(), 'navigation': memory.navigation_count()})

    @router.delete('/api/agents/{aid}/scripts/{script_id}')
    def delete_agent_script(aid: str, script_id: str):
        with AgentMemory(platform.agent_directory(aid)) as memory:
            TaskJournal(memory).delete_script(script_id)
        return {'status': 'deleted'}

    @router.delete("/api/agents/{aid}/conversation")
    def clear_agent_conversation(aid: str):
        return platform.clear_agent_history(aid)

    @router.delete("/api/agents/{aid}/knowledge/{cid}")
    def delete_knowledge(aid: str, cid: str):
        with AgentMemory(platform.agent_directory(aid)) as memory:
            memory.delete_knowledge(cid)
        return {"status": "deleted"}

    @router.delete("/api/agents/{aid}/navigation/{record_id}")
    def delete_navigation(aid: str, record_id: int):
        with AgentMemory(platform.agent_directory(aid)) as memory:
            memory.delete_navigation(record_id)
        return {"status": "deleted"}

    @router.post("/api/agents/{aid}/steps/{step}/resolve")
    def step_resolve(aid: str, step: int, body: StepResolveBody):
        with AgentMemory(platform.agent_directory(aid)) as memory:
            memory.resolve_step(step, body.outcome, body.reviewer, body.reason)
        return {"status": "resolved"}

    @router.get("/api/agents/{aid}/region-previews/{frame_id}.jpg")
    def agent_region_preview(aid: str, frame_id: str):
        if not re.fullmatch(r'[a-f0-9]{32}', frame_id):
            return JSONResponse({"error": "无效的预览 ID"}, status_code=404)
        path = platform.agent_directory(aid) / 'region-previews' / (frame_id + '.jpg')
        try:
            content = path.read_bytes()
        except FileNotFoundError:
            return JSONResponse({"error": "预览已更新"}, status_code=404)
        return Response(content, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @router.get("/api/agents/{aid}/evidence/{step}/{kind}")
    def agent_evidence(aid: str, step: int, kind: str):
        with AgentMemory(platform.agent_directory(aid), initialize=False) as memory:
            path = memory.evidence(step, kind)
        return FileResponse(path, media_type='image/jpeg')

    @router.put("/api/model")
    def model(body: ModelBody):
        platform.set_model(body.base_url, body.name, body.api_key, reasoning_effort=body.reasoning_effort)
        return platform.model_public()

    @router.put("/api/agent-model")
    def set_agent_model(body: AgentModelBody):
        platform.set_agent_model(body.base_url, body.name, body.api_key,
                                 body.context_window, body.detector_model, body.detector_labels,
                                 reasoning_effort=body.reasoning_effort)
        return platform.agent_model_public()

    @router.put('/api/agent-model/{role}')
    def set_role_model(role: str, body: RoleModelBody):
        platform.set_agent_role_model(role, **body.model_dump())
        return platform.agent_model_public()

    return router

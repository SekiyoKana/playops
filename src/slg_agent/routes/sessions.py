"""Session lifecycle, deterministic task runner, streaming, input, and APK routes."""
from __future__ import annotations

import asyncio
import io
import json
import secrets
import tempfile
import time
import zipfile
from pathlib import Path
from urllib.parse import unquote, urlparse

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from PIL import Image
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from ..errors import AgentError, ConfigError, TaskError
from ..package_bundle import BUNDLE_SUFFIXES
from ..platform import StoreContext


class ConnectBody(BaseModel):
    serial: str = Field(min_length=1, max_length=200)
    adapter_id: str = Field(min_length=1, max_length=100)
    account: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=100)


class SimulatorPowerBody(BaseModel):
    action: str


class SimulatorInputBody(BaseModel):
    action: str
    x: int = Field(ge=0)
    y: int = Field(ge=0)
    x2: int | None = Field(default=None, ge=0)
    y2: int | None = Field(default=None, ge=0)
    duration_ms: int = Field(default=450, ge=100, le=5000, strict=True)
    acceleration: float = Field(default=0, ge=-1, le=1, allow_inf_nan=False, strict=True)


class SimulatorActionBody(BaseModel):
    action: str
    path: str | None = Field(default=None, max_length=4096)


class SessionAdapterBody(BaseModel):
    adapter_id: str = Field(min_length=1, max_length=100)


class RunBody(BaseModel):
    tasks: list[str] = Field(min_length=1, max_length=100)
    scheduled: bool = False


class RecoveryBody(BaseModel):
    task: str = Field(min_length=1, max_length=100)
    window: str = Field(min_length=1, max_length=100)
    outcome: str = "retry"
    note: str = Field(default="", max_length=2000)


def build_session_router(platform, allowed_hosts: set[str], token: str) -> APIRouter:
    router = APIRouter()

    @router.post("/api/sessions", status_code=201)
    def connect(body: ConnectBody):
        return platform.add_session(body.serial, body.adapter_id, body.account, body.name).public()

    @router.get("/api/sessions/{key}")
    def detail(key: str):
        return platform.detail(key)

    @router.delete("/api/sessions/{key}")
    def remove_session(key: str):
        return platform.remove_session(key)

    @router.post("/api/sessions/{key}/client")
    def install_client(key: str):
        return platform.install_client(key)

    @router.post('/api/sessions/{key}/power')
    def simulator_power(key: str, body: SimulatorPowerBody):
        return platform.simulator_power(key, body.action)

    @router.post("/api/sessions/{key}/input")
    def simulator_input(key: str, body: SimulatorInputBody):
        return platform.input_simulator(key, body.action, body.x, body.y, body.x2, body.y2,
                                        body.duration_ms, body.acceleration)

    @router.post("/api/sessions/{key}/simulator-action")
    def simulator_action(key: str, body: SimulatorActionBody):
        return platform.simulator_action(key, body.action, body.path)

    @router.post("/api/sessions/{key}/apk")
    async def upload_apk(key: str, request: Request):
        session = platform.session(key, start_frames=False)
        if session.config.get("mode") not in {"adb", "android-emulator"}:
            raise ConfigError("请选择 Android 模拟器或 ADB 设备后安装 APK")
        if session.running or session.planning or session.installing:
            raise TaskError("请先停止任务或等待规划、安装结束")
        filename = unquote(request.headers.get("X-Filename", ""))
        suffix = Path(filename).suffix.lower()
        bundle = suffix in BUNDLE_SUFFIXES
        if suffix != ".apk" and not bundle:
            raise ConfigError("只支持上传 .apk、.xapk、.apks 或 .apkm 文件")
        limit = 4 * 1024**3 if bundle else 2 * 1024**3
        label = "XAPK 压缩包" if bundle else "APK 文件"
        too_large = f"{label}不能超过 {limit // 1024**3} GiB"
        try:
            length = int(request.headers.get("Content-Length", "0"))
        except ValueError:
            raise ConfigError("无效的上传大小")
        if length > limit:
            return JSONResponse({"error": too_large}, status_code=413)
        with tempfile.TemporaryDirectory(prefix="playops-apk-") as folder:
            target = Path(folder) / ("bundle" + suffix)
            size = 0
            with target.open("wb") as out:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > limit:
                        return JSONResponse({"error": too_large}, status_code=413)
                    out.write(chunk)
            try:
                with zipfile.ZipFile(target) as archive:
                    names = archive.namelist()
                    if bundle:
                        if not any(name.lower().endswith(".apk") for name in names):
                            raise ValueError()
                    elif "AndroidManifest.xml" not in names:
                        raise ValueError()
            except (zipfile.BadZipFile, ValueError):
                raise ConfigError("上传的压缩包里没有找到 APK 文件" if bundle else "上传文件缺少有效的 APK 结构")
            installer = platform.install_bundle if bundle else platform.install_apk
            return await run_in_threadpool(installer, key, target)

    @router.post("/api/sessions/{key}/run")
    def run(key: str, body: RunBody):
        session = platform.session(key)
        with session.lock:
            if session.planning:
                raise TaskError("任务规划正在进行")
            session.start(body.tasks, body.scheduled)
        return session.public()

    @router.post("/api/sessions/{key}/stop")
    def stop(key: str):
        session = platform.session(key)
        session.request_stop()
        return {"status": "stopping" if session.running else "idle"}

    @router.put("/api/sessions/{key}/adapter")
    def session_adapter(key: str, body: SessionAdapterBody):
        return platform.set_session_adapter(key, body.adapter_id).public()

    @router.post("/api/sessions/{key}/recover")
    def recover(key: str, body: RecoveryBody):
        session = platform.session(key)
        with session.lock:
            if session.running:
                raise TaskError("请先停止当前任务")
            if body.task not in {t.id for t in session.adapter.tasks}:
                raise ConfigError("任务不存在")
            run_key = (session.config["account"], session.adapter.id, body.task, body.window)
            with StoreContext(platform.db_path) as store:
                if body.outcome == "retry":
                    store.retry_attention(run_key)
                else:
                    store.resolve(run_key, body.outcome, body.note)
        return {"status": "resolved"}

    @router.post("/api/demo/reset")
    def reset():
        platform.reset_demo()
        return {"status": "reset"}

    @router.get("/api/sessions/{key}/frame.jpg")
    def frame(key: str):
        session = platform.session(key)
        session.require_power()
        if session.video and session.video.active():
            captured = session.device.screenshot()
            with Image.open(io.BytesIO(captured.png)) as image:
                image.thumbnail((1600, 1600))
                out = io.BytesIO()
                image.convert("RGB").save(out, "JPEG", quality=85)
            return Response(out.getvalue(), media_type="image/jpeg")
        _, jpeg = session.frames.snapshot()
        if not jpeg:
            return JSONResponse({"error": session.frames.stats()["error"] or "正在建立画面连接"}, status_code=503)
        return Response(jpeg, media_type="image/jpeg")

    @router.websocket("/api/sessions/{key}/video")
    async def live_video(socket: WebSocket, key: str):
        origin = urlparse(socket.headers.get("origin", ""))
        if (socket.url.hostname not in allowed_hosts
                or origin.netloc != socket.headers.get("host")
                or not secrets.compare_digest(socket.query_params.get("token", ""), token)):
            await socket.close(code=1008)
            return
        try:
            session = platform.session(key, start_frames=False)
            if session.video is None or session.power_state in {'off', 'starting', 'stopping'}:
                await socket.close(code=1003)
                return
        except AgentError:
            await socket.close(code=1008)
            return
        await socket.accept()
        hub = session.video
        hub.subscribe()
        try:
            after = None
            metadata = False
            heartbeat = time.monotonic()
            while True:
                if hub.stop.is_set() or session.power_state in {'off', 'starting', 'stopping'} or key not in platform.sessions:
                    break
                info = hub.info()
                if info["error"]:
                    await socket.send_json({"type": "error", "message": info["error"]})
                    break
                if info["width"] and not metadata:
                    await socket.send_json({"type": "metadata", **info})
                    metadata = True
                after, packets, reset_flag = hub.batch(after)
                if reset_flag:
                    await socket.send_json({"type": "reset"})
                for packet in packets:
                    await asyncio.wait_for(socket.send_bytes(packet), timeout=3)
                if time.monotonic() - heartbeat > 2:
                    await socket.send_json({"type": "stats", **info})
                    heartbeat = time.monotonic()
                await asyncio.sleep(.01 if packets else .03)
        except (WebSocketDisconnect, OSError, RuntimeError, asyncio.TimeoutError):
            pass
        finally:
            hub.unsubscribe()
            try:
                await socket.close()
            except RuntimeError:
                pass

    @router.get("/api/sessions/{key}/stream")
    async def stream(key: str, request: Request):
        session = platform.session(key)
        if session.power_state in {'off', 'starting', 'stopping'}:
            return JSONResponse({'error': '模拟器已关机，请先开机'}, status_code=409)

        async def frames():
            last = -1
            while not await request.is_disconnected():
                if session.power_state in {'off', 'starting', 'stopping'} or key not in platform.sessions:
                    break
                session.frames.touch()
                sequence, jpeg = session.frames.snapshot()
                if jpeg and sequence != last:
                    yield b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + str(len(jpeg)).encode() + b"\r\n\r\n" + jpeg + b"\r\n"
                    last = sequence
                await asyncio.sleep(.1)

        return StreamingResponse(frames(), media_type="multipart/x-mixed-replace; boundary=frame",
                                 headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store"})

    @router.get("/api/evidence/{event_id}")
    def evidence(event_id: int):
        with StoreContext(platform.db_path) as store:
            row = store.db.execute("SELECT detail FROM events WHERE id=?", (event_id,)).fetchone()
        if not row:
            return JSONResponse({"error": "记录不存在"}, status_code=404)
        path = Path(json.loads(row["detail"]).get("screenshot", "")).resolve()
        if not path.is_relative_to(platform.runtime / "screenshots") or not path.is_file():
            return JSONResponse({"error": "该记录没有截图"}, status_code=404)
        return FileResponse(path)

    return router

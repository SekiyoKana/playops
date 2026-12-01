"""Device discovery, ADB runtime, wireless, simulator, plugin, and LAN link routes."""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field, SecretStr
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser

from ..android_plugin import MAX_EMULATOR_BYTES, MAX_IMAGE_BYTES
from ..errors import AgentError, ConfigError, TaskError


class AndroidArchiveParser(MultiPartParser):
    def on_part_data(self, data, start, end):
        # Bound non-file fields on all supported Starlette versions.
        if self._current_part.file is None and len(self._current_part.data) + end - start > 1024:
            raise MultiPartException('表单字段不能超过 1 KiB')
        super().on_part_data(data, start, end)


class AndroidPluginInstallBody(BaseModel):
    accepted: bool = False
    license_digest: str = Field(min_length=1, max_length=128)


class DetectorInstallBody(BaseModel):
    accepted: bool = Field(default=False, strict=True)


class SimulatorBody(BaseModel):
    platform: str
    identifier: str = Field(min_length=1, max_length=200)
    adapter_id: str
    account: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=100)
    read_only: bool = False


class BuiltinSimulatorBody(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    account: str = Field(min_length=1, max_length=128)
    adapter_id: str = 'android_manual'


class LanSessionBody(BaseModel):
    device_id: str = Field(min_length=6, max_length=64)
    adapter_id: str = Field(min_length=1, max_length=100)
    account: str = Field(min_length=1, max_length=128)
    name: str = Field(min_length=1, max_length=100)


class ClientUpdateBody(BaseModel):
    method: str = Field(default='wifi', pattern='^(wifi|adb)$')
    serial: str = Field(default='', max_length=200)


class ClientInstallBody(BaseModel):
    serial: str = Field(min_length=1, max_length=200)


class WirelessBody(BaseModel):
    address: str = Field(min_length=3, max_length=150)


class PairBody(WirelessBody):
    # SecretStr keeps accidental repr/logging from exposing the short-lived code.
    code: SecretStr


class TCPIPBody(BaseModel):
    serial: str = Field(min_length=1, max_length=150)
    port: int = Field(default=5555, ge=1024, le=65535, strict=True)


def build_device_router(platform) -> APIRouter:
    router = APIRouter()

    @router.get("/api/adb-runtime")
    def adb_runtime():
        return platform.adb_runtime.status()

    @router.post("/api/adb-runtime/prepare")
    def prepare_adb():
        if any(s.running for s in platform.sessions.values()):
            raise TaskError("请先停止正在执行的任务，再检查内置组件")
        platform.adb_runtime.start(force=True)
        return platform.adb_runtime.status()

    @router.get("/api/devices")
    def devices():
        return platform.devices()

    @router.get("/api/plugins/android")
    def android_plugin_status():
        return platform.android_plugin.status()

    @router.get("/api/plugins/android/catalog")
    def android_plugin_catalog():
        try:
            return platform.android_plugin.catalog()
        except AgentError:
            raise
        except Exception as exc:
            raise ConfigError(f"无法读取 Google 官方组件清单：{exc}") from exc

    @router.post("/api/plugins/android/install")
    def android_plugin_install(body: AndroidPluginInstallBody):
        return platform.android_plugin.start(body.accepted, body.license_digest)

    @router.post("/api/plugins/android/import")
    async def android_plugin_import(request: Request):
        limit = MAX_EMULATOR_BYTES + MAX_IMAGE_BYTES + 64 * 1024
        try:
            length = int(request.headers.get('content-length', '0'))
        except ValueError:
            raise ConfigError('无效的上传大小')
        if length < 0:
            raise ConfigError('无效的上传大小')
        if length > limit:
            return JSONResponse({'error': '模拟器组件限 2 GiB，系统镜像限 4 GiB'}, status_code=413)
        if request.headers.get('content-type', '').split(';', 1)[0].strip().lower() != 'multipart/form-data':
            raise ConfigError('请上传模拟器组件和系统镜像 ZIP 文件')

        async def bounded_stream():
            received = 0
            async for chunk in request.stream():
                received += len(chunk)
                if received > limit:
                    # MultiPartParser closes partial upload files on this exception.
                    raise MultiPartException('上传总大小超出限制')
                yield chunk

        try:
            form = await AndroidArchiveParser(request.headers, bounded_stream(), max_files=2,
                                              max_fields=1).parse()
        except (MultiPartException, ValueError) as exc:
            raise ConfigError(f'离线安装包上传失败：{exc}') from exc
        try:
            if len(form.multi_items()) != 3 or set(form) != {'emulator', 'image', 'accepted'}:
                raise ConfigError('请同时上传模拟器组件、系统镜像并确认许可条款')
            for key, maximum in (('emulator', MAX_EMULATOR_BYTES), ('image', MAX_IMAGE_BYTES)):
                upload = form[key]
                if not isinstance(upload, UploadFile) or not (upload.filename or '').lower().endswith('.zip'):
                    raise ConfigError('模拟器组件和系统镜像均须为 ZIP 文件')
                if not upload.size or upload.size > maximum:
                    return JSONResponse({'error': '模拟器组件限 2 GiB，系统镜像限 4 GiB，文件不能为空'}, status_code=413)
            return await run_in_threadpool(platform.android_plugin.import_archives,
                                           form['emulator'].file, form['image'].file, form['accepted'] == 'true')
        finally:
            await form.close()

    @router.get("/api/simulators")
    def simulators():
        return platform.simulators()

    @router.get("/api/simulators/{platform_name}/devices")
    def simulator_devices(platform_name: str):
        data = platform.simulators()
        if platform_name == "android":
            return data["android"]
        if platform_name == "ios":
            return data["ios"]
        raise ConfigError("不支持的模拟器平台")

    @router.post("/api/simulators", status_code=201)
    def add_simulator(body: SimulatorBody):
        return platform.add_simulator(body.platform, body.identifier, body.adapter_id, body.account, body.name, body.read_only).public()

    @router.delete("/api/simulators/{key}")
    def remove_simulator(key: str):
        return platform.remove_simulator(key)

    @router.get('/api/plugins/android/instances')
    def builtin_simulators():
        return {'instances': platform.builtin_simulators()}

    @router.post('/api/plugins/android/instances', status_code=201)
    def create_builtin_simulator(body: BuiltinSimulatorBody):
        return platform.create_builtin_simulator(body.name, body.account, body.adapter_id).public()

    @router.post("/api/wireless/pair")
    def wireless_pair(body: PairBody):
        return platform.wireless.pair(body.address, body.code.get_secret_value())

    @router.post("/api/wireless/connect")
    def wireless_connect(body: WirelessBody):
        return platform.wireless.connect(body.address)

    @router.post("/api/wireless/disconnect")
    def wireless_disconnect(body: WirelessBody):
        return platform.disconnect_wireless(body.address)

    @router.post("/api/wireless/tcpip")
    def wireless_tcpip(body: TCPIPBody):
        return platform.enable_wireless_tcpip(body.serial, body.port)

    @router.get("/api/plugins/detector")
    def detector_plugin():
        return platform.detector_status()

    @router.post("/api/plugins/detector/install", status_code=202)
    def detector_install(body: DetectorInstallBody):
        return platform.install_detector(body.accepted)

    @router.get("/api/device-link")
    def device_link():
        return platform.device_link_snapshot()

    @router.post("/api/device-link/pairing")
    def device_link_pairing():
        return platform.device_link_pairing()

    @router.post("/api/device-link/sessions", status_code=201)
    def device_link_session(body: LanSessionBody):
        return platform.add_lan_session(body.device_id, body.adapter_id, body.account, body.name).public()

    @router.delete("/api/device-link/{device_id}")
    def device_link_remove(device_id: str):
        platform.device_link_remove(device_id)
        return {"removed": device_id, "devices": platform.device_link_snapshot()["devices"]}

    @router.post("/api/device-link/{device_id}/update")
    def device_link_update(device_id: str, body: ClientUpdateBody):
        if body.method == 'adb':
            return platform.install_client_serial(body.serial)
        return platform.update_lan_client(device_id)

    @router.post("/api/client/install")
    def client_install(body: ClientInstallBody):
        return platform.install_client_serial(body.serial)

    @router.get("/api/client.apk")
    def client_apk():
        apk = platform.client_apk()
        if apk is None:
            return JSONResponse({"error": "找不到 PLAYOPS Link APK"}, status_code=404)
        return FileResponse(apk, media_type="application/vnd.android.package-archive",
                            filename="playops-link.apk")

    return router

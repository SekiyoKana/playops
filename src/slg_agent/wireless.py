"""ADB wireless pairing and transport management using the bundled executable."""
from __future__ import annotations

import ipaddress
import re
import subprocess
import threading

from .adb_runtime import process_options
from .errors import ConfigError, DeviceError


def endpoint(address: str) -> str:
    """IP literals only; IPv6 requires brackets and optionally an interface scope."""
    address = address.strip()
    if address.startswith("["):
        match = re.fullmatch(r"\[([^\]]+)\]:(\d{1,5})", address)
    else:
        match = re.fullmatch(r"([^:\s]+):(\d{1,5})", address)
    if not match:
        raise ConfigError("请输入设备 IP:端口，例如 192.168.1.20:37123；IPv6 使用 [地址]:端口")
    host, port = match.groups()
    if not 1 <= int(port) <= 65535:
        raise ConfigError("端口必须在 1 到 65535 之间")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError as e:
        raise ConfigError("请输入数字 IP 地址，不支持域名或命令参数") from e
    if ip.is_unspecified or ip.is_multicast:
        raise ConfigError("请填写设备的单播 IP 地址")
    if "%" in host:
        scope = host.split("%", 1)[1]
        if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,40}", scope):
            raise ConfigError("IPv6 网络接口标识无效")
    normalized = str(ip)
    return f"[{normalized}]:{int(port)}" if ip.version == 6 else f"{normalized}:{int(port)}"


class WirelessADB:
    def __init__(self, runtime):
        self.runtime = runtime
        self.lock = threading.Lock()

    def _run(self, args, *, stdin=None, timeout=20):
        try:
            return subprocess.run([self.runtime.ensure(), *args], input=stdin, capture_output=True,
                                  timeout=timeout, **process_options())
        except subprocess.TimeoutExpired as e:
            raise DeviceError("无线 ADB 请求超时，请确认手机页面仍打开、IP 与端口正确且网络互通") from e
        except OSError as e:
            # Never return raw command lines: pair codes travel through stdin only.
            raise DeviceError("无线 ADB 请求未能执行，请重新检查内置组件") from e

    def pair(self, address: str, code: str) -> dict:
        address = endpoint(address)
        if not re.fullmatch(r"[0-9]{6}", code):
            raise ConfigError("配对码必须为手机当前显示的 6 位数字")
        with self.lock:
            result = self._run(["pair", address], stdin=(code + "\n").encode(), timeout=30)
        output = (result.stdout + result.stderr).decode(errors="replace")
        if result.returncode or "successfully paired" not in output.lower():
            raise DeviceError("配对未成功。请打开手机“使用配对码配对设备”页面，核对配对地址、6 位码及网络连接后重试")
        # Do not persist or return the code, peer GUID, or raw process output.
        return {"status": "paired", "address": address,
                "message": "配对成功。请返回手机无线调试主页面，填写该页面的连接地址继续连接。"}

    def connect(self, address: str) -> dict:
        address = endpoint(address)
        with self.lock:
            result = self._run(["connect", address])
            if result.returncode:
                raise DeviceError("无线连接失败，请检查连接地址、配对状态和局域网设置")
            # adb connect may return exit code 0 even when the connection failed.
            state = self._run(["-s", address, "get-state"], timeout=10)
            if state.returncode or state.stdout.decode(errors="replace").strip() != "device":
                raise DeviceError("设备尚未就绪。请使用无线调试主页面的连接端口；首次连接请先配对，并确认网络互通")
        return {"status": "connected", "serial": address,
                "message": "无线设备已连接。可选择游戏适配器，将设备添加到工作台。"}

    def disconnect(self, address: str) -> dict:
        address = endpoint(address)
        with self.lock:
            result = self._run(["disconnect", address], timeout=10)
            output = (result.stdout + result.stderr).decode(errors="replace").lower()
            if result.returncode or not any(x in output for x in ["disconnected", "no such device", "not connected"]):
                raise DeviceError("断开请求未确认，请重新扫描设备状态")
        return {"status": "disconnected", "serial": address,
                "message": "已断开该地址的无线连接，配对授权及工作台执行记录保留。"}

    def enable_tcpip(self, serial: str, port: int = 5555) -> dict:
        if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,150}", serial) or serial.startswith("-"):
            raise ConfigError("请选择已授权的 USB 设备序列号")
        if type(port) is not int or not 1024 <= port <= 65535:
            raise ConfigError("TCP/IP 端口必须在 1024 到 65535 之间")
        with self.lock:
            listing = self._run(["devices", "-l"])
            # A USB transport must be present; don't reconfigure network sessions.
            usb = any(len(parts := line.split()) >= 3 and parts[0] == serial and parts[1] == "device" and
                      any(p.startswith("usb:") for p in parts[2:])
                      for line in listing.stdout.decode(errors="replace").splitlines())
            if listing.returncode or not usb:
                raise DeviceError("未找到已授权的 USB 设备，请连接 USB 并在手机允许调试后重试")
            result = self._run(["-s", serial, "tcpip", str(port)], timeout=15)
            output = (result.stdout + result.stderr).decode(errors="replace").lower()
            if result.returncode or f"restarting in tcp mode port: {port}" not in output:
                raise DeviceError("设备未确认启用 ADB TCP/IP，请检查设备是否支持此功能")
        return {"status": "tcpip_enabled", "port": port,
                "message": f"已通过 USB 启用 TCP/IP。请查看手机 Wi-Fi IP，在上方连接地址填写 IP:{port}。"}

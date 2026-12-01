"""Offline, integrity-checked Android Platform-Tools runtime, shipped with PlayOps."""
from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import stat
import subprocess
import tempfile
import threading
import uuid
import zipfile
from pathlib import Path, PurePosixPath

from filelock import FileLock, Timeout

from .errors import DeviceError


def host_platform(system: str | None = None, machine: str | None = None) -> tuple[str, str]:
    system = system or platform.system()
    machine = (machine or platform.machine()).lower()
    if system == "Darwin" and machine in {"arm64", "aarch64", "x86_64", "amd64"}:
        return "darwin", machine
    if system == "Windows" and machine in {"amd64", "x86_64"}:
        return "windows", machine
    if system == "Linux" and machine in {"amd64", "x86_64"}:
        return "linux", machine
    raise DeviceError(f"内置 ADB 暂不支持 {system} / {machine}；支持 macOS Intel/Apple Silicon、Windows x64、Linux x64")


def cache_directory() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    elif platform.system() == "Darwin":
        base = Path.home() / "Library" / "Caches"
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    return base / "PlayOps" / "adb"


def process_options() -> dict:
    """Avoid a separate console window for every ADB invocation on Windows."""
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}


def digest_file(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


class ADBRuntime:
    def __init__(self, directory: Path | None = None, bundle: Path | None = None):
        self.directory = directory or cache_directory()
        self.bundle = bundle or Path(__file__).parent / "vendor" / "adb"
        self.lock = threading.RLock()
        self.prepare_lock = threading.Lock()
        self.thread = None
        self.error = None
        self.state = "pending"
        self.path: str | None = None
        self.version = None
        self.host = None
        self.arch = None
        self.version_output = None

    def status(self) -> dict:
        with self.lock:
            return {"status": self.state, "source": "bundled", "version": self.version,
                    "host": self.host, "architecture": self.arch, "path": self.path,
                    "error": self.error, "version_output": self.version_output,
                    "offline": True}

    def start(self, force=False):
        with self.lock:
            if self.state == "preparing" or self.state == "ready" and not force:
                return
            self.state, self.error = "preparing", None
            self.thread = threading.Thread(target=self._prepare_background, daemon=True, name="adb-runtime")
            self.thread.start()

    def _prepare_background(self):
        try:
            self.ensure()
        except DeviceError:
            pass  # Failure details are exposed through status() and the UI retry button.

    def ensure(self) -> str:
        with self.prepare_lock:
            if self.path and self.state == "ready" and Path(self.path).is_file():
                return self.path
            self.state, self.error = "preparing", None
            try:
                host, arch = host_platform()
                self.host, self.arch = host, arch
                manifest = json.loads((self.bundle / "manifest.json").read_text())
                self.version = manifest["version"]
                package = manifest["hosts"][host]
                archive = self.bundle / package["archive"]
                self.directory.mkdir(parents=True, exist_ok=True)
                target = self.directory / f"{self.version}-{host}"
                with FileLock(str(self.directory / f"{self.version}-{host}.lock"), timeout=60):
                    candidates = sorted(self.directory.glob(f"{self.version}-{host}-repair-*"), key=lambda p: p.stat().st_mtime, reverse=True)
                    valid = next((p for p in [target, *candidates] if self._valid(p, package)), None)
                    if valid:
                        target = valid
                    else:
                        if not archive.is_file() or archive.stat().st_size != package["size"] or digest_file(archive) != package["sha256"]:
                            raise DeviceError("内置 ADB 压缩包缺失或校验失败，请恢复完整的 PlayOps 安装文件")
                        # Windows may keep a previous adb.exe/DLL mapped in its server.
                        # Repair into a new immutable directory without killing that server.
                        if target.exists() or target.is_symlink():
                            target = self.directory / f"{self.version}-{host}-repair-{uuid.uuid4().hex[:12]}"
                        self._extract(archive, target, package)
                    executable = target / package["executable"]
                    p = subprocess.run([str(executable), "version"], capture_output=True, timeout=15, **process_options())
                    output = p.stdout.decode(errors="replace").strip()
                    if p.returncode or "Android Debug Bridge version" not in output or self.version not in output:
                        raise DeviceError("内置 ADB 无法运行；请检查系统执行权限和运行库，详细原因见系统运行环境")
                self.path, self.version_output, self.state = str(executable.resolve()), output, "ready"
                return self.path
            except (DeviceError, OSError, ValueError, KeyError, zipfile.BadZipFile, Timeout, subprocess.TimeoutExpired) as e:
                self.error = str(e) if isinstance(e, DeviceError) else f"内置 ADB 初始化失败：{e}"
                self.state = "error"
                raise DeviceError(self.error) from e

    @staticmethod
    def _valid(target: Path, package: dict) -> bool:
        if not target.is_dir() or target.is_symlink():
            return False
        for name, info in package["files"].items():
            path = target / name
            parts = PurePosixPath(name).parts
            if any(target.joinpath(*parts[:i]).is_symlink() for i in range(1, len(parts) + 1)):
                return False
            if not path.is_file() or path.stat().st_size != info["size"] or digest_file(path) != info["sha256"]:
                return False
        executable = target / package["executable"]
        return os.name == "nt" or os.access(executable, os.X_OK)

    def _extract(self, archive: Path, target: Path, package: dict):
        # Staging and same-filesystem rename prevent partially extracted runtimes from being used.
        with tempfile.TemporaryDirectory(prefix=".adb-stage-", dir=self.directory) as temp:
            stage = Path(temp) / "runtime"
            stage.mkdir()
            with zipfile.ZipFile(archive) as z:
                for entry in z.infolist():
                    name = PurePosixPath(entry.filename)
                    if name.is_absolute() or ".." in name.parts or "\\" in entry.filename or not name.parts or name.parts[0] != "platform-tools":
                        raise DeviceError("内置 ADB 压缩包包含无效路径")
                    if stat.S_ISLNK(entry.external_attr >> 16):
                        raise DeviceError("内置 ADB 压缩包包含符号链接")
                    if entry.is_dir():
                        continue
                    expected = package["files"].get(entry.filename)
                    if not expected or entry.file_size != expected["size"] or entry.file_size > 100 * 1024 * 1024:
                        raise DeviceError("内置 ADB 文件清单不匹配")
                    destination = stage / entry.filename
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    with z.open(entry) as source, destination.open("wb") as out:
                        shutil.copyfileobj(source, out)
                    if digest_file(destination) != expected["sha256"]:
                        raise DeviceError("内置 ADB 文件完整性校验失败")
                    if os.name != "nt":
                        destination.chmod(0o755 if expected["mode"] & 0o111 or entry.filename == package["executable"] else 0o644)
            if not self._valid(stage, package):
                raise DeviceError("内置 ADB 解压验证失败")
            if target.is_symlink():
                target.unlink()
            elif target.exists():
                shutil.rmtree(target)
            stage.replace(target)


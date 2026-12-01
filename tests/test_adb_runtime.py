import hashlib
import json
import os
import struct
import tempfile
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from slg_agent.adb_runtime import ADBRuntime, digest_file, host_platform
from slg_agent.errors import DeviceError


class ADBRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.bundle = self.root / "bundle"
        self.bundle.mkdir()
        self.cache = self.root / "cache"
        self.package = self.make_bundle()
        self.runtime = ADBRuntime(self.cache, self.bundle)

    def tearDown(self):
        self.temp.cleanup()

    def make_bundle(self, unsafe=None):
        archive = self.bundle / "test.zip"
        content = {"platform-tools/adb": b"test-adb", "platform-tools/lib64/libc++.so": b"test-lib", "platform-tools/NOTICE.txt": b"license"}
        if unsafe:
            content[unsafe] = b"escape"
        with zipfile.ZipFile(archive, "w") as z:
            for name, data in content.items():
                i = zipfile.ZipInfo(name)
                i.external_attr = 0o100755 << 16
                z.writestr(i, data)
        package = {"archive": archive.name, "size": archive.stat().st_size, "sha256": digest_file(archive),
                   "executable": "platform-tools/adb", "files": {n: {"sha256": hashlib.sha256(d).hexdigest(), "size": len(d), "mode": 0o755} for n, d in content.items()}}
        (self.bundle / "manifest.json").write_text(json.dumps({"version": "37.0.1", "hosts": {"linux": package}}))
        return package

    def mocked_run(self):
        return patch("slg_agent.adb_runtime.subprocess.run", return_value=SimpleNamespace(returncode=0, stdout=b"Android Debug Bridge version 1.0.41\nVersion 37.0.1-test"))

    def test_os_and_architecture_mapping(self):
        for system, machine, expected in [("Darwin", "arm64", "darwin"), ("Darwin", "x86_64", "darwin"),
                                           ("Windows", "AMD64", "windows"), ("Linux", "x86_64", "linux")]:
            self.assertEqual(host_platform(system, machine)[0], expected)
        for system, machine in [("Linux", "aarch64"), ("Windows", "ARM64"), ("FreeBSD", "amd64")]:
            with self.assertRaises(DeviceError):
                host_platform(system, machine)

    def test_offline_install_and_cached_reuse(self):
        with patch("slg_agent.adb_runtime.host_platform", return_value=("linux", "x86_64")), self.mocked_run() as run, patch("urllib.request.urlopen", side_effect=AssertionError("Runtime must not use network")):
            path = Path(self.runtime.ensure())
            self.assertTrue(path.exists())
            self.assertEqual(path.read_bytes(), b"test-adb")
            self.assertTrue(os.access(path, os.X_OK))
            self.assertEqual(self.runtime.ensure(), str(path))
            self.assertEqual(run.call_count, 1)
            # A new process/manager rechecks every file but reuses extracted content.
            again = ADBRuntime(self.cache, self.bundle)
            self.assertEqual(again.ensure(), str(path))
            self.assertEqual(again.status()["status"], "ready")

    def test_corrupt_archive_never_executes(self):
        (self.bundle / "test.zip").write_bytes(b"corrupt")
        with patch("slg_agent.adb_runtime.host_platform", return_value=("linux", "x86_64")), self.mocked_run() as run:
            with self.assertRaisesRegex(DeviceError, "校验失败"):
                self.runtime.ensure()
            run.assert_not_called()
            self.assertEqual(self.runtime.status()["status"], "error")

    def test_corrupt_cached_library_is_restored(self):
        with patch("slg_agent.adb_runtime.host_platform", return_value=("linux", "x86_64")), self.mocked_run():
            path = Path(self.runtime.ensure())
            library = path.parent / "lib64/libc++.so"
            library.write_bytes(b"modified")
            repaired = Path(ADBRuntime(self.cache, self.bundle).ensure())
            self.assertEqual((repaired.parent / "lib64/libc++.so").read_bytes(), b"test-lib")
            self.assertNotEqual(path, repaired)
            self.assertEqual(ADBRuntime(self.cache, self.bundle).ensure(), str(repaired))

    def test_force_recheck_repairs_same_manager_cache(self):
        with patch("slg_agent.adb_runtime.host_platform", return_value=("linux", "x86_64")), self.mocked_run():
            path = Path(self.runtime.ensure())
            path.write_bytes(b"corrupted")
            self.runtime.start(force=True)
            self.runtime.thread.join(timeout=5)
            self.assertEqual(self.runtime.status()["status"], "ready")
            self.assertEqual(Path(self.runtime.path).read_bytes(), b"test-adb")

    def test_symlink_in_cached_directory_is_replaced_without_modifying_destination(self):
        if os.name == "nt":
            self.skipTest("Windows symlink creation requires extra privileges")
        with patch("slg_agent.adb_runtime.host_platform", return_value=("linux", "x86_64")), self.mocked_run():
            path = Path(self.runtime.ensure())
            library = path.parent / "lib64/libc++.so"
            outside = self.root / "outside"
            outside.write_bytes(b"untouched")
            library.unlink()
            library.symlink_to(outside)
            repaired = Path(ADBRuntime(self.cache, self.bundle).ensure())
            self.assertEqual(outside.read_bytes(), b"untouched")
            self.assertFalse((repaired.parent / "lib64/libc++.so").is_symlink())

    def test_zip_path_traversal_is_rejected(self):
        self.make_bundle("platform-tools/../../escaped")
        with patch("slg_agent.adb_runtime.host_platform", return_value=("linux", "x86_64")), self.mocked_run() as run:
            with self.assertRaisesRegex(DeviceError, "无效路径"):
                self.runtime.ensure()
            self.assertFalse((self.root / "escaped").exists())
            run.assert_not_called()

    def test_concurrent_initialization_runs_once(self):
        with patch("slg_agent.adb_runtime.host_platform", return_value=("linux", "x86_64")), self.mocked_run() as run:
            with ThreadPoolExecutor(max_workers=4) as executor:
                paths = list(executor.map(lambda _: self.runtime.ensure(), range(4)))
            self.assertEqual(len(set(paths)), 1)
            self.assertEqual(run.call_count, 1)

    def test_bundled_archives_checksums_platform_binaries_and_windows_dlls(self):
        folder = Path(__file__).resolve().parents[1] / "src/slg_agent/vendor/adb"
        manifest = json.loads((folder / "manifest.json").read_text())
        self.cache.mkdir()
        for host, package in manifest["hosts"].items():
            archive = folder / package["archive"]
            self.assertEqual(digest_file(archive), package["sha256"])
            target = self.root / host
            self.runtime._extract(archive, target, package)
            self.assertTrue(self.runtime._valid(target, package))
            binary = (target / package["executable"]).read_bytes()
            self.assertTrue((target / "platform-tools/NOTICE.txt").is_file())
            if host == "windows":
                for dll in ["AdbWinApi.dll", "AdbWinUsbApi.dll", "libwinpthread-1.dll"]:
                    self.assertTrue((target / "platform-tools" / dll).is_file())
                self.assertEqual(binary[:2], b"MZ")
            elif host == "linux":
                self.assertEqual(binary[:4], b"\x7fELF")
                self.assertEqual(struct.unpack_from("<H", binary, 18)[0], 62)
            else:
                self.assertEqual(struct.unpack_from(">I", binary)[0], 0xcafebabe)
                count = struct.unpack_from(">I", binary, 4)[0]
                cpus = {struct.unpack_from(">I", binary, 8 + i*20)[0] for i in range(count)}
                self.assertEqual(cpus, {0x01000007, 0x0100000c})


if __name__ == "__main__":
    unittest.main()

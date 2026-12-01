import io
import json
import struct
import tempfile
import unittest
import zipfile
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from slg_agent.android_plugin import AndroidPlugin, AVD_NAME
from slg_agent.errors import DeviceError
from slg_agent.web import create_app

ROOT = Path(__file__).resolve().parents[1]


def archive(entries):
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w') as result:
        for name, content in entries.items():
            result.writestr(name, content)
    return output.getvalue()


def elf(machine=62):
    result = bytearray(64)
    result[:6] = b'\x7fELF\x02\x01'
    result[18:20] = machine.to_bytes(2, 'little')
    return bytes(result)


class OfflineFixture:
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.plugin = AndroidPlugin(self.root / 'plugin')
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(patch('slg_agent.android_plugin.host', return_value=('linux', 'x64', 'x86_64')))
        self.stack.enter_context(patch('slg_agent.android_plugin.shutil.disk_usage', return_value=Mock(free=100 * 1024**3)))
        self.network = self.stack.enter_context(patch('slg_agent.android_plugin.fetch_xml', side_effect=AssertionError('Network used')))
        self.adb = self.root / 'bundled-adb'
        self.adb.mkdir()
        (self.adb / 'adb').write_bytes(b'bundled adb fixture')
        self.stack.enter_context(patch('slg_agent.android_plugin.ADBRuntime.ensure', return_value=str(self.adb / 'adb')))

    def packages(self, binary=None, properties=None, extra=None):
        emulator = archive({'emulator/emulator': binary or elf()})
        metadata = {'AndroidVersion.ApiLevel': '35', 'SystemImage.Abi': 'x86_64', 'SystemImage.TagId': 'default'}
        metadata.update(properties or {})
        entries = {'x86_64/source.properties': '\n'.join(f'{key}={value}' for key, value in metadata.items()),
                   'x86_64/system.img': b'fixture-system-image', 'x86_64/ramdisk.img': b'fixture-ramdisk'}
        entries.update(extra or {})
        return emulator, archive(entries)

    def install(self, packages=None, accepted=True):
        emulator, image = packages or self.packages()
        return self.plugin.import_archives(io.BytesIO(emulator), io.BytesIO(image), accepted)


class OfflineTests(OfflineFixture, unittest.TestCase):
    def test_import_without_network_creates_restartable_avd(self):
        result = self.install()
        self.assertEqual(result['status'], 'ready')
        self.assertTrue(result['installed'])
        self.assertTrue(AndroidPlugin(self.plugin.directory).valid())
        self.assertEqual((self.plugin.sdk / 'platform-tools/adb').read_bytes(), b'bundled adb fixture')
        self.assertTrue(self.plugin.executable.stat().st_mode & 0o111)
        info = json.loads((self.plugin.directory / 'installed.json').read_text())
        self.assertEqual(info['source'], 'offline')
        config = (self.plugin.avd_home / f'{AVD_NAME}.avd/config.ini').read_text()
        self.assertIn(str(self.plugin.sdk / info['image_path']), config)
        self.assertEqual(list(self.plugin.directory.glob('.install-*')), [])
        self.network.assert_not_called()

    def test_license_required_before_state_change(self):
        with self.assertRaisesRegex(DeviceError, '许可条款'):
            self.install(accepted=False)
        self.assertEqual(self.plugin.state, 'not_installed')
        self.assertFalse(self.plugin.directory.exists())

    def test_rejects_wrong_os_and_cpu(self):
        for binary in (b'MZ' + b'\0' * 62, elf(183)):
            with self.subTest(binary=binary[:6]), self.assertRaisesRegex(DeviceError, '架构不匹配'):
                self.install(self.packages(binary=binary))
            self.assertFalse(self.plugin.valid())
            self.assertFalse(self.plugin.sdk.exists())

    def test_rejects_wrong_image_version_tag_and_abi(self):
        for properties in ({'AndroidVersion.ApiLevel': '34'}, {'SystemImage.TagId': 'google_apis'},
                           {'SystemImage.Abi': 'arm64-v8a'}):
            with self.subTest(properties=properties), self.assertRaisesRegex(DeviceError, 'API 35'):
                self.install(self.packages(properties=properties))
            self.assertFalse(self.plugin.sdk.exists())

    def test_rejects_corrupt_and_incomplete_archives_then_allows_retry(self):
        emulator, image = self.packages()
        cases = [(b'not zip', image), (emulator, archive({'x86_64/system.img': b'image'})),
                 (emulator, image.replace(b'fixture-system-image', b'fixture-system-imagX'))]
        for packages in cases:
            with self.subTest(size=len(packages[1])), self.assertRaises(DeviceError):
                self.install(packages)
            self.assertEqual(self.plugin.state, 'error')
            self.assertFalse(self.plugin.valid())
            self.assertEqual(list(self.plugin.directory.glob('.install-*')), [])
        self.assertTrue(self.install()['installed'])

    def test_rejects_path_traversal_and_cleans_staging(self):
        with self.assertRaisesRegex(DeviceError, '无效路径'):
            self.install(self.packages(extra={'../escape': 'bad'}))
        self.assertFalse(self.plugin.sdk.exists())
        self.assertEqual(list(self.plugin.directory.glob('.install-*')), [])
        self.assertFalse((self.plugin.directory / 'escape').exists())

    def test_rejects_combined_expansion_and_insufficient_space(self):
        with patch('slg_agent.android_plugin.MAX_EXTRACTED_BYTES', 1):
            with self.assertRaisesRegex(DeviceError, '解压总大小'):
                self.install()
        with patch('slg_agent.android_plugin.shutil.disk_usage', return_value=Mock(free=1)):
            with self.assertRaisesRegex(DeviceError, '12 GiB'):
                self.install()
        self.assertFalse(self.plugin.sdk.exists())

    def test_does_not_replace_installed_sdk_or_interrupt_install(self):
        self.plugin.state = 'installing'
        with self.assertRaisesRegex(DeviceError, '正在安装'):
            self.install()
        self.assertEqual(self.plugin.state, 'installing')
        self.plugin.state = 'not_installed'
        self.install()
        executable = self.plugin.executable.read_bytes()
        with self.assertRaisesRegex(DeviceError, '已安装'):
            self.install()
        self.assertEqual(self.plugin.executable.read_bytes(), executable)
        self.assertEqual(self.plugin.state, 'ready')

    def test_host_requirements_are_available_without_catalogue(self):
        self.assertEqual(self.plugin.status()['offline']['abi'], 'x86_64')
        self.network.assert_not_called()
        with patch('slg_agent.android_plugin.host', side_effect=DeviceError('unsupported host')):
            self.assertFalse(self.plugin.status()['offline']['supported'])

    def test_windows_and_macos_executable_headers(self):
        windows = b'MZ' + b'\0' * 58 + (64).to_bytes(4, 'little') + b'PE\0\0\x64\x86'
        self.plugin._check_emulator(io.BytesIO(windows), 'windows', 'x64')
        for arch, cpu in (('aarch64', 0x100000C), ('x64', 0x1000007)):
            thin = b'\xcf\xfa\xed\xfe' + cpu.to_bytes(4, 'little')
            self.plugin._check_emulator(io.BytesIO(thin), 'macosx', arch)
            fat = b'\xca\xfe\xba\xbe' + (1).to_bytes(4, 'big') + struct.pack('>IIIII', cpu, 0, 0, 0, 0)
            self.plugin._check_emulator(io.BytesIO(fat), 'macosx', arch)
        with self.assertRaises(DeviceError):
            self.plugin._check_emulator(io.BytesIO(thin), 'macosx', 'aarch64')


class OfflineAPITests(OfflineFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.app = create_app(ROOT, self.root / 'runtime')
        self.app.state.platform.android_plugin = self.plugin
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)
        self.headers = {'X-Playops-Token': self.client.get('/api/bootstrap').json()['token']}

    def upload(self, accepted='true', headers=None, files=None):
        emulator, image = self.packages()
        return self.client.post('/api/plugins/android/import', headers=self.headers if headers is None else headers,
                                data={'accepted': accepted}, files=files or {
                                    'emulator': ('emulator.zip', emulator, 'application/zip'),
                                    'image': ('image.zip', image, 'application/zip')})

    def test_api_success_closes_files_and_preserves_token_protection(self):
        self.assertEqual(self.upload(headers={}).status_code, 403)
        self.assertEqual(self.upload(headers={**self.headers, 'Origin': 'http://other.example'}).status_code, 403)
        self.assertEqual(self.upload(accepted='false').status_code, 400)
        with patch.object(self.plugin, 'import_archives', wraps=self.plugin.import_archives) as install:
            response = self.upload()
            self.assertEqual(response.status_code, 200, response.text)
            self.assertTrue(response.json()['installed'])
            self.assertTrue(all(stream.closed for stream in install.call_args.args[:2]))
        self.network.assert_not_called()

    def test_api_rejects_missing_wrong_and_duplicate_files(self):
        emulator, image = self.packages()
        cases = [{'emulator': ('a.zip', emulator)},
                 {'emulator': ('a.exe', emulator), 'image': ('b.zip', image)},
                 [('emulator', ('a.zip', emulator)), ('emulator', ('b.zip', image))]]
        for files in cases:
            with self.subTest(files=str(files)[:40]):
                response = self.upload(files=files)
                self.assertEqual(response.status_code, 400, response.text)
        self.assertFalse(self.plugin.valid())

    def test_api_rejects_oversized_files_and_chunked_upload(self):
        with patch('slg_agent.routes.devices.MAX_EMULATOR_BYTES', 1):
            self.assertEqual(self.upload().status_code, 413)
        with patch('slg_agent.routes.devices.MAX_EMULATOR_BYTES', 1), patch('slg_agent.routes.devices.MAX_IMAGE_BYTES', 1):
            response = self.client.post('/api/plugins/android/import', headers={**self.headers,
                                        'Content-Type': 'multipart/form-data; boundary=test'},
                                        content=iter([b'--test\r\n', b'x' * 70000]))
            self.assertEqual(response.status_code, 400, response.text)
        self.assertFalse(self.plugin.valid())

    def test_api_rejects_malformed_and_non_multipart_requests(self):
        for content_type, content in [('application/json', b'{}'), ('multipart/form-data', b'bad'),
                                      ('multipart/form-data; boundary=test', b'invalid')]:
            with self.subTest(content_type=content_type):
                response = self.client.post('/api/plugins/android/import',
                                            headers={**self.headers, 'Content-Type': content_type}, content=content)
                self.assertEqual(response.status_code, 400, response.text)


if __name__ == '__main__':
    unittest.main()

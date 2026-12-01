import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from slg_agent.device import DemoDevice
from slg_agent.errors import ConfigError
from slg_agent.package_bundle import Bundle, describe, extract, is_bundle_name, scan
from slg_agent.platform import Platform, Session
from slg_agent.web import create_app

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = 'com.example.game'


def bundle_bytes(base='com.example.game.apk', split=True, obb=True, manifest=True, extra=None):
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as archive:
        archive.writestr(base, b'P' * 4000)
        if split:
            archive.writestr('config.arm64_v8a.apk', b'S' * 1000)
            archive.writestr('config.xxhdpi.apk', b'S' * 900)
        if obb:
            archive.writestr(f'Android/obb/{PACKAGE}/main.1.{PACKAGE}.obb', b'O' * 2000)
            archive.writestr(f'Android/obb/{PACKAGE}/patch.1.{PACKAGE}.obb', b'O' * 500)
        if manifest:
            archive.writestr('manifest.json', json.dumps({
                'package_name': PACKAGE, 'name': 'Demo Game',
                'split_apks': [{'file': 'config.arm64_v8a.apk', 'id': 'config.arm64_v8a'},
                               {'file': 'config.xxhdpi.apk', 'id': 'config.xxhdpi'}]}))
        archive.writestr('icon.png', b'i')
        for name, payload in (extra or {}).items():
            archive.writestr(name, payload)
    return out.getvalue()


def apk_bytes():
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as archive:
        archive.writestr('AndroidManifest.xml', b'fixture manifest')
    return out.getvalue()


class BundleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def write(self, payload, name='game.xapk'):
        path = self.root / name
        path.write_bytes(payload)
        return path

    def test_bundle_suffixes(self):
        self.assertTrue(is_bundle_name('game.XAPK'))
        self.assertTrue(is_bundle_name('game.apks'))
        self.assertTrue(is_bundle_name('game.apkm'))
        self.assertFalse(is_bundle_name('game.apk'))
        self.assertFalse(is_bundle_name('game.zip'))

    def test_scan_orders_base_first_and_maps_obb(self):
        contents = scan(self.write(bundle_bytes()))
        self.assertEqual(contents['apks'][0], 'com.example.game.apk')
        self.assertEqual(contents['splits'], {'config.arm64_v8a.apk', 'config.xxhdpi.apk'})
        self.assertEqual(contents['obb_packages'], [PACKAGE])
        self.assertEqual(contents['package'], PACKAGE)
        self.assertEqual(contents['label'], 'Demo Game')
        self.assertEqual(len(contents['obb']), 2)
        self.assertIn('3 个 APK', describe(self.write(bundle_bytes())))

    def test_extract_writes_apks_and_obb_tree(self):
        bundle = extract(self.write(bundle_bytes()), self.root / 'out')
        self.assertIsInstance(bundle, Bundle)
        self.assertEqual([path.name for path in bundle.apks],
                         ['com.example.game.apk', 'config.arm64_v8a.apk', 'config.xxhdpi.apk'])
        self.assertEqual(bundle.splits, 2)
        self.assertTrue(all(path.is_file() for path in bundle.apks))
        self.assertEqual([path.name for path in bundle.obb], [PACKAGE])
        self.assertEqual(sorted(item.name for item in bundle.obb[0].iterdir()),
                         [f'main.1.{PACKAGE}.obb', f'patch.1.{PACKAGE}.obb'])
        self.assertFalse((self.root / 'out' / 'icon.png').exists())
        self.assertEqual(bundle.public()['splits'], 2)

    def test_base_without_manifest_is_largest_apk(self):
        payload = bundle_bytes(base='renamed.apk', manifest=False)
        bundle = extract(self.write(payload), self.root / 'out')
        self.assertEqual(bundle.apks[0].name, 'renamed.apk')

    def test_member_escaping_destination_is_rejected(self):
        payload = bundle_bytes(extra={'../evil.apk': b'E' * 100})
        with self.assertRaisesRegex(ConfigError, '不安全'):
            extract(self.write(payload), self.root / 'out')
        self.assertFalse((self.root / 'evil.apk').exists())

    def test_archive_without_apk_is_rejected(self):
        out = io.BytesIO()
        with zipfile.ZipFile(out, 'w') as archive:
            archive.writestr('readme.txt', b'nothing here')
        with self.assertRaisesRegex(ConfigError, '没有找到 APK'):
            scan(self.write(out.getvalue()))

    def test_non_zip_is_rejected(self):
        with self.assertRaisesRegex(ConfigError, 'zip'):
            scan(self.write(b'not a zip at all'))


class BundleInstallTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.platform = Platform(ROOT, Path(self.temp.name))
        self.device = Mock(wraps=DemoDevice())
        self.device.identity = 'adb:fixture'
        self.device.serial = 'fixture'
        self.device.adb = '/adb'
        self.session = Session(self.platform,
                               dict(id='test', mode='adb', serial='fixture', name='test', account='test',
                                    adapter_id='android_manual'),
                               self.platform.adapters['android_manual'], self.device)
        self.platform.sessions['test'] = self.session
        self.bundle_path = Path(self.temp.name) / 'game.xapk'
        self.bundle_path.write_bytes(bundle_bytes())

    def tearDown(self):
        self.platform.close()
        self.temp.cleanup()

    def test_bundle_install_uses_install_multiple_and_pushes_obb(self):
        spawned, pushed, created = [], [], []

        def spawn(argv, stdout=None, stderr=None, **kwargs):
            spawned.append(list(argv))
            stdout.write(b'Success\n')
            stdout.flush()
            process = Mock()
            process.poll.return_value = 0
            process.returncode = 0
            return process

        def run(argv, **kwargs):
            (created if argv[3:4] == ['shell'] else pushed).append(list(argv))
            return Mock(returncode=0, stdout=b'', stderr=b'')

        with patch('slg_agent.platform.subprocess.Popen', side_effect=spawn), \
                patch('slg_agent.platform.subprocess.run', side_effect=run):
            result = self.platform.install_bundle('test', self.bundle_path)

        self.assertEqual(result['status'], 'installed')
        self.assertEqual(len(spawned), 1)
        argv = spawned[0]
        self.assertEqual(argv[:6], ['/adb', '-s', 'fixture', 'install-multiple', '-r', '--no-streaming'])
        self.assertEqual([Path(item).name for item in argv[6:]],
                         ['com.example.game.apk', 'config.arm64_v8a.apk', 'config.xxhdpi.apk'])
        self.assertTrue(all(argv[6 + index].endswith(('.apk',)) for index in range(3)))
        self.assertEqual(len(pushed), 1)
        self.assertEqual(pushed[0][:4], ['/adb', '-s', 'fixture', 'push'])
        self.assertTrue(pushed[0][4].endswith(f'Android/obb/{PACKAGE}'))
        self.assertEqual(pushed[0][5], '/sdcard/Android/obb/')
        self.assertEqual(created[0][:6], ['/adb', '-s', 'fixture', 'shell', 'mkdir', '-p'])
        self.assertFalse(self.session.installing)
        self.assertEqual(self.session.apk_install['status'], 'installed')

    def test_bundle_install_failure_releases_state(self):
        def spawn(argv, stdout=None, stderr=None, **kwargs):
            stdout.write(b'Failure [INSTALL_FAILED_MISSING_SPLIT]\n')
            stdout.flush()
            process = Mock()
            process.poll.return_value = 1
            process.returncode = 1
            return process

        with patch('slg_agent.platform.subprocess.Popen', side_effect=spawn):
            with self.assertRaisesRegex(Exception, 'MISSING_SPLIT'):
                self.platform.install_bundle('test', self.bundle_path)
        self.assertFalse(self.session.installing)
        self.assertEqual(self.session.apk_install['status'], 'failed')

    def test_bundle_requires_android_session(self):
        self.session.config['mode'] = 'lan'
        with self.assertRaisesRegex(ConfigError, 'App 连接'):
            self.platform.install_bundle('test', self.bundle_path)


class BundleUploadTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.app = create_app(ROOT, self.root / 'runtime')
        self.platform = self.app.state.platform
        self.device = Mock(wraps=DemoDevice())
        self.device.identity = 'adb:fixture'
        adapter = self.platform.adapters['android_manual']
        config = dict(id='testadb', name='Test ADB', mode='adb', account='test', serial='fixture',
                      adapter_id=adapter.id)
        self.platform.sessions['testadb'] = Session(self.platform, config, adapter, self.device)

    def tearDown(self):
        self.platform.close()
        self.temp.cleanup()

    def test_xapk_upload_routes_to_bundle_install(self):
        with TestClient(self.app) as client:
            token = client.get('/api/bootstrap').json()['token']
            headers = {'X-Playops-Token': token, 'X-Filename': 'game.xapk'}
            url = '/api/sessions/testadb/apk'
            with patch.object(self.platform, 'install_bundle', return_value={'status': 'installed'}) as install:
                response = client.post(url, headers=headers, content=bundle_bytes())
                self.assertEqual(response.status_code, 200, response.text)
                target = install.call_args.args[1]
                self.assertEqual(install.call_args.args[0], 'testadb')
                self.assertTrue(str(target).endswith('bundle.xapk'))
                self.assertFalse(target.exists())
            with patch.object(self.platform, 'install_apk') as apk_install:
                response = client.post(url, headers={**headers, 'X-Filename': 'game.zip'}, content=bundle_bytes())
                self.assertEqual(response.status_code, 400)
                self.assertFalse(apk_install.called)
                response = client.post(url, headers=headers, content=b'not a zip')
                self.assertEqual(response.status_code, 400)
                response = client.post(url, headers={**headers, 'X-Filename': 'plain.apk'}, content=apk_bytes())
                self.assertEqual(apk_install.call_args.args[0], 'testadb')
                self.assertTrue(str(apk_install.call_args.args[1]).endswith('bundle.apk'))


if __name__ == '__main__':
    unittest.main()

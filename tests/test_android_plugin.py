import hashlib
import io
import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from slg_agent.android_plugin import AndroidPlugin, AVD_NAME, official_url, package
from slg_agent.device import DemoDevice
from slg_agent.errors import DeviceError
from slg_agent.platform import Session
from slg_agent.web import create_app

ROOT = Path(__file__).resolve().parents[1]


def apk_bytes():
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as archive:
        archive.writestr('AndroidManifest.xml', b'fixture manifest')
    return out.getvalue()


class PluginTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.plugin = AndroidPlugin(self.root / 'plugin')

    def tearDown(self):
        self.temp.cleanup()

    def catalogue(self):
        return dict(packages=[dict(id='emulator', license_id='android-sdk-license', license='test license'),
                              dict(id='system-images', license_id='android-sdk-license', license='test license')],
                    abi='arm64-v8a', download_bytes=100, required_free_bytes=1, license_digest='fixture-digest')

    def fixture_download(self, item, path):
        with zipfile.ZipFile(path, 'w') as z:
            if item['id'] == 'emulator':
                z.writestr('emulator/' + self.plugin.executable.name, b'fixture')
            else:
                z.writestr('arm64-v8a/system.img', b'system')
                z.writestr('arm64-v8a/ramdisk.img', b'ramdisk')

    def test_install_publish_and_restart(self):
        self.plugin.catalogue = self.catalogue()
        with patch.object(self.plugin, '_download', side_effect=self.fixture_download):
            self.plugin.start(True, 'fixture-digest')
            self.plugin.thread.join(5)
        self.assertEqual(self.plugin.state, 'ready', self.plugin.error)
        self.assertTrue(self.plugin.valid())
        self.assertTrue((self.plugin.sdk / 'platform-tools' / ('adb.exe' if __import__('os').name == 'nt' else 'adb')).is_file())
        self.assertEqual(AndroidPlugin(self.plugin.directory).status()['status'], 'ready')
        config = (self.plugin.avd_home / f'{AVD_NAME}.avd/config.ini').read_text()
        self.assertIn(str(self.plugin.sdk / 'system-images/android-35/default/arm64-v8a'), config)
        self.assertEqual(list(self.plugin.directory.glob('.install-*')), [])

    def test_license_required_and_catalogue_bound(self):
        self.plugin.catalogue = self.catalogue()
        for accepted, digest in [(False, 'fixture-digest'), (True, 'old-digest')]:
            with self.assertRaises(DeviceError):
                self.plugin.start(accepted, digest)
        self.assertIsNone(self.plugin.thread)

    def test_failed_install_can_retry(self):
        self.plugin.catalogue = self.catalogue()
        with patch.object(self.plugin, '_download', side_effect=DeviceError('download failed')):
            self.plugin.start(True, 'fixture-digest')
            self.plugin.thread.join(5)
        self.assertEqual(self.plugin.state, 'error')
        self.assertFalse(self.plugin.valid())
        with patch.object(self.plugin, '_download', side_effect=self.fixture_download):
            self.plugin.start(True, 'fixture-digest')
            self.plugin.thread.join(5)
        self.assertEqual(self.plugin.state, 'ready')

    def test_official_origin_only(self):
        for url in ['http://dl.google.com/android/repository/a.zip', 'https://evil.example/a.zip',
                    'https://dl.google.com.evil.example/android/repository/a.zip']:
            with self.assertRaises(DeviceError):
                official_url(url)

    def test_extract_rejects_traversal(self):
        path = self.root / 'bad.zip'
        with zipfile.ZipFile(path, 'w') as archive:
            archive.writestr('../escape', 'bad')
        with self.assertRaises(DeviceError):
            AndroidPlugin.extract(path, self.root / 'out')
        self.assertFalse((self.root / 'escape').exists())

    def test_checksum_and_truncated_download(self):
        content = b'fixture'
        item = dict(url='https://dl.google.com/android/repository/test.zip', algorithm='sha256',
                    size=len(content), checksum=hashlib.sha256(content).hexdigest())
        def response():
            r = io.BytesIO(content)
            r.url = item['url']
            return r
        for change in [dict(checksum='0'*64), dict(size=len(content)+1), dict(size=1)]:
            with patch('slg_agent.android_plugin.urllib.request.urlopen', return_value=response()):
                with self.assertRaises(DeviceError):
                    self.plugin._download({**item, **change}, self.root / 'download')

    def test_stable_host_archive_selection(self):
        xml = '''<repository><license id="license">terms</license>
          <remotePackage path="emulator"><revision><major>99</major></revision><channelRef ref="channel-2"/></remotePackage>
          <remotePackage path="emulator"><revision><major>37</major></revision><channelRef ref="channel-0"/>
          <uses-license ref="license"/><archives><archive><host-os>macosx</host-os><host-arch>aarch64</host-arch>
          <complete><size>42</size><checksum type="sha1">abc</checksum><url>emulator.zip</url></complete>
          </archive></archives></remotePackage></repository>'''
        selected = package(ET.fromstring(xml), 'emulator', 'https://dl.google.com/android/repository/', 'macosx', 'aarch64')
        self.assertEqual(selected['version'], '37.0.0')
        self.assertEqual(selected['license'], 'terms')

    def test_apk_upload_targets_adb_and_cleans_temp(self):
        app = create_app(ROOT, self.root / 'runtime')
        platform = app.state.platform
        fake = Mock(wraps=DemoDevice())
        fake.identity='adb:fixture'
        adapter = platform.adapters['android_manual']
        config=dict(id='testadb', name='Test ADB', mode='adb', account='test', serial='fixture', adapter_id=adapter.id)
        platform.sessions['testadb'] = Session(platform, config, adapter, fake)
        with TestClient(app) as client:
            headers={'X-Playops-Token':client.get('/api/bootstrap').json()['token'], 'X-Filename':'test.apk'}
            url='/api/sessions/testadb/apk'
            with patch.object(platform, 'install_apk', return_value={'status':'installed'}) as install:
                self.assertEqual(client.post(url, content=apk_bytes()).status_code, 403)
                response=client.post(url, headers=headers, content=apk_bytes())
                self.assertEqual(response.status_code, 200, response.text)
                self.assertFalse(install.call_args.args[1].exists())
                self.assertEqual(install.call_args.args[0], 'testadb')
                self.assertEqual(client.post(url, headers=headers, content=b'not apk').status_code, 400)
                self.assertEqual(client.post(url, headers={**headers,'X-Filename':'test.zip'}, content=apk_bytes()).status_code, 400)
                platform.sessions['testadb'].planning=True
                self.assertEqual(client.post(url, headers=headers, content=apk_bytes()).status_code, 409)
                platform.sessions['testadb'].planning=False
                self.assertEqual(client.post('/api/sessions/demo/apk',headers=headers,content=apk_bytes()).status_code,400)
            with patch.object(platform, 'install_apk', side_effect=DeviceError('install failed')) as install:
                self.assertEqual(client.post(url, headers=headers, content=apk_bytes()).status_code,400)
                self.assertFalse(install.call_args.args[1].exists())
            platform.android_plugin=self.plugin
            self.plugin.catalogue=self.catalogue()
            self.assertEqual(client.get('/api/plugins/android').json()['status'],'not_installed')
            self.assertEqual(client.post('/api/plugins/android/install', headers=headers,
                                        json=dict(accepted=False,license_digest='fixture-digest')).status_code,400)


if __name__ == '__main__':
    unittest.main()

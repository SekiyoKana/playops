import base64
import io
import tempfile
import threading
import time
import unittest
from pathlib import Path

from PIL import Image
from fastapi.testclient import TestClient
from websockets.sync.client import connect

from slg_agent.device_link import DeviceLinkServer, LanDevice
from slg_agent.errors import UnsupportedAction
from slg_agent.web import create_app
from tests.test_autonomous import ROOT


def png_bytes():
    out = io.BytesIO()
    Image.new('RGB', (24, 24), 'black').save(out, 'PNG')
    return out.getvalue()


class DeviceLinkTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.server = DeviceLinkServer(Path(self.temp.name) / 'links.json', host='127.0.0.1', port=0)
        self.pairing = self.server.new_pairing()
        self.assertTrue(self.pairing['payload'].startswith('playops://pair?'))
        self.assertIn('code=' + self.pairing['code'], self.pairing['payload'])
        self.assertTrue(self.pairing['qr'].startswith('data:image/png;base64,'))
        qr_image = Image.open(io.BytesIO(base64.b64decode(self.pairing['qr'].split(',', 1)[1])))
        self.assertGreater(qr_image.width, 100)
        self.client = connect(f'ws://127.0.0.1:{self.server.port}/link', proxy=None, max_size=16 * 1024 * 1024)
        self.client.send('{ "type": "pair", "code": "%s", "device": {"id": "test-device-1234", "name": "Test Phone", "model": "Pixel", "android": "14", "width": 1080, "height": 2400, "versionCode": 1, "versionName": "1.0.0", "capabilities": ["screenshot", "gesture", "apps", "update"] } }' % self.pairing['code'])
        import json
        self.paired = json.loads(self.client.recv(timeout=5))
        self.assertEqual(self.paired['type'], 'paired')
        self.linked = self.server.get('test-device-1234')
        self.device = LanDevice(self.linked)
        self.commands = []
        self.last_update = None
        self.running = True
        self.worker = threading.Thread(target=self.serve_app, daemon=True)
        self.worker.start()

    def tearDown(self):
        self.running = False
        try:
            self.client.close()
        except Exception:
            pass
        self.worker.join(timeout=2)
        self.server.close()
        self.temp.cleanup()

    def serve_app(self):
        import json
        image = png_bytes()
        while self.running:
            try:
                raw = self.client.recv(timeout=1)
            except Exception:
                continue
            try:
                message = json.loads(raw)
            except ValueError:
                continue
            if message.get('type') != 'command':
                continue
            action, identifier = message.get('action'), message.get('id')
            self.commands.append(action)
            result = {'type': 'result', 'id': identifier, 'ok': True}
            if action == 'screenshot':
                result.update(png=base64.b64encode(image).decode(), width=24, height=24,
                              foreground='com.test.game')
            elif action == 'apps':
                result['packages'] = ['com.test.game']
            elif action == 'foreground':
                result['package'] = 'com.test.game'
            elif action == 'update':
                self.last_update = message
                result['message'] = '安装程序已打开'
            self.client.send(json.dumps(result))

    def test_home_is_unsupported_when_app_does_not_advertise_it(self):
        with self.assertRaises(UnsupportedAction):
            self.device.home()
        self.assertNotIn('home', self.commands)

    def test_wifi_update_sends_apk_and_version(self):
        import base64
        result = self.device.update(base64.b64encode(b'APK-BYTES').decode(), 2, '1.1.0')
        self.assertEqual(result.get('message'), '安装程序已打开')
        self.assertEqual(self.last_update['versionCode'], 2)
        self.assertEqual(base64.b64decode(self.last_update['apk']), b'APK-BYTES')

    def test_pair_and_commands(self):
        frame = self.device.screenshot()
        self.assertEqual((frame.width, frame.height), (24, 24))
        self.assertEqual(frame.metadata['foreground'], 'com.test.game')
        self.device.tap(12, 24)
        self.device.swipe(1, 2, 3, 4, 500)
        self.device.back()
        self.device.launch('com.test.game')
        self.assertEqual(self.device.installed_packages(), ['com.test.game'])
        self.assertEqual(self.device.foreground_package(), 'com.test.game')
        time.sleep(.2)
        self.assertEqual(self.commands[:6], ['screenshot', 'tap', 'swipe', 'back', 'launch', 'apps'])

    def test_auth_reconnect_and_remove(self):
        token = self.paired['token']
        self.client.close()
        time.sleep(.2)
        self.assertFalse(self.linked.connected)
        client = connect(f'ws://127.0.0.1:{self.server.port}/link', proxy=None, max_size=16 * 1024 * 1024)
        import json
        client.send(json.dumps({'type': 'auth', 'token': token}))
        welcome = json.loads(client.recv(timeout=5))
        self.assertEqual(welcome['type'], 'welcome')
        self.assertEqual(welcome['device_id'], 'test-device-1234')
        client.close()
        self.server.remove('test-device-1234')
        self.assertIsNone(self.server.get('test-device-1234'))

    def test_pairing_code_is_single_use(self):
        import json
        second = connect(f'ws://127.0.0.1:{self.server.port}/link', proxy=None, max_size=16 * 1024 * 1024)
        second.send(json.dumps({'type': 'pair', 'code': self.pairing['code'],
                                'device': {'id': 'another-device', 'name': 'x', 'width': 1, 'height': 1}}))
        message = json.loads(second.recv(timeout=5))
        self.assertEqual(message['type'], 'error')
        second.close()

class DeviceLinkPlatformTests(unittest.TestCase):
    def test_lan_session_can_be_added(self):
        import json
        with tempfile.TemporaryDirectory() as folder:
            app = create_app(ROOT, Path(folder))
            platform = app.state.platform
            pairing = platform.device_link.new_pairing()
            client = connect(f'ws://127.0.0.1:{platform.device_link.port}/link', proxy=None, max_size=16 * 1024 * 1024)
            client.send(json.dumps({'type': 'pair', 'code': pairing['code'],
                                    'device': {'id': 'platform-device-1', 'name': 'Phone',
                                               'model': 'Pixel', 'android': '14', 'width': 1080,
                                               'height': 2400, 'versionCode': 1, 'versionName': '1.0.0',
                                               'capabilities': ['screenshot', 'update']}}))
            paired = json.loads(client.recv(timeout=5))
            self.assertEqual(paired['type'], 'paired')
            image = base64.b64encode(png_bytes()).decode()
            seen_update = []
            running = True
            def serve():
                while running:
                    try:
                        raw = client.recv(timeout=1)
                    except Exception:
                        continue
                    try:
                        message = json.loads(raw)
                    except ValueError:
                        continue
                    if message.get('type') != 'command':
                        continue
                    result = {'type': 'result', 'id': message.get('id'), 'ok': True}
                    if message.get('action') == 'screenshot':
                        result.update(png=image, width=24, height=24, foreground='com.test.game')
                    elif message.get('action') == 'apps':
                        result['packages'] = ['com.test.game']
                    elif message.get('action') == 'update':
                        seen_update.append(message)
                        result['message'] = '安装程序已打开'
                    client.send(json.dumps(result))
            worker = threading.Thread(target=serve, daemon=True)
            worker.start()
            try:
                session = platform.add_lan_session('platform-device-1', 'android_manual', 'tester', '手机')
                self.assertEqual(session.config['mode'], 'lan')
                self.assertEqual(session.public()['mode'], 'lan')
                snapshot = platform.device_link_snapshot()
                self.assertIn('platform-device-1', [item['id'] for item in snapshot['devices']])
                self.assertEqual(snapshot['latest']['versionCode'], 8)
                self.assertTrue(snapshot['devices'][0]['needsUpdate'])
                self.assertEqual(platform.agent_apps(session.config['id'])['packages'], ['com.test.game'])
                updated = platform.update_lan_client('platform-device-1')
                self.assertEqual(updated['status'], 'sent')
                self.assertEqual(seen_update[-1]['versionCode'], 8)
                self.assertTrue(seen_update[-1]['apk'])
                info = platform.client_update_info()
                self.assertEqual(info['versionName'], '1.3.3')
                self.assertTrue(info['available'])
            finally:
                running = False
                worker.join(timeout=2)
                try:
                    client.close()
                except Exception:
                    pass
                platform.close()


class ClientInstallTests(unittest.TestCase):
    def test_emulator_update_uses_live_adb_serial_and_releases_install_state(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        import subprocess
        with tempfile.TemporaryDirectory() as folder:
            app = create_app(ROOT, Path(folder))
            platform = app.state.platform
            transport = SimpleNamespace(adb='/runtime/adb', serial='emulator-5562')
            inner = SimpleNamespace(_device=Mock(return_value=transport))
            session = SimpleNamespace(config={'id': 'emulator-session', 'mode': 'android-emulator',
                'serial': 'PlayOps_Builtin_35', 'avd': 'PlayOps_Builtin_35'},
                device=SimpleNamespace(inner=inner, lock=threading.RLock()),
                client_install=None, running=False, planning=False, installing=False,
                adapter=platform.adapters['android_manual'], require_power=lambda: None,
                lock=threading.RLock(), close=Mock())
            session.public = lambda: {'id': session.config['id'], 'client_install': session.client_install,
                                      'installing': session.installing}
            platform.sessions['emulator-session'] = session
            commands = []
            def install(command, **kwargs):
                self.assertTrue(session.installing)
                commands.append(command)
                return subprocess.CompletedProcess(command, 0,
                    'I1116 ev_poll_posix.cc:588] FD from fork parent still in poll list\nPerforming Push Install\nSuccess\n')
            with TestClient(app) as client:
                headers = {'X-Playops-Token': client.get('/api/bootstrap').json()['token']}
                endpoint = '/api/sessions/emulator-session/client'
                self.assertEqual(client.post(endpoint).status_code, 403)
                with patch('slg_agent.platform.subprocess.run', side_effect=install):
                    response = client.post(endpoint, headers=headers)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()['client_install']['status'], 'installed')
                self.assertFalse(response.json()['installing'])
                self.assertEqual(commands[0][:3], ['/runtime/adb', '-s', 'emulator-5562'])
                self.assertNotIn('PlayOps_Builtin_35', commands[0])
                # Resolve the transport again for every update, including port changes.
                transport.serial = 'emulator-5564'
                with patch('slg_agent.platform.subprocess.run', side_effect=install):
                    self.assertEqual(client.post(endpoint, headers=headers).status_code, 200)
                self.assertEqual(commands[-1][2], 'emulator-5564')
                session.running = True
                self.assertEqual(client.post(endpoint, headers=headers).status_code, 409)
                session.running = False
                with patch('slg_agent.platform.subprocess.run', side_effect=OSError('transport failed')):
                    response = client.post(endpoint, headers=headers)
                self.assertEqual(response.json()['client_install']['status'], 'error')
                self.assertFalse(session.installing)

    def test_bundled_client_is_installed_on_adb_session(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as folder:
            app = create_app(ROOT, Path(folder))
            platform = app.state.platform
            fake = Path(folder) / 'fake-adb'
            log = Path(folder) / 'adb.log'
            fake.write_text('#!/bin/sh\necho "$@" > "%s"\necho Success\n' % log)
            fake.chmod(0o755)
            inner = SimpleNamespace(_device=lambda: SimpleNamespace(adb=str(fake), serial='serial-1'))
            session = SimpleNamespace(config={'mode': 'adb'}, device=SimpleNamespace(inner=inner), client_install=None)
            platform._install_client(session)
            self.assertEqual(session.client_install['status'], 'installed')
            self.assertIn('install', log.read_text())
            self.assertTrue(platform.client_apk().is_file())
            skipped = SimpleNamespace(config={'mode': 'demo'}, device=None, client_install=None)
            platform._install_client(skipped)
            self.assertEqual(skipped.client_install['status'], 'skipped')

            fake_inner = SimpleNamespace(_device=lambda: SimpleNamespace(adb=str(fake), serial='serial-2'))
            installed = SimpleNamespace(config={'mode': 'adb'}, device=SimpleNamespace(inner=fake_inner, lock=threading.RLock()),
                                       client_install=None, running=False, planning=False, installing=False,
                                       require_power=lambda: None, lock=threading.RLock(), close=lambda: None)
            installed.public = lambda: {'id': 'fake-install', 'client_install': installed.client_install}
            platform.sessions['fake-install'] = installed
            result = platform.install_client('fake-install')
            self.assertEqual(result['client_install']['status'], 'installed')

            closed = []
            removable = SimpleNamespace(config={'id': 'fake-remove', 'mode': 'lan', 'name': 'Fake', 'serial': 'x'},
                                        lock=threading.RLock(), running=False, planning=False, installing=False,
                                        close=lambda: closed.append(True))
            platform.sessions['fake-remove'] = removable
            platform.settings['sessions'].append({'id': 'fake-remove', 'mode': 'lan'})
            platform.remove_session('fake-remove')
            self.assertTrue(closed)
            self.assertNotIn('fake-remove', platform.sessions)
            self.assertNotIn('fake-remove', [item.get('id') for item in platform.settings['sessions']])
            platform.remove_session('demo')
            self.assertNotIn('demo', platform.sessions)
            self.assertTrue(platform.settings['demo_deleted'])
            platform.adb_runtime.path = str(fake)
            platform.adb_runtime.state = 'ready'
            direct = platform.install_client_serial('serial-3')
            self.assertEqual(direct['status'], 'installed')
            self.assertIn('serial-3', log.read_text())
            self.assertEqual(platform.device_link_snapshot()['latest']['versionName'], '1.3.3')
            platform.sessions.pop('fake-install', None)
            platform.close()

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from slg_agent.android_plugin import AndroidPlugin, AVD_NAME
from slg_agent.device import DemoDevice
from slg_agent.emulator import AndroidEmulatorDevice
from slg_agent.errors import DeviceError
from slg_agent.platform import Platform
from slg_agent.web import create_app

ROOT = Path(__file__).resolve().parents[1]


class ManagedSimulatorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.runtime = Path(self.temp.name)
        self.plugin = AndroidPlugin(self.runtime / 'plugin')
        image_path = 'system-images/android-35/default/x86_64'
        image = self.plugin.sdk / image_path
        image.mkdir(parents=True)
        (image / 'system.img').touch()
        (image / 'ramdisk.img').touch()
        self.plugin.executable.parent.mkdir(parents=True)
        self.plugin.executable.touch()
        self.plugin._create_avd('x86_64', image_path)
        (self.plugin.directory / 'installed.json').write_text(json.dumps({'image_path': image_path}))
        self.app = create_app(ROOT, self.runtime / 'state', android_plugin=self.plugin)
        self.platform = self.app.state.platform
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)
        self.addCleanup(self.platform.close)
        self.headers = {'X-Playops-Token': self.client.get('/api/bootstrap').json()['token']}
        self.devices = []

        def fake_device(avd, read_only=False):
            device = Mock(wraps=DemoDevice())
            device.identity = 'android-emulator:' + avd
            device.start = Mock()
            device.reconnect_running = Mock(return_value=False)
            device.is_running = Mock(return_value=False)
            device.close = Mock()
            self.devices.append(device)
            return device
        patcher = patch.object(self.platform, '_android_device', side_effect=fake_device)
        patcher.start()
        self.addCleanup(patcher.stop)
        installer = patch.object(self.platform, '_install_client')
        installer.start()
        self.addCleanup(installer.stop)

    def create(self, name='测试模拟器', account='test'):
        response = self.client.post('/api/plugins/android/instances', headers=self.headers,
                                    json={'name': name, 'account': account})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()

    def power(self, key, action):
        return self.client.post(f'/api/sessions/{key}/power', headers=self.headers, json={'action': action})

    def test_multiple_instances_have_independent_avd_and_are_created_off(self):
        first, second = self.create('设备一', 'one'), self.create('设备二', 'two')
        self.assertNotEqual(first['id'], second['id'])
        self.assertNotEqual(first['avd'], second['avd'])
        for item, device in zip((first, second), self.devices):
            self.assertEqual(item['power_state'], 'off')
            self.assertFalse(device.power_enabled)
            device.start.assert_not_called()
            device.screenshot.assert_not_called()
            config = (self.plugin.avd_home / f"{item['avd']}.avd/config.ini").read_text()
            self.assertIn(f"AvdId={item['avd']}", config)
            self.assertNotIn('userdata', config)
        rows = self.client.get('/api/plugins/android/instances').json()['instances']
        self.assertEqual(len(rows), 2)

    def test_power_off_does_not_reboot_on_detail_frame_or_task_requests(self):
        item = self.create()
        key, device = item['id'], self.devices[0]
        self.assertEqual(self.power(key, 'on').json()['power_state'], 'on')
        device.start.assert_called_once()
        self.assertTrue(device.power_enabled)
        self.assertEqual(self.power(key, 'off').json()['power_state'], 'off')
        self.assertFalse(device.power_enabled)
        device.close.assert_called_once()
        self.assertEqual(self.client.get(f'/api/sessions/{key}').status_code, 200)
        self.assertIsNone(self.platform.sessions[key].frames.thread)
        self.assertEqual(self.client.get(f'/api/sessions/{key}/frame.jpg').status_code, 409)
        self.assertEqual(self.client.get(f'/api/sessions/{key}/stream').status_code, 409)
        for endpoint, body in [('agent/start', {'goal': '观察'}), ('simulator-action', {'action': 'back'}),
                               ('input', {'action': 'tap', 'x': 1, 'y': 2})]:
            response = self.client.post(f'/api/sessions/{key}/{endpoint}', headers=self.headers, json=body)
            self.assertEqual(response.status_code, 409, response.text)
        device.start.assert_called_once()
        self.assertTrue((self.plugin.avd_home / f"{item['avd']}.avd/config.ini").exists())

    def test_power_is_independent_busy_guarded_and_idempotent(self):
        first, second = self.create('一', 'one'), self.create('二', 'two')
        self.assertEqual(self.power(first['id'], 'on').status_code, 200)
        self.assertEqual(self.power(first['id'], 'on').status_code, 200)
        self.devices[0].start.assert_called_once()
        self.devices[1].start.assert_not_called()
        session = self.platform.sessions[first['id']]
        for flag in ('running', 'planning', 'installing'):
            setattr(session, flag, True)
            self.assertEqual(self.power(first['id'], 'off').status_code, 409)
            setattr(session, flag, False)
        self.assertEqual(self.power(first['id'], 'invalid').status_code, 400)
        self.assertEqual(self.power(second['id'], 'off').status_code, 200)
        self.assertEqual(self.power('demo', 'on').status_code, 400)

    def test_deletion_and_adapter_change_rejected_during_power_transition(self):
        item = self.create()
        session = self.platform.sessions[item['id']]
        for status in ('starting', 'stopping'):
            session.power_state = status
            for route in (f"/api/sessions/{item['id']}", f"/api/simulators/{item['id']}"):
                self.assertEqual(self.client.delete(route, headers=self.headers).status_code, 409)
            response = self.client.put(f"/api/sessions/{item['id']}/adapter", headers=self.headers,
                                       json={'adapter_id': 'android_manual'})
            self.assertEqual(response.status_code, 409)
        session.power_state = 'off'

    def test_boot_failure_closes_process_and_keeps_instance_off(self):
        item = self.create()
        device = self.devices[0]
        device.start.side_effect = DeviceError('启动失败')
        self.assertEqual(self.power(item['id'], 'on').status_code, 400)
        self.assertEqual(self.platform.sessions[item['id']].power_state, 'off')
        self.assertFalse(device.power_enabled)
        device.close.assert_called_once()

    def test_shutdown_failure_preserves_on_state_and_allows_retry(self):
        item = self.create()
        device = self.devices[0]
        self.assertEqual(self.power(item['id'], 'on').status_code, 200)
        device.is_running.return_value = True
        device.close.side_effect = DeviceError('模拟器关机超时')
        self.assertEqual(self.power(item['id'], 'off').status_code, 400)
        session = self.platform.sessions[item['id']]
        self.assertEqual(session.power_state, 'on')
        self.assertFalse(device.power_enabled)
        self.assertEqual(session.last_error, '模拟器关机超时')
        device.close.assert_called_once()
        device.close.side_effect = None
        self.assertEqual(self.power(item['id'], 'off').status_code, 200)
        self.assertEqual(session.power_state, 'off')

    def test_restart_restores_configuration_without_starting_emulator(self):
        item = self.create()
        with patch.object(Platform, '_android_device', return_value=self.devices[0]):
            restored = Platform(ROOT, self.runtime / 'state', android_plugin=self.plugin)
        self.addCleanup(restored.close)
        self.assertEqual(restored.sessions[item['id']].public()['power_state'], 'off')
        self.assertFalse(self.devices[0].power_enabled)
        self.devices[0].start.assert_not_called()

    def test_restart_reuses_existing_emulator_and_restores_on_state(self):
        item = self.create()
        device = self.devices[0]
        device.reconnect_running.return_value = True
        with patch.object(Platform, '_android_device', return_value=device):
            restored = Platform(ROOT, self.runtime / 'state', android_plugin=self.plugin)
        self.addCleanup(restored.close)
        session = restored.sessions[item['id']]
        self.assertEqual(session.public()['power_state'], 'on')
        self.assertTrue(device.power_enabled)
        device.reconnect_running.assert_called_once()
        device.start.assert_not_called()

    def test_restart_keeps_unreachable_existing_instance_available_for_retry(self):
        item = self.create()
        device = self.devices[0]
        device.reconnect_running.side_effect = DeviceError('控制通道不可用')
        with patch.object(Platform, '_android_device', return_value=device):
            restored = Platform(ROOT, self.runtime / 'state', android_plugin=self.plugin)
        self.addCleanup(restored.close)
        session = restored.sessions[item['id']]
        self.assertEqual(session.public()['power_state'], 'off')
        self.assertEqual(session.public()['error'], '控制通道不可用')
        self.assertFalse(device.power_enabled)
        device.start.assert_not_called()

    def test_demo_deletion_persists_and_empty_app_can_start(self):
        self.assertEqual(self.client.delete('/api/sessions/demo').status_code, 403)
        self.platform.sessions['demo'].running = True
        self.assertEqual(self.client.delete('/api/sessions/demo', headers=self.headers).status_code, 409)
        self.platform.sessions['demo'].running = False
        self.assertEqual(self.client.delete('/api/sessions/demo', headers=self.headers).status_code, 200)
        restored = create_app(ROOT, self.runtime / 'state', android_plugin=self.plugin)
        with TestClient(restored) as client:
            self.assertEqual(client.get('/api/bootstrap').json()['sessions'], [])
            self.assertEqual(client.get('/api/health').status_code, 200)

    def test_new_operations_require_token_and_missing_plugin_does_not_create_instance(self):
        response = self.client.post('/api/plugins/android/instances', json={'name': 'a', 'account': 'a'})
        self.assertEqual(response.status_code, 403)
        self.plugin.executable.unlink()
        response = self.client.post('/api/plugins/android/instances', headers=self.headers,
                                    json={'name': 'a', 'account': 'a'})
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(self.platform.builtin_simulators(), [])

    def test_android_device_power_guard_and_close_terminate_process(self):
        device = AndroidEmulatorDevice(AVD_NAME, '/fake-adb', emulator=str(self.plugin.executable))
        device.power_enabled = False
        with patch('slg_agent.emulator.subprocess.Popen') as spawn:
            with self.assertRaises(DeviceError):
                device.screenshot()
            spawn.assert_not_called()
        process = Mock()
        process.poll.return_value = None
        device.process = process
        device.close()
        process.terminate.assert_called_once()
        process.wait.assert_called_once_with(timeout=10)
        self.assertIsNone(device.process)


if __name__ == '__main__':
    unittest.main()

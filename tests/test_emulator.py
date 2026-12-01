import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from slg_agent.config import load_adapter
from slg_agent.device import DemoDevice
from slg_agent.emulator import AndroidEmulatorDevice, IOSSimulatorDevice, _android_grpc_types
from slg_agent.errors import ConfigError, DeviceError
from slg_agent.platform import Platform
from slg_agent.web import create_app

ROOT = Path(__file__).resolve().parents[1]


class EmulatorTests(unittest.TestCase):
    def test_bundled_grpc_descriptor(self):
        _, types = _android_grpc_types()
        touch = types['Touch'](x=20, y=30, pressure=1)
        self.assertEqual(types['TouchEvent'](touches=[touch]).touches[0].x, 20)
        self.assertEqual(types['ClipData'](text='测试中文').text, '测试中文')

    def test_android_native_input(self):
        with patch('slg_agent.emulator.Path.is_file', return_value=True):
            device = AndroidEmulatorDevice('test', '/adb')
        device._rpc = Mock()
        device.tap(20, 30)
        self.assertEqual(device._rpc.call_args_list[0].kwargs['touches'][0].pressure, 1)
        self.assertEqual(device._rpc.call_args_list[1].kwargs['touches'][0].pressure, 0)
        device.back()
        self.assertEqual(device._rpc.call_args.args[0], 'sendKey')

    def test_android_accessibility_nodes_come_from_adb(self):
        with patch('slg_agent.emulator.Path.is_file', return_value=True):
            device = AndroidEmulatorDevice('test', '/adb')
        nodes = [dict(text='Got it', class_name='android.widget.Button', bounds=[40, 120, 240, 200], clickable=True)]
        device.start = Mock()
        device.adb_device = Mock()
        device.adb_device.accessibility_nodes.return_value = nodes
        self.assertEqual(device.accessibility_nodes(), nodes)
        device.adb_device.accessibility_nodes.assert_called_once_with(80)
        device.accessibility_nodes(limit=12)
        self.assertEqual(device.adb_device.accessibility_nodes.call_args.args, (12,))

    def test_ios_coordinate_scaling_and_input(self):
        with patch('slg_agent.emulator.shutil.which', return_value='/xcrun'):
            device = IOSSimulatorDevice('test')
        device._scale = 3
        device.start = Mock()
        device._idb = Mock()
        device.tap(300, 600)
        device._idb.assert_called_with('ui', 'tap', '100', '200')
        device.swipe(300, 600, 600, 900, 450)
        device._idb.assert_called_with('ui', 'swipe', '100', '200', '200', '300', '--duration', '0.45')
        with self.assertRaises(DeviceError):
            device.back()

    def test_ios_preserves_preexisting_boot(self):
        with patch('slg_agent.emulator.shutil.which', return_value='/xcrun'):
            device = IOSSimulatorDevice('test')
        listing = json.dumps({'devices': {'iOS': [{'udid': 'test', 'state': 'Booted'}]}}).encode()
        with patch('slg_agent.emulator._run', return_value=listing) as run:
            device.start()
            device.close()
        self.assertFalse(any('shutdown' in c.args[0] for c in run.call_args_list))
        self.assertFalse(device._booted)

    def test_ios_owned_boot_shutdown(self):
        with patch('slg_agent.emulator.shutil.which', return_value='/xcrun'):
            device = IOSSimulatorDevice('test')
        listing = json.dumps({'devices': {'iOS': [{'udid': 'test', 'state': 'Shutdown'}]}}).encode()
        with patch('slg_agent.emulator._run', return_value=listing) as run:
            device.start()
            device.close()
            run.assert_called_with(['xcrun', 'simctl', 'shutdown', 'test'], timeout=30)

    def test_api_lifecycle_input_and_guards(self):
        with tempfile.TemporaryDirectory() as folder:
            app = create_app(ROOT, Path(folder))
            platform = app.state.platform
            adapter = replace(load_adapter(ROOT / 'src/slg_agent/adapters/demo_slg.json'), id='test_android',
                              package='org.playops.test', selectors={})
            platform.adapters[adapter.id] = adapter
            fake = Mock(wraps=DemoDevice())
            fake.identity = 'android-emulator:test'
            fake.close = Mock()
            with TestClient(app) as client, patch('slg_agent.platform.AndroidEmulatorDevice', return_value=fake):
                headers = {'X-Playops-Token': client.get('/api/bootstrap').json()['token']}
                body = dict(platform='android', identifier='test', adapter_id=adapter.id,
                            name='test', account='test', read_only=True)
                response = client.post('/api/simulators', json=body, headers=headers)
                self.assertEqual(response.status_code, 201, response.text)
                key = response.json()['id']
                url = f'/api/sessions/{key}/input'
                self.assertEqual(client.post(url, json=dict(action='tap', x=20, y=30)).status_code, 403)
                self.assertEqual(client.post(url, headers=headers, json=dict(action='tap', x=20, y=30)).status_code, 200)
                fake.tap.assert_called_with(20, 30)
                for invalid in [dict(action='swipe', x=1, y=2), dict(action='tap', x=99999, y=2)]:
                    self.assertEqual(client.post(url, headers=headers, json=invalid).status_code, 400)
                session = platform.sessions[key]
                session.planning = True
                self.assertEqual(client.post(url, headers=headers, json=dict(action='tap', x=1, y=2)).status_code, 409)
                session.planning = False
                self.assertEqual(client.post('/api/simulators', json=body, headers=headers).status_code, 400)
                self.assertEqual(client.delete(f'/api/simulators/{key}', headers=headers).status_code, 200)
                fake.close.assert_called_once()
                self.assertNotIn(key, platform.sessions)
                self.assertEqual(platform.settings['sessions'], [])

    def test_platform_mismatch_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            platform = Platform(ROOT, Path(folder))
            with self.assertRaises(ConfigError):
                platform.add_simulator('ios', 'udid', 'demo_slg', 'test', 'test')
            platform.close()


if __name__ == '__main__':
    unittest.main()

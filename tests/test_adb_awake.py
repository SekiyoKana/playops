import unittest
from unittest.mock import Mock, patch
from slg_agent.device import ADBDevice, DemoDevice
from slg_agent.errors import DeviceError


class AwakeTests(unittest.TestCase):
    def device(self, enabled=True):
        with patch('slg_agent.device.shutil.which', return_value='/adb'):
            device=ADBDevice('phone-test','/adb',keep_awake=enabled)
        frame=DemoDevice().screenshot().png
        def run(*args):
            if args[:3]==('shell','settings','get'):
                return b'30000' if args[-1]=='screen_off_timeout' else b'0'
            return frame if args[0]=='exec-out' else b''
        device._run=Mock(side_effect=run)
        return device

    def test_connect_wakes_and_prevents_usb_and_battery_sleep(self):
        device=self.device()
        device.screenshot()
        device._run.assert_any_call('shell','settings','put','system','screen_off_timeout','2147483647')
        device._run.assert_any_call('shell','svc','power','stayon','true')
        device._run.assert_any_call('shell','input','keyevent','224')
        device._run.reset_mock()
        device.screenshot()
        self.assertEqual(device._run.call_count,1)
        device.close()
        device._run.assert_any_call('shell','settings','put','system','screen_off_timeout','30000')
        device._run.assert_any_call('shell','settings','put','global','stay_on_while_plugged_in','0')
        device.screenshot()
        device._run.assert_any_call('shell','svc','power','stayon','true')

    def test_default_transport_does_not_change_settings(self):
        device=self.device(False)
        device.screenshot()
        self.assertEqual(device._run.call_count,1)
        device.close()
        self.assertEqual(device._run.call_count,1)

    def test_settings_failure_restores_original_values(self):
        device=self.device()
        original=device._run.side_effect
        def run(*args):
            if args[:3]==('shell','svc','power'):raise DeviceError('denied')
            return original(*args)
        device._run.side_effect=run
        with self.assertRaises(DeviceError):device.screenshot()
        device._run.assert_any_call('shell','settings','put','system','screen_off_timeout','30000')
        self.assertIsNone(device._display_settings)

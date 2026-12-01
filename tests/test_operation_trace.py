import unittest
from unittest.mock import Mock

from slg_agent.device import DemoDevice
from slg_agent.errors import DeviceError
from slg_agent.platform import SynchronizedDevice


class OperationTraceTests(unittest.TestCase):
    def setUp(self):
        self.inner = Mock(wraps=DemoDevice())
        self.device = SynchronizedDevice(self.inner)

    def test_tap_and_swipe_keep_actual_coordinates_until_next_input(self):
        frame = self.device.screenshot()
        self.device.tap(20, 30)
        tap = self.device.latest_input
        self.assertEqual((tap['type'], tap['x'], tap['y']), ('tap', 20, 30))
        self.assertEqual((tap['width'], tap['height']), (frame.width, frame.height))
        self.device.screenshot()
        self.assertIs(self.device.latest_input, tap)
        self.device.swipe(10, 20, 100, 200, 450)
        swipe = self.device.latest_input
        self.assertEqual((swipe['type'], swipe['x'], swipe['y'], swipe['x2'], swipe['y2']),
                         ('swipe', 10, 20, 100, 200))
        self.assertGreater(swipe['sequence'], tap['sequence'])
        self.assertEqual(tap['type'], 'tap')
        self.device.back()
        self.assertEqual(self.device.latest_input['type'], 'back')

    def test_first_input_captures_dimensions_and_failed_input_keeps_trace(self):
        self.device.tap(20, 30)
        self.inner.screenshot.assert_called_once()
        previous = self.device.latest_input
        self.inner.tap.side_effect = DeviceError('input failed')
        with self.assertRaises(DeviceError):
            self.device.tap(50, 60)
        self.assertIs(self.device.latest_input, previous)

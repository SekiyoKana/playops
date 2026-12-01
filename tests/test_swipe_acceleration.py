import tempfile
import threading
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from slg_agent.autonomous import AutonomousAgent, validate_decision
from slg_agent.device import ADBDevice, DemoDevice
from slg_agent.device_link import LanDevice
from slg_agent.emulator import AndroidEmulatorDevice
from slg_agent.errors import ConfigError, DeviceError, UnsupportedAction
from slg_agent.gestures import swipe_progress
from slg_agent.platform import SynchronizedDevice
from slg_agent.config import load_adapter
from slg_agent.runner import Runner
from slg_agent.store import Store
from slg_agent.vision import Vision
from tests.test_screen_memory import frame
from tests.test_assistant_updates import options


class SwipeAccelerationTests(unittest.TestCase):
    def test_adapter_swipe_preserves_acceleration_through_runner(self):
        root = Path(__file__).resolve().parents[1]
        adapter = load_adapter(root/'src/slg_agent/adapters/demo_slg.json')
        first_task = adapter.tasks[0]
        original = first_task.steps[0]
        swipe = replace(original, action='swipe', target=None, expect='daily', risk='navigation',
                        data=dict(path=[.5,.8,.5,.1], duration_ms=350, acceleration=1))
        task = replace(first_task, steps=(swipe,), final='daily')
        adapter = replace(adapter, tasks=(task,))
        class NavigatingDemo(DemoDevice):
            def swipe(self, *args, **kwargs):
                super().swipe(*args, **kwargs)
                self.state['screen'] = 'daily'
        with tempfile.TemporaryDirectory() as folder:
            device = NavigatingDemo()
            device.state['screen'] = 'city'
            store = Store(Path(folder)/'state.sqlite3')
            try:
                result = Runner(adapter, device, Vision(adapter, demo=True), store, 'test-account',
                                Path(folder)/'artifacts', emit=lambda _: None).run()
            finally:
                store.close()
            self.assertEqual(result[0]['status'], 'complete')
            self.assertEqual(device.actions[-1][-2:], (350, 1.0))

    def test_model_protocol_validates_finite_acceleration_and_preserves_it(self):
        action = dict(type='swipe', risk='navigation', label='上划最近任务卡片', confidence=.99,
                      path=[.5,.8,.5,.1], duration_ms=350, acceleration=1)
        self.assertEqual(validate_decision({'action': action}, ['navigation'])['acceleration'], 1)
        for value in (True, float('nan'), float('inf'), -1.1, 1.1, '1', None):
            with self.subTest(value=value), self.assertRaises(ConfigError):
                validate_decision({'action': dict(action, acceleration=value)}, ['navigation'])

    def test_execution_and_trace_forward_acceleration(self):
        inner = Mock()
        inner.screenshot.return_value = frame()
        device = SynchronizedDevice(inner)
        with tempfile.TemporaryDirectory() as folder:
            agent = AutonomousAgent(device, folder, '滑动', options(), threading.Event(), model=Mock())
            agent._execute(dict(type='swipe', path=[.5,.8,.5,.1], duration_ms=350, acceleration=.8), frame())
        inner.swipe.assert_called_once_with(50, 159, 50, 20, 350, acceleration=.8)
        self.assertEqual(device.latest_input['acceleration'], .8)
        self.assertEqual(device.latest_input['duration_ms'], 350)

    def test_adb_acceleration_uses_fixed_app_command_and_checks_acknowledgment(self):
        device = object.__new__(ADBDevice)
        device._run = Mock(return_value=b'Broadcast completed: data="PLAYOPS_GESTURE_OK"')
        device.swipe(100, 900, 100, 100, 350, acceleration=1)
        args = device._run.call_args.args
        self.assertEqual(args[:3], ('shell', 'am', 'broadcast'))
        self.assertIn('com.playops.link/.GestureReceiver', args)
        self.assertEqual(args[-3:], ('--ef', 'acceleration', '1.0'))
        device._run.return_value = b'Broadcast completed: result=0'
        with self.assertRaises(UnsupportedAction):
            device.swipe(100, 900, 100, 100, 350, acceleration=1)
        device._run.return_value = b'PLAYOPS_GESTURE_FAILED'
        with self.assertRaises(DeviceError):
            device.swipe(100, 900, 100, 100, 350, acceleration=1)

    def test_adb_linear_swipe_keeps_existing_command(self):
        device = object.__new__(ADBDevice)
        device._run = Mock()
        device.swipe(1, 2, 3, 4, 450)
        device._run.assert_called_once_with('shell', 'input', 'swipe', '1', '2', '3', '4', '450')

    def test_lan_requires_capability_and_does_not_silently_ignore_acceleration(self):
        linked = Mock(record={'capabilities': ['gesture']})
        device = LanDevice(linked)
        with self.assertRaises(UnsupportedAction):
            device.swipe(1, 2, 3, 4, 450, acceleration=1)
        linked.request.assert_not_called()
        linked.record['capabilities'].append('swipe_acceleration')
        device.swipe(1, 2, 3, 4, 450, acceleration=1)
        linked.request.assert_called_once_with('swipe', timeout=10, x1=1, y1=2, x2=3, y2=4, duration=450, acceleration=1.0)

    def test_emulator_injects_accelerating_motion_and_releases_pointer(self):
        device = object.__new__(AndroidEmulatorDevice)
        clock, samples = [0.0], []
        device._touch = lambda x, y, pressure: samples.append((clock[0], x, y, pressure))
        with patch('slg_agent.emulator.time.monotonic', side_effect=lambda: clock[0]), \
             patch('slg_agent.emulator.time.sleep', side_effect=lambda seconds: clock.__setitem__(0, clock[0]+seconds)):
            device.swipe(0, 0, 1000, 0, 480, acceleration=1)
        self.assertEqual(samples[0][1:], (0, 0, 1))
        self.assertEqual(samples[-1][1:], (1000, 0, 0))
        self.assertAlmostEqual(samples[-1][0], .48)
        self.assertGreater(samples[-2][1]-samples[-3][1], 10*(samples[1][1]-samples[0][1]))

    def test_progress_is_monotonic_and_bounded_for_both_directions(self):
        for acceleration in (-1, -.5, 0, .5, 1):
            progress = [swipe_progress(index/100, acceleration) for index in range(101)]
            self.assertEqual(progress[0], 0)
            self.assertEqual(progress[-1], 1)
            self.assertEqual(progress, sorted(progress))

    def test_demo_preserves_acceleration_in_action_record(self):
        device = DemoDevice()
        device.swipe(1, 2, 3, 4, 450, acceleration=.5)
        self.assertEqual(device.actions[-1], ('swipe', 1, 2, 3, 4, 450, .5))

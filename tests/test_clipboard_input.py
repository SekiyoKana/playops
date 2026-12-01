"""Guest clipboard paste tests. All input values are synthetic."""
import threading
import unittest
import xml.etree.ElementTree as ET
from types import SimpleNamespace
from unittest.mock import Mock, patch

from slg_agent.device import ADBDevice
from slg_agent.emulator import AndroidEmulatorDevice
from slg_agent.errors import DeviceError, UnsupportedAction


class ClipboardInputTests(unittest.TestCase):
    def setup_device(self, *, initial='', focused=True, password=False, lost_paste=False,
                     mismatch=False, delayed_clipboard=0, lost_copy=False, change_clipboard=False):
        state = dict(text=initial, clipboard='', sent=False, reads=0)
        adb = object.__new__(ADBDevice)

        def hierarchy():
            root = ET.Element('hierarchy')
            ET.SubElement(root, 'node', {
                'package': 'com.playops.clipboardprobe', 'resource-id': 'probe:id/input',
                'class': 'android.widget.EditText', 'focused': str(focused).lower(),
                'password': str(password).lower(), 'text': state['text'], 'bounds': '[0,0][100,100]',
            })
            return root

        def shell(*args):
            if args[:3] != ('shell', 'input', 'keyevent'):
                raise AssertionError('Unexpected input mechanism')
            if args[3] == '279':
                state['sent'] = True
                if not mismatch:
                    state['text'] += state['clipboard']
                if change_clipboard:
                    state['clipboard'] = '用户另行复制的测试内容'
                if lost_paste:
                    raise DeviceError('lost acknowledgement '+state['text'])
            elif args[3] == '67':
                state['text'] = state['text'][:-len(args[3:])]
            return b''

        adb._input_hierarchy = Mock(side_effect=hierarchy)
        adb._run = Mock(side_effect=shell)
        emulator = object.__new__(AndroidEmulatorDevice)
        emulator._device = Mock(return_value=adb)

        def rpc(name, request, response, **kwargs):
            if name == 'setClipboard':
                state['clipboard'] = kwargs['text']
                if lost_copy and kwargs['text']:
                    raise DeviceError('lost clipboard acknowledgement '+kwargs['text'])
                return SimpleNamespace()
            self.assertEqual(name, 'getClipboard')
            state['reads'] += 1
            if state['reads'] <= delayed_clipboard:
                return SimpleNamespace(text='')
            return SimpleNamespace(text=state['clipboard'])

        emulator._rpc = Mock(side_effect=rpc)
        return emulator, adb, state

    def test_chinese_name_phone_code_and_identity_all_use_clipboard_paste(self):
        for value, kind in [('测试·用户', 'real_name'), ('测试 用户', 'real_name'),
                            ('00000000000000000X', 'identity_number'), ('00000000000', None), ('0123', None)]:
            with self.subTest(kind=kind, value=value), patch('slg_agent.emulator.time.sleep'):
                emulator, adb, state = self.setup_device()
                emulator.input_text(value, input_kind=kind)
                self.assertEqual(state['text'], value)
                self.assertEqual(state['clipboard'], '')
                self.assertEqual(sum(c.args == ('shell', 'input', 'keyevent', '279') for c in adb._run.call_args_list), 1)
                emulator._rpc.assert_any_call('setClipboard', 'ClipData', 'Empty', text=value)
                self.assertTrue(all(value not in c.args for c in adb._run.call_args_list))

    def test_existing_text_is_replaced_and_matching_value_is_not_pasted_again(self):
        emulator, adb, state = self.setup_device(initial='旧内容')
        with patch('slg_agent.emulator.time.sleep'):
            emulator.input_text('测试用户', input_kind='real_name')
        self.assertEqual(state['text'], '测试用户')
        adb._run.assert_any_call('shell', 'input', 'keyevent', '67', '67', '67')
        emulator._rpc.reset_mock()
        adb._run.reset_mock()
        emulator.input_text('测试用户', input_kind='real_name')
        emulator._rpc.assert_not_called()
        adb._run.assert_not_called()

    def test_formatted_phone_is_not_pasted_again(self):
        emulator, adb, _ = self.setup_device(initial='000 0000 0000')
        emulator.input_text('00000000000')
        emulator._rpc.assert_not_called()
        adb._run.assert_not_called()

    def test_unfocused_password_and_invalid_values_never_touch_clipboard(self):
        for settings in (dict(focused=False), dict(password=True)):
            emulator, adb, _ = self.setup_device(**settings)
            with self.assertRaises(UnsupportedAction):
                emulator.input_text('测试用户', input_kind='real_name')
            emulator._rpc.assert_not_called()
            adb._run.assert_not_called()
        for value, kind in [('测试用户', None), ('secret', 'password'), ('0'*17, 'identity_number')]:
            emulator, adb, _ = self.setup_device()
            with self.assertRaises(UnsupportedAction):
                emulator.input_text(value, input_kind=kind)
            emulator._rpc.assert_not_called()
            adb._run.assert_not_called()

    def test_focus_change_after_clipboard_sync_does_not_send_paste(self):
        emulator, adb, state = self.setup_device()
        original = adb._input_hierarchy.side_effect
        def hierarchy():
            root = original()
            if state['clipboard']:
                next(root.iter('node')).set('focused', 'false')
            return root
        adb._input_hierarchy.side_effect = hierarchy
        with patch('slg_agent.emulator.time.sleep'), self.assertRaises(UnsupportedAction):
            emulator.input_text('测试用户', input_kind='real_name')
        adb._run.assert_not_called()
        self.assertEqual(state['clipboard'], '')

    def test_delayed_clipboard_and_lost_copy_acknowledgement_are_verified(self):
        for settings in (dict(delayed_clipboard=2), dict(lost_copy=True)):
            emulator, adb, state = self.setup_device(**settings)
            with patch('slg_agent.emulator.time.sleep'):
                emulator.input_text('测试用户', input_kind='real_name')
            self.assertEqual(state['text'], '测试用户')
            self.assertEqual(sum(c.kwargs.get('text') == '测试用户' for c in emulator._rpc.call_args_list), 1)
            self.assertEqual(adb._run.call_count, 1)

    def test_unconfirmed_clipboard_does_not_delete_or_paste(self):
        emulator, adb, _ = self.setup_device(initial='旧内容', delayed_clipboard=99)
        with patch('slg_agent.emulator.time.sleep'), self.assertRaises(UnsupportedAction):
            emulator.input_text('测试用户', input_kind='real_name')
        adb._run.assert_not_called()

    def test_lost_paste_response_is_read_back_without_duplicate_paste(self):
        emulator, adb, state = self.setup_device(lost_paste=True)
        with patch('slg_agent.emulator.time.sleep'):
            emulator.input_text('测试用户', input_kind='real_name')
        self.assertEqual(state['text'], '测试用户')
        self.assertEqual(adb._run.call_count, 1)
        self.assertEqual(state['clipboard'], '')

    def test_mismatch_remains_uncertain_without_replay_and_cleans_clipboard(self):
        emulator, adb, state = self.setup_device(mismatch=True)
        with patch('slg_agent.emulator.time.sleep'), self.assertRaises(DeviceError) as caught:
            emulator.input_text('测试用户', input_kind='real_name')
        self.assertNotIsInstance(caught.exception, UnsupportedAction)
        self.assertNotIn('测试用户', str(caught.exception))
        self.assertEqual(adb._run.call_count, 1)
        self.assertEqual(state['clipboard'], '')

    def test_external_clipboard_change_is_preserved(self):
        emulator, _, state = self.setup_device(change_clipboard=True)
        with patch('slg_agent.emulator.time.sleep'):
            emulator.input_text('测试用户', input_kind='real_name')
        self.assertEqual(state['text'], '测试用户')
        self.assertEqual(state['clipboard'], '用户另行复制的测试内容')
        self.assertFalse(any(c.kwargs.get('text') == '' for c in emulator._rpc.call_args_list))

    def test_clipboard_errors_do_not_echo_original_values(self):
        emulator, _, _ = self.setup_device()
        emulator._rpc.side_effect = DeviceError('测试用户')
        with patch('slg_agent.emulator.time.sleep'), self.assertLogs('slg_agent.emulator', level='WARNING') as logs:
            with self.assertRaises(UnsupportedAction) as caught:
                emulator.input_text('测试用户', input_kind='real_name')
        self.assertNotIn('测试用户', str(caught.exception))
        self.assertNotIn('测试用户', '\n'.join(logs.output))


if __name__ == '__main__':
    unittest.main()

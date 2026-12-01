import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from slg_agent.emulator import AndroidEmulatorDevice
from slg_agent.errors import DeviceError


class EmulatorReconnectTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.avds = self.root / 'avds'
        self.running = self.root / 'running'
        self.avds.mkdir()
        self.running.mkdir()
        self.binary = self.root / 'emulator'
        self.binary.touch()
        self.device = AndroidEmulatorDevice('test', '/adb', emulator=str(self.binary),
                                            avd_home=self.avds, reuse_running=True)
        self.device._running_folders = Mock(return_value=[self.running])
        self.metadata = self.running / 'pid_12345.ini'
        self.write_metadata()

    def write_metadata(self, **changes):
        info = {'avd.id': 'test', 'avd.dir': str(self.avds / 'test.avd'),
                'port.serial': '5556', 'port.adb': '5557', 'grpc.port': '54438',
                'grpc.token': 'test-token', 'cmdline': 'emulator -avd test -no-window'}
        info.update(changes)
        self.metadata.write_text('\n'.join(f'{key} = {value}' for key, value in info.items()))

    def test_discovery_in_android_home_fallback(self):
        fallback = self.root / '.android/avd/running'
        fallback.mkdir(parents=True)
        self.metadata.rename(fallback / self.metadata.name)
        del self.device._running_folders
        with patch('slg_agent.emulator.Path.home', return_value=self.root), \
             patch.object(self.device, '_pid_alive', return_value=True):
            self.assertEqual(self.device._running_instance(),
                             {'pid': 12345, 'serial': 'emulator-5556', 'grpc_port': 54438})

    def test_discovery_matches_avd_directory_and_live_process(self):
        with patch.object(self.device, '_pid_alive', return_value=True):
            self.assertEqual(self.device._running_instance(),
                             {'pid': 12345, 'serial': 'emulator-5556', 'grpc_port': 54438})
            self.write_metadata(**{'avd.dir': str(self.root / 'other' / 'test.avd')})
            self.assertIsNone(self.device._running_instance())
            self.write_metadata(**{'avd.id': 'another-avd'})
            self.assertIsNone(self.device._running_instance())
            self.write_metadata(**{'cmdline': 'emulator -avd test -read-only'})
            self.assertIsNone(self.device._running_instance())
        self.write_metadata()
        with patch.object(self.device, '_pid_alive', return_value=False):
            self.assertIsNone(self.device._running_instance())

    def test_existing_vm_is_reused_without_spawning_and_reconnect_is_idempotent(self):
        adb = Mock()
        adb._run.side_effect = [b'test\nOK\n', b'1\n']
        def connect(deadline):
            self.device.grpc_channel = Mock()
        with patch.object(self.device, '_pid_alive', return_value=True), \
             patch('slg_agent.emulator.ADBDevice', return_value=adb), \
             patch.object(self.device, '_connect_grpc', side_effect=connect) as grpc, \
             patch('slg_agent.emulator.subprocess.Popen') as spawn:
            self.device.start()
            self.device.start()
            self.assertTrue(self.device.reconnect_running())
            self.assertEqual(self.device.serial, 'emulator-5556')
            self.assertEqual(self.device.grpc_port, 54438)
            self.assertIs(self.device.adb_device, adb)
            self.assertIsNone(self.device.process)
            grpc.assert_called_once()
            spawn.assert_not_called()

    def test_unavailable_vm_never_falls_back_to_duplicate_or_read_only_start(self):
        for name, boot in [(b'another-avd\nOK\n', b'1'), (b'test\nOK\n', b'0')]:
            with self.subTest(name=name, boot=boot):
                adb = Mock()
                adb._run.side_effect = [name, boot]
                with patch.object(self.device, '_pid_alive', return_value=True), \
                     patch('slg_agent.emulator.ADBDevice', return_value=adb), \
                     patch('slg_agent.emulator.subprocess.Popen') as spawn:
                    with self.assertRaises(DeviceError):
                        self.device.start()
                    self.device.close()
                    spawn.assert_not_called()
                    self.assertIsNone(self.device._attached_instance)
                    self.assertFalse(any(call.args == ('emu', 'kill') for call in adb._run.call_args_list))

    def test_incomplete_live_metadata_blocks_duplicate_start(self):
        for changes in [{'grpc.token': ''}, {'grpc.port': 'invalid'}, {'port.serial': '5557'}]:
            with self.subTest(changes=changes):
                self.write_metadata(**changes)
                with patch.object(self.device, '_pid_alive', return_value=True), \
                     patch('slg_agent.emulator.subprocess.Popen') as spawn:
                    with self.assertRaises(DeviceError):
                        self.device.start()
                    spawn.assert_not_called()

    def test_control_connection_failure_preserves_existing_process(self):
        adb = Mock()
        adb._run.side_effect = [b'test\nOK\n', b'1\n']
        with patch.object(self.device, '_pid_alive', return_value=True), \
             patch('slg_agent.emulator.ADBDevice', return_value=adb), \
             patch.object(self.device, '_connect_grpc', side_effect=DeviceError('连接失败')), \
             patch('slg_agent.emulator.subprocess.Popen') as spawn:
            with self.assertRaisesRegex(DeviceError, '连接失败'):
                self.device.start()
            self.device.close()
            spawn.assert_not_called()
            self.assertFalse(any(call.args == ('emu', 'kill') for call in adb._run.call_args_list))

    def test_lost_control_channel_reconnects_without_stopping_or_spawning(self):
        adb = Mock()
        adb._run.side_effect = [b'test\nOK\n', b'1\n']
        def connect(deadline):
            self.device.grpc_channel = Mock()
        with patch.object(self.device, '_pid_alive', return_value=True), \
             patch('slg_agent.emulator.ADBDevice', return_value=adb), \
             patch.object(self.device, '_connect_grpc', side_effect=connect) as grpc, \
             patch('slg_agent.emulator.subprocess.Popen') as spawn:
            self.device.start()
            self.device.grpc_channel.close()
            self.device.grpc_channel = None
            self.device.start()
            self.assertEqual(grpc.call_count, 2)
            self.assertTrue(self.device.is_running())
            spawn.assert_not_called()
            self.assertFalse(any(call.args == ('emu', 'kill') for call in adb._run.call_args_list))

    def test_power_off_closes_only_the_reconnected_vm(self):
        alive = True
        adb = Mock()
        def command(*args):
            nonlocal alive
            if args == ('emu', 'avd', 'name'):
                return b'test\nOK\n'
            if args == ('emu', 'kill'):
                alive = False
                return b'OK\n'
            return b'1\n'
        adb._run.side_effect = command
        def connect(deadline):
            self.device.grpc_channel = Mock()
        with patch.object(self.device, '_pid_alive', side_effect=lambda pid: alive), \
             patch('slg_agent.emulator.ADBDevice', return_value=adb) as constructor, \
             patch.object(self.device, '_connect_grpc', side_effect=connect), \
             patch('slg_agent.emulator.subprocess.Popen') as spawn:
            self.device.start()
            channel = self.device.grpc_channel
            self.device.close()
            constructor.assert_called_once_with('emulator-5556', '/adb', timeout=3)
            adb._run.assert_any_call('emu', 'kill')
            channel.close.assert_called_once()
            self.assertIsNone(self.device._attached_instance)
            self.assertIsNone(self.device.adb_device)
            spawn.assert_not_called()

    def test_changed_process_identity_is_not_shut_down(self):
        adb = Mock()
        adb._run.side_effect = [b'test\nOK\n', b'1\n']
        def connect(deadline):
            self.device.grpc_channel = Mock()
        with patch.object(self.device, '_pid_alive', return_value=True), \
             patch('slg_agent.emulator.ADBDevice', return_value=adb), \
             patch.object(self.device, '_connect_grpc', side_effect=connect):
            self.device.start()
            self.write_metadata(**{'grpc.port': '54440'})
            with self.assertRaisesRegex(DeviceError, '进程身份已变化'):
                self.device.close()
            self.assertFalse(any(call.args == ('emu', 'kill') for call in adb._run.call_args_list))

    def test_no_process_and_explicit_read_only_keep_original_spawn_behavior(self):
        for read_only in (False, True):
            with self.subTest(read_only=read_only):
                self.device.read_only = read_only
                self.device._attached_instance = None
                process = Mock()
                process.poll.return_value = None
                adb = Mock()
                adb._run.return_value = b'1\n'
                with patch.object(self.device, '_pid_alive', return_value=False), \
                     patch('slg_agent.emulator._run', return_value=b'test\n'), \
                     patch('slg_agent.emulator.ADBDevice', return_value=adb), \
                     patch.object(self.device, '_connect_grpc'), \
                     patch('slg_agent.emulator.subprocess.Popen', return_value=process) as spawn:
                    self.device.start()
                    self.assertEqual('-read-only' in spawn.call_args.args[0], read_only)
                    self.device.close()
                    process.terminate.assert_called_once()


if __name__ == '__main__':
    unittest.main()

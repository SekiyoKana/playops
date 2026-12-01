import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from slg_agent.device import DemoDevice
from slg_agent.errors import DeviceError, TaskError
from slg_agent.platform import Platform, Session

ROOT=Path(__file__).resolve().parents[1]


class ConfirmationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.platform=Platform(ROOT,Path(self.temp.name))
        self.device=Mock(wraps=DemoDevice())
        self.device.identity='adb:fixture'
        self.device.serial='fixture'
        self.device.adb='/adb'
        self.session=Session(self.platform,dict(id='test',mode='adb',serial='fixture',name='test',account='test',adapter_id='android_manual'),self.platform.adapters['android_manual'],self.device)
        self.platform.sessions['test']=self.session

    def tearDown(self):
        self.platform.close()
        self.temp.cleanup()

    def test_install_wait_keeps_frame_status_and_input_available(self):
        complete=threading.Event()
        checked=threading.Event()
        outcome=[]
        class Process:
            returncode=None
            def poll(self):
                if complete.is_set():self.returncode=0
                return self.returncode
        process=Process()
        def spawn(args,stdout,**kwargs):
            self.assertEqual(args,['/adb','-s','fixture','install','--no-streaming','-r','/tmp/test.apk'])
            stdout.write(b'Success\n');stdout.flush()
            return process
        def probe(*args):
            checked.set()
            return b'mResumedActivity: com.vivo.packageinstaller/.InstallActivity'
        def install():
            try:outcome.append(self.platform.install_apk('test',Path('/tmp/test.apk')))
            except Exception as exc:outcome.append(exc)
        with patch('slg_agent.platform.subprocess.Popen',side_effect=spawn),patch('slg_agent.platform.ADBDevice') as adb:
            adb.return_value._run.side_effect=probe
            worker=threading.Thread(target=install)
            worker.start()
            try:
                self.assertTrue(checked.wait(2))
                end=time.monotonic()+2
                while time.monotonic()<end:
                    if self.session.public()['apk_install']['status']=='waiting_confirmation':break
                    time.sleep(.01)
                self.assertEqual(self.session.public()['apk_install']['status'],'waiting_confirmation')
                self.assertTrue(self.session.installing)
                self.assertTrue(self.session.device.lock.acquire(timeout=.5))
                self.session.device.lock.release()
                self.assertGreater(self.session.device.screenshot().width,0)
                self.platform.input_simulator('test','tap',20,30)
                self.device.tap.assert_called_with(20,30)
                with self.assertRaises(TaskError):self.session.start(['test'])
                with self.assertRaises(TaskError):self.platform.install_apk('test',Path('/tmp/duplicate.apk'))
            finally:
                complete.set();worker.join(3)
        self.assertEqual(outcome,[{'status':'installed'}])
        self.assertFalse(self.session.installing)
        self.assertEqual(self.session.public()['apk_install']['status'],'installed')

    def test_cancelled_install_is_failure_and_releases_state(self):
        def spawn(args,stdout,**kwargs):
            stdout.write(b'Failure [INSTALL_FAILED_USER_RESTRICTED: Install canceled by user]\n');stdout.flush()
            process=Mock();process.poll.return_value=1;process.returncode=1
            return process
        with patch('slg_agent.platform.subprocess.Popen',side_effect=spawn):
            with self.assertRaisesRegex(DeviceError,'INSTALL_FAILED_USER_RESTRICTED'):
                self.platform.install_apk('test',Path('/tmp/test.apk'))
        self.assertFalse(self.session.installing)
        self.assertEqual(self.session.apk_install['status'],'failed')

    def test_exit_zero_without_success_not_reported_installed(self):
        process=Mock();process.poll.return_value=0;process.returncode=0
        with patch('slg_agent.platform.subprocess.Popen',return_value=process):
            with self.assertRaises(DeviceError):self.platform.install_apk('test',Path('/tmp/test.apk'))
        self.assertFalse(self.session.installing)

import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from fastapi.testclient import TestClient

from slg_agent.agent_memory import AgentMemory, agent_identity
from slg_agent.autonomous import AutonomousAgent
from slg_agent.device import DemoDevice
from slg_agent.device_link import LanDevice, LinkedDevice
from slg_agent.errors import DeviceError, UnsupportedAction, is_unknown_command
from slg_agent.platform import SynchronizedDevice, Session
from slg_agent.web import create_app
from tests.test_assistant_updates import options, finished
from tests.test_screen_memory import frame


class CommandRejectionTests(unittest.TestCase):
    def test_only_explicit_rejection_is_classified_as_not_executed(self):
        for message in ('未知命令：home', '未知命令: home', 'Unknown command: home', "未知命令：'home'"):
            self.assertTrue(is_unknown_command(message,'home'))
        for message in ('App 设备响应超时（home）','设备已断开','之前出现未知命令：home，但此次超时',
                        '未知命令：back','home 执行结果未知'):
            self.assertFalse(is_unknown_command(message,'home'))

    def test_transport_preserves_explicit_rejection_type_and_not_timeouts(self):
        for message,error in [('未知命令：home',UnsupportedAction),('App 设备响应超时（home）',DeviceError)]:
            server=Mock()
            linked=LinkedDevice(server,{'id':'phone-123','capabilities':['home']})
            linked.connection=Mock()
            server.next_id.return_value=1
            def send(device,payload):
                device.resolve({'id':payload['id'],'ok':False,'error':message})
            server.send.side_effect=send
            with self.assertRaises(error) as caught:
                linked.request('home')
            if error is DeviceError:
                self.assertNotIsInstance(caught.exception,UnsupportedAction)

    def test_synchronized_device_exposes_current_capabilities(self):
        inner=SimpleNamespace(identity='lan:test',capabilities={'home','back'})
        device=SynchronizedDevice(inner)
        self.assertEqual(device.capabilities,{'home','back'})
        inner.capabilities={'back'}
        self.assertEqual(device.capabilities,{'back'})
        self.assertIsNone(getattr(SynchronizedDevice(DemoDevice()),'capabilities',None))

    def test_no_home_capability_keeps_back_available_in_other_app(self):
        model=Mock()
        model.complete.side_effect=[dict(screen='其他应用',screen_context='other',
            action=dict(type='back',label='返回上一页',risk='navigation')),finished()]
        device=Mock(screenshot=Mock(return_value=frame()))
        with tempfile.TemporaryDirectory() as folder:
            stop=threading.Event()
            with patch.object(stop,'wait',return_value=False):
                result=AutonomousAgent(device,folder,'返回游戏',
                    options(device_capabilities=['screenshot','gesture','back']),stop,model=model).run()
        self.assertEqual(result['status'],'completed')
        device.home.assert_not_called()
        device.back.assert_called_once()

    def test_rejected_home_is_not_uncertain_and_is_not_sent_again(self):
        linked=Mock(record={'capabilities':['home','back']})
        device=LanDevice(linked)
        source=frame()
        def request(action,**kwargs):
            if action=='home':
                raise DeviceError('未知命令: home')
            if action=='nodes':
                return {'nodes':[]}
            return {}
        linked.request.side_effect=request
        device.screenshot=Mock(return_value=source)
        model=Mock()
        home=dict(screen='其他应用',screen_context='other',action=dict(type='home',label='回桌面',risk='navigation'))
        model.complete.side_effect=[home,home,finished()]
        with tempfile.TemporaryDirectory() as folder:
            stop=threading.Event()
            with patch.object(stop,'wait',return_value=False):
                result=AutonomousAgent(device,folder,'返回游戏',options(device_capabilities=['home','back']),
                                       stop,model=model).run()
            with AgentMemory(folder) as memory:
                self.assertEqual(memory.unresolved(),[])
                self.assertTrue(any(row['outcome']=='failed' for row in memory.recent()))
        self.assertEqual(result['status'],'completed')
        self.assertEqual(sum(call.args[0]=='home' for call in linked.request.call_args_list),1)
        self.assertIn('不支持 home',model.complete.call_args_list[1].args[0])


class LegacyCommandRepairTests(unittest.TestCase):
    def test_resume_refreshes_device_capabilities_instead_of_using_saved_snapshot(self):
        root=Path(__file__).resolve().parents[1]
        for current,saved in [({'home','back'},{'back'}),({'back'},{'home','back'})]:
            with self.subTest(current=current),tempfile.TemporaryDirectory() as folder:
                app=create_app(root,Path(folder))
                platform=app.state.platform
                device=DemoDevice()
                device.capabilities=current
                config=dict(id='phone',mode='lan',serial='phone-device',name='设备',account='test',adapter_id='android_manual')
                platform.sessions['phone']=Session(platform,config,platform.adapters['android_manual'],device)
                aid=agent_identity('android','test','com.test.game')
                with AgentMemory(platform.agents_directory/aid) as memory:
                    memory.set_profile(dict(id=aid,platform='android',account='test',package='com.test.game',session_id='phone'))
                    run=memory.start_run('继续目标',options(device_capabilities=sorted(saved)))
                    memory.finish(run,'paused','用户暂停')
                model=Mock()
                model.complete.return_value=finished()
                with TestClient(app) as client,patch.object(platform,'agent_model_client',return_value=model):
                    headers={'X-Playops-Token':client.get('/api/bootstrap').json()['token']}
                    response=client.post('/api/sessions/phone/agent/start',headers=headers,json={'resume':True})
                    self.assertEqual(response.status_code,200,response.text)
                    self.assertEqual(response.json()['agent']['settings']['device_capabilities'],sorted(current))
                    platform.sessions['phone'].worker.join(3)
                    self.assertFalse(platform.sessions['phone'].running)

    def test_legacy_unknown_home_is_repaired_with_audit_log(self):
        with tempfile.TemporaryDirectory() as folder:
            with AgentMemory(folder) as memory:
                run=memory.start_run('继续原目标',options())
                step=memory.record_step(run,'其他应用','返回桌面',{'type':'home'},'uncertain','','',[],'未知命令：home')
                memory.finish(run,'attention','设备操作结果未确认','未知命令：home')
            with AgentMemory(folder) as memory:
                self.assertEqual(memory.unresolved(),[])
                row=memory.question(step)
                self.assertEqual(row['outcome'],'not_applied')
                self.assertIn('未知命令：home',row['note'])
                self.assertEqual(memory.get_run(run)['status'],'interrupted')
                self.assertEqual(memory.resumable_run()['id'],run)
                resolution=memory.db.execute('SELECT * FROM step_resolutions WHERE step_id=?',(step,)).fetchone()
                self.assertEqual(resolution['reviewer'],'system/compatibility')
                self.assertEqual(resolution['outcome'],'not_applied')
            with AgentMemory(folder) as memory:
                self.assertEqual(memory.db.execute('SELECT COUNT(*) FROM step_resolutions').fetchone()[0],1)

    def test_timeout_pending_and_active_run_still_require_verification(self):
        for status,outcome,note in [('attention','uncertain','App 设备响应超时（home）'),
                                   ('attention','pending','未知命令：home'),
                                   ('running','uncertain','未知命令：home'),
                                   ('attention','uncertain','未知命令：back')]:
            with self.subTest(status=status,outcome=outcome,note=note),tempfile.TemporaryDirectory() as folder:
                with AgentMemory(folder) as memory:
                    run=memory.start_run('目标',options())
                    memory.record_step(run,'页面','观察',{'type':'home'},outcome,'','',[],note)
                    if status!='running':
                        memory.finish(run,status,'未确认',note)
                with AgentMemory(folder) as memory:
                    self.assertEqual(len(memory.unresolved()),1)
                    self.assertEqual(memory.get_run(run)['status'],status)

    def test_repair_does_not_mark_a_newer_completed_goal_unfinished(self):
        with tempfile.TemporaryDirectory() as folder:
            with AgentMemory(folder) as memory:
                original=memory.start_run('目标',options())
                memory.record_step(original,'页面','观察',{'type':'home'},'uncertain','','',[],'未知命令：home')
                memory.finish(original,'attention','未确认','未知命令：home')
                newer=memory.start_run('目标',options(),original)
                memory.finish(newer,'completed','完成')
            with AgentMemory(folder) as memory:
                self.assertEqual(memory.goal_state(newer)['status'],'completed')
                self.assertIsNone(memory.resumable_run())

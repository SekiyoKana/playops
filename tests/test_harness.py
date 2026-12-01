import io
import json
import random
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from PIL import Image
from slg_agent.agent_harness import INSPECTION_PROMPT, WaitingGuard
from slg_agent.agent_memory import AgentMemory
from slg_agent.autonomous import AutonomousAgent
from slg_agent.device import Frame
from slg_agent.emulator import AndroidEmulatorDevice
from tests.test_assistant_updates import options, finished
from tests.test_screen_memory import frame


def wait():
    return dict(screen='提示框',screen_context='target_game',observation='提示仍在',
                action=dict(type='wait',label='等待提示消失',risk='navigation',duration_ms=100))


class WaitingGuardTests(unittest.TestCase):
    def test_wait_and_timer_share_limit_and_labels_do_not_reset_it(self):
        guard=WaitingGuard()
        self.assertIsNone(guard.reject_wait(wait()))
        self.assertIsNone(guard.reject_wait(dict(skill='timer',seconds=30,reason='下载')))
        self.assertTrue(guard.inspect_due)
        guard.inspect(dict(kind='unknown',message='未知'))
        self.assertIsNone(guard.reject_wait(wait()))
        self.assertIsNotNone(guard.reject_wait(dict(skill='timer',seconds=10,reason='继续观察')))
        self.assertEqual(guard.wait_rounds,4)

    def test_interactive_dialog_prevents_wait_despite_background_progress(self):
        guard=WaitingGuard()
        guard.reject_wait(wait());guard.reject_wait(wait())
        guard.inspect(dict(kind='interactive_dialog',message='Tips',progress=70,
                           buttons=[dict(label='Continue',box=[.1,.2,.3,.4])]))
        self.assertIsNotNone(guard.reject_wait(wait()))
        self.assertFalse(guard.made_progress)

    def test_only_observed_numeric_loading_progress_resets_wait_counter(self):
        guard=WaitingGuard()
        for _ in range(2):guard.reject_wait(wait())
        guard.inspect(dict(kind='loading',message='下载 10%',progress=10))
        for _ in range(2):guard.reject_wait(wait())
        guard.inspect(dict(kind='loading',message='下载 20%',progress=20))
        self.assertEqual(guard.wait_rounds,0)
        self.assertTrue(guard.made_progress)
        self.assertIsNone(guard.reject_wait(wait()))

    def test_invalid_coordinates_and_non_finite_progress_are_discarded(self):
        guard=WaitingGuard()
        result=guard.inspect(dict(kind='interactive_dialog',message='提示',progress=float('nan'),buttons=[
            dict(label='bad',box=[100,200,300,400]),dict(label='bad',box=[0,0,True,1]),
            dict(label='OK',box=[.1,.2,.3,.4])]))
        self.assertIsNone(result['progress'])
        self.assertEqual([b['label'] for b in result['buttons']],['OK'])


class HarnessLoopTests(unittest.TestCase):
    def run_loop(self, responses, **kwargs):
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup)
        device=Mock(screenshot=Mock(return_value=frame()))
        model=Mock();model.complete.side_effect=responses
        stop=threading.Event()
        opts=options(goal_mode=True);opts.update(kwargs)
        with patch.object(stop,'wait',return_value=False):
            agent=AutonomousAgent(device,folder.name,'推进目标',opts,stop,model=model)
            result=agent.run()
        return result,model,device,folder.name

    def test_independent_inspection_can_redirect_waiting_to_visible_button(self):
        inspect=dict(kind='interactive_dialog',message='点击继续',buttons=[dict(label='Continue',box=[.1,.2,.3,.4])])
        tap=dict(screen='提示框',screen_context='target_game',
                 action=dict(type='tap',label='Continue',risk='navigation',confidence=.99,box=[.1,.2,.3,.4]))
        result,model,device,folder=self.run_loop([wait(),wait(),inspect,tap,finished()])
        self.assertEqual(result['status'],'completed')
        device.tap.assert_called_once_with(20,60)
        self.assertEqual(model.complete.call_args_list[2].args[0],INSPECTION_PROMPT)
        request=json.loads(model.complete.call_args_list[3].args[1])
        self.assertEqual(request['stagnation_context']['inspection']['kind'],'interactive_dialog')
        self.assertEqual(request['stagnation_context']['inspection']['buttons'][0]['label'],'Continue')
        with AgentMemory(folder) as memory:
            self.assertIn('harness_inspection',[s['outcome'] for s in memory.recent()])

    def test_blocked_mobile_character_prerequisite_is_not_clicked_automatically(self):
        inspect=dict(kind='blocked',message='Please create your character on the mobile version first before logging in.',
                     buttons=[dict(label='Change Account',box=[.2,.6,.8,.7]),dict(label='Quit',box=[.2,.7,.8,.8])])
        result,model,device,_=self.run_loop([wait(),wait(),inspect],plugins=['mobile_use'])
        self.assertEqual(result['status'],'stopped')
        self.assertEqual(model.complete.call_count,3)
        device.tap.assert_not_called()
        self.assertIn('前置条件',result['reason'])

    def test_background_animation_does_not_allow_unbounded_waiting(self):
        counts={'decisions':0,'inspections':0,'frames':0}
        def complete(system,*args):
            if system==INSPECTION_PROMPT:
                counts['inspections']+=1
                return dict(kind='unknown',message='没有可验证的进度')
            counts['decisions']+=1
            return wait()
        def screenshot():
            counts['frames']+=1
            image=Image.frombytes('RGB',(32,64),random.Random(counts['frames']).randbytes(32*64*3))
            out=io.BytesIO();image.save(out,'PNG')
            return Frame(out.getvalue(),32,64)
        with tempfile.TemporaryDirectory() as folder:
            model=Mock();model.complete.side_effect=complete
            device=Mock(screenshot=Mock(side_effect=screenshot))
            stop=threading.Event()
            with patch.object(stop,'wait',return_value=False):
                result=AutonomousAgent(device,folder,'推进目标',options(goal_mode=True,max_model_calls=30),
                                       stop,model=model).run()
            self.assertEqual(result['status'],'failed')
            self.assertLessEqual(counts['decisions'],8)
            self.assertGreater(counts['inspections'],0)
            self.assertIn('停滞检查',result['reason'])
            with AgentMemory(folder) as memory:
                self.assertIsNotNone(memory.resumable_run())

    def test_first_home_does_not_override_every_later_decision(self):
        initial=dict(screen='其他应用',screen_context='other',action=dict(type='tap',label='其他按钮',
            risk='navigation',confidence=.99,box=[.1,.2,.3,.4]))
        back=dict(screen='其他应用',screen_context='other',action=dict(type='back',label='返回',risk='navigation'))
        result,_,device,_=self.run_loop([initial,back,finished()])
        self.assertEqual(result['status'],'completed')
        device.home.assert_called_once()
        device.back.assert_called_once()
        device.tap.assert_not_called()


class ConversationContinuityTests(unittest.TestCase):
    def test_new_goal_inherits_previous_failure_context_without_replaying_actions(self):
        for inherit in (True,False):
            with self.subTest(inherit=inherit),tempfile.TemporaryDirectory() as folder:
                with AgentMemory(folder) as memory:
                    old=memory.start_run('尝试 Google 入口',options())
                    memory.record_step(old,'登录选择','点击 Google 没有变化',dict(type='tap',label='Google',box=[.1,.2,.3,.4]),
                                       'no_visible_change','','',[])
                    memory.finish(old,'failed','入口未响应')
                model=Mock();model.complete.return_value=finished()
                device=Mock(screenshot=Mock(return_value=frame()))
                AutonomousAgent(device,folder,'改查其他入口',options(goal_mode=True,inherit_context=inherit),
                                threading.Event(),model=model).run()
                payload=json.loads(model.complete.call_args.args[1])
                self.assertEqual(payload['goal'],'改查其他入口')
                self.assertEqual(payload['working_memory'],[])
                self.assertEqual('conversation_history' in payload,inherit)
                if inherit:
                    self.assertEqual(payload['conversation_history'][0]['goal'],'尝试 Google 入口')
                    self.assertEqual(payload['conversation_history'][0]['steps'][0]['outcome'],'no_visible_change')
                device.tap.assert_not_called()

    def test_clearing_history_excludes_old_goals_from_new_context(self):
        with tempfile.TemporaryDirectory() as folder,AgentMemory(folder) as memory:
            old=memory.start_run('旧目标',options())
            step=memory.record_step(old,'页面','旧记录',{},'observation','','',[])
            memory.propose('经验','保留来源',step)
            memory.finish(old,'failed','未完成')
            memory.clear_history()
            new=memory.start_run('新目标',options())
            self.assertEqual(memory.conversation_context(new),[])

    def test_emulator_home_uses_android_key_namespace(self):
        device=object.__new__(AndroidEmulatorDevice)
        transport=Mock()
        device._device=Mock(return_value=transport)
        device._rpc=Mock()
        device.home()
        transport.home.assert_called_once()
        device._rpc.assert_not_called()

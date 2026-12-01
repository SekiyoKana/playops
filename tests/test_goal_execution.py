import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from slg_agent.agent_memory import AgentMemory, agent_identity
from slg_agent.autonomous import AutonomousAgent
from slg_agent.device import DemoDevice
from slg_agent.errors import TaskCancelled, VisionError
from slg_agent.model_retry import retry_model_request
from slg_agent.web import create_app
from tests.test_assistant_updates import options, finished
from tests.test_screen_memory import frame

ROOT = Path(__file__).resolve().parents[1]


class GoalMemoryTests(unittest.TestCase):
    def test_resume_reuses_goal_and_preserves_history_after_new_steps(self):
        with tempfile.TemporaryDirectory() as folder, AgentMemory(folder) as memory:
            opts=options(goal_mode=True)
            first=memory.start_run('完成三项任务', opts)
            one=memory.record_step(first,'任务一','已完成任务一',{},'screen_changed','','',[])
            memory.update_goal_progress(first, dict(completed=['任务一'],remaining=['任务二','任务三'],summary='任务一已确认完成'))
            memory.finish(first,'failed','请求失败','网络异常')
            second=memory.start_run('完成三项任务', opts, first)
            two=memory.record_step(second,'任务二','任务二处理中',{},'observation','','',[])
            state=memory.goal_state(second)
            self.assertEqual(state['id'],first)
            self.assertEqual(state['progress']['completed'],['任务一'])
            self.assertEqual([r['id'] for r in memory.goal_context(second)],[one,two])
            messages=memory.conversation()
            self.assertEqual(sum(m['kind']=='run' for m in messages),1)
            self.assertEqual(sum(m['kind']=='resume' for m in messages),1)
            memory.finish(second,'completed','全部完成')
            self.assertIsNone(memory.resumable_run())
            self.assertEqual(memory.goal_state(first)['status'],'completed')

    def test_only_unfinished_device_goals_are_resumable(self):
        with tempfile.TemporaryDirectory() as folder, AgentMemory(folder) as memory:
            first=memory.start_run('未完成目标',options())
            memory.finish(first,'paused','用户暂停')
            complete=memory.start_run('已完成目标',options())
            memory.finish(complete,'completed','已完成')
            observe=memory.start_run('观察',options(dry_run=True))
            memory.finish(observe,'completed','仅观察')
            manual=memory.start_run('规划',dict(manual=True,skill='plan_tasks'))
            memory.finish(manual,'completed','规划结束')
            self.assertEqual(memory.resumable_run()['id'],first)
            memory.clear_history()
            self.assertIsNone(memory.resumable_run())
            self.assertEqual(memory.db.execute('SELECT COUNT(*) FROM goals').fetchone()[0],0)

    def test_progress_and_resume_survive_database_reopen(self):
        with tempfile.TemporaryDirectory() as folder:
            with AgentMemory(folder) as memory:
                run=memory.start_run('过关',options())
                memory.update_goal_progress(run,dict(completed=['第一关'],remaining=['第二关'],summary='第二关待完成'))
                memory.finish(run,'failed','模型调用中断')
            with AgentMemory(folder) as memory:
                resumed=memory.resumable_run()
                self.assertEqual(resumed['id'],run)
                self.assertEqual(memory.goal_state(run)['progress']['remaining'],['第二关'])


class GoalLoopTests(unittest.TestCase):
    def run_agent(self, responses, **updates):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        stop,model,events=threading.Event(),Mock(),[]
        model.complete.side_effect=responses
        device=Mock(screenshot=Mock(return_value=frame()))
        opts=options(goal_mode=True)
        opts.update(updates)
        with patch.object(stop,'wait',return_value=False):
            agent=AutonomousAgent(device,folder.name,'完成目标',opts,stop,model=model,emit=events.append)
            result=agent.run()
        return result,model,device,events,folder.name

    def test_normal_stop_goes_to_watchdog_before_exiting(self):
        result,model,device,events,folder=self.run_agent([
            dict(screen='游戏',stop=True,reason='暂时未找到下一步'),finished()])
        self.assertEqual(result['status'],'completed')
        self.assertEqual(model.complete.call_count,2)
        second=json.loads(model.complete.call_args_list[1].args[1])
        self.assertEqual(second['execution_mode'],'goal')
        self.assertIn('watchdog_correction',second)
        self.assertTrue(any(event.get('watchdog_active') for event in events))
        device.tap.assert_not_called()

    def test_segment_budget_keeps_same_goal_running(self):
        result,model,device,events,folder=self.run_agent([
            dict(screen='页面',action=dict(type='back',risk='navigation',label='返回上一页')),
            finished()],max_actions=1,max_model_calls=1)
        self.assertEqual(result['status'],'completed')
        self.assertEqual(device.back.call_count,1)
        self.assertTrue(any(event.get('goal_segment')==1 for event in events))
        with AgentMemory(folder) as memory:
            self.assertEqual(memory.stats()['runs'],1)
            self.assertEqual(memory.goal_state(result['id'])['status'],'completed')

    def test_manual_verification_still_stops_without_replanning(self):
        result,model,*_=self.run_agent([dict(screen='登录页',screen_context='blocked',stop=True,reason='需要人工登录')])
        self.assertEqual(result['status'],'stopped')
        self.assertEqual(model.complete.call_count,1)

    def test_incomplete_progress_cannot_be_marked_done(self):
        result,model,*_=self.run_agent([
            dict(screen='页面',done=True,goal_progress=dict(completed=['第一项'],remaining=['第二项'])),
            finished(goal_progress=dict(completed=['第一项','第二项'],remaining=[]))])
        self.assertEqual(result['status'],'completed')
        self.assertEqual(model.complete.call_count,2)
        self.assertIn('watchdog_correction',json.loads(model.complete.call_args_list[1].args[1]))

    def test_api_failure_retries_and_does_not_replay_device_input(self):
        result,model,device,events,_=self.run_agent([
            VisionError('连接失败'),VisionError('HTTP 503'),
            dict(screen='页面',action=dict(type='back',risk='navigation',label='返回')),finished()])
        self.assertEqual(result['status'],'completed')
        self.assertEqual(model.complete.call_count,4)
        self.assertEqual(device.back.call_count,1)
        self.assertEqual([event['api_retry'] for event in events if event.get('api_retry')],[1,2])
        self.assertFalse(any(event.get('status')=='failed' for event in events))

    def test_five_retries_exhaustion_keeps_goal_unfinished(self):
        result,model,device,events,folder=self.run_agent([VisionError('连接失败')]*6)
        self.assertEqual(model.complete.call_count,6)
        self.assertEqual(result['status'],'failed')
        self.assertIn('重试 5 次',result['error'])
        self.assertEqual([event['api_retry'] for event in events if event.get('api_retry')],[1,2,3,4,5])
        device.tap.assert_not_called()
        device.back.assert_not_called()
        with AgentMemory(folder) as memory:
            self.assertEqual(memory.resumable_run()['id'],result['id'])
            self.assertEqual(memory.goal_state(result['id'])['status'],'failed')

    def test_free_exploration_retries_ten_times(self):
        result,model,device,events,folder=self.run_agent([VisionError('连接失败')]*11, mode='explore')
        self.assertEqual(model.complete.call_count,11)
        self.assertEqual(result['status'],'failed')
        self.assertIn('重试 10 次',result['error'])
        retries=[event['api_retry'] for event in events if event.get('api_retry')]
        self.assertEqual(retries,list(range(1,11)))
        self.assertTrue(all(event.get('api_retry_max')==10 for event in events if event.get('api_retry')))
        device.tap.assert_not_called()
        device.back.assert_not_called()

    def test_pause_interrupts_retry_wait_and_prevents_more_requests(self):
        stop=threading.Event()
        request=Mock(side_effect=VisionError('网络异常'))
        def wait(seconds):
            stop.set()
            return True
        with patch.object(stop,'wait',side_effect=wait),self.assertRaises(TaskCancelled):
            retry_model_request(request,stop,Mock())
        self.assertEqual(request.call_count,1)


class ResumeAPITests(unittest.TestCase):
    def test_resume_ignores_composer_text_and_restores_progress_without_user_message(self):
        with tempfile.TemporaryDirectory() as folder:
            app=create_app(ROOT,Path(folder))
            platform=app.state.platform
            aid=agent_identity('demo','demo-workbench','demo.slg')
            with AgentMemory(platform.agents_directory/aid) as memory:
                memory.set_profile(dict(id=aid,platform='demo',account='demo-workbench',package='demo.slg',
                                        name='演示',session_id='demo',game_name='演示'))
                run=memory.start_run('完成第一项和第二项',options())
                memory.record_step(run,'第一项','第一项已确认完成',{},'screen_changed','','',[])
                memory.update_goal_progress(run,dict(completed=['第一项'],remaining=['第二项']))
                memory.finish(run,'failed','API 连接中断','网络异常')
            model=Mock()
            model.complete.return_value=finished(goal_progress=dict(completed=['第一项','第二项'],remaining=[]))
            def factory(device,directory,goal,settings,stop,**kwargs):
                kwargs.update(model=model,demo=False)
                return AutonomousAgent(device,directory,goal,settings,stop,**kwargs)
            with TestClient(app) as client,patch('slg_agent.platform.AutonomousAgent',side_effect=factory):
                headers={'X-Playops-Token':client.get('/api/bootstrap').json()['token']}
                response=client.post('/api/sessions/demo/agent/start',headers=headers,
                                     json=dict(resume=True,goal='输入框中的其他内容'))
                self.assertEqual(response.status_code,200,response.text)
                self.assertEqual(response.json()['agent']['goal'],'完成第一项和第二项')
                platform.sessions['demo'].worker.join(3)
                self.assertFalse(platform.sessions['demo'].running)
                prompt=json.loads(model.complete.call_args.args[1])
                self.assertEqual(prompt['goal_state']['id'],run)
                self.assertEqual(prompt['goal_state']['progress']['remaining'],['第二项'])
                self.assertEqual(prompt['resume_context']['reason'],'API 连接中断')
                self.assertEqual(prompt['working_memory'][0]['observation'],'第一项已确认完成')
                chat=client.get(f'/api/agents/{aid}/conversation').json()
                self.assertEqual(sum(m['kind']=='run' for m in chat['messages']),1)
                self.assertEqual(sum(m['kind']=='resume' for m in chat['messages']),1)
                self.assertIsNone(chat['resumable_run'])
                response=client.post('/api/sessions/demo/agent/start',headers=headers,json=dict(resume=True))
                self.assertEqual(response.status_code,400)
                self.assertIn('可继续',response.json()['error'])

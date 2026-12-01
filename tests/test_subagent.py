import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from slg_agent.agent_memory import AgentMemory
from slg_agent.assistant_plugins import DEFAULT_PLUGIN_IDS, build_system_prompt, load_plugins, plugin_catalog
from slg_agent.autonomous import AutonomousAgent, ACTION_TYPES
from slg_agent.errors import ConfigError, VisionError, DeviceError
from slg_agent.subagent import validate_subtask, verified_result, VERIFICATION_PROMPT, SUBAGENT_PROMPT
from slg_agent.web import create_app
from tests.test_assistant_updates import options
from tests.test_screen_memory import frame

ROOT=Path(__file__).resolve().parents[1]
CRITERION='装备列表可见'


def delegate(**updates):
    result=dict(skill='delegate_subtask',goal='进入装备页面',success_criteria=[CRITERION],
                allowed_actions=['back','tap','swipe'],max_actions=4,max_model_calls=6,minutes=1)
    result.update(updates)
    return result


def done(**updates):
    result=dict(screen='装备页面',screen_context='target_game',done=True,reason='装备列表可见')
    result.update(updates)
    return result


def stop():
    return dict(screen='登录页',screen_context='blocked',stop=True,reason='登录验证需要人工处理')


def verdict(passed=True):
    return dict(passed=passed,checks=[dict(criterion=CRITERION,passed=passed,evidence='当前截图显示装备列表')],summary='已看到装备列表' if passed else '未看到装备列表')


def back():
    return dict(screen='子任务页面',screen_context='target_game',action=dict(type='back',label='子任务返回',risk='navigation'))


class SubagentContractTests(unittest.TestCase):
    def test_optional_plugin_and_prompt_are_registered(self):
        self.assertIn('subagent',[p['id'] for p in plugin_catalog()])
        self.assertNotIn('subagent',DEFAULT_PLUGIN_IDS)
        self.assertNotIn('delegate_subtask',build_system_prompt(load_plugins(['mobile_use']),{}))
        self.assertIn('delegate_subtask',build_system_prompt(load_plugins(['subagent']),{}))

    def test_contract_rejects_escalation_and_invalid_limits(self):
        clean=validate_subtask(delegate(),{'navigation'},ACTION_TYPES)
        self.assertEqual(clean['success_criteria'],[CRITERION])
        for fields in (dict(allowed_risks=['combat']),dict(allowed_actions=['launch']),dict(max_actions=True),
                       dict(max_model_calls=1),dict(minutes=float('nan')),dict(success_criteria=[]),
                       dict(action={'type':'back'}),dict(stop=True)):
            with self.subTest(fields=fields),self.assertRaises(ConfigError):
                validate_subtask(delegate(**fields),{'navigation'},ACTION_TYPES)

    def test_acceptance_requires_every_condition_and_evidence(self):
        self.assertTrue(verified_result(verdict(),[CRITERION]))
        for result in (dict(passed=True),dict(passed=True,checks=[]),verdict(False),
                       dict(passed=True,checks=[dict(criterion=CRITERION,passed=True,evidence='')]),
                       dict(passed=True,checks=[dict(criterion='其他条件',passed=True,evidence='yes')])):
            self.assertFalse(verified_result(result,[CRITERION]))


class SubagentLoopTests(unittest.TestCase):
    def run_loop(self,responses,**updates):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        model,device,stop_event,events=Mock(),Mock(screenshot=Mock(return_value=frame())),threading.Event(),[]
        model.complete.side_effect=responses
        opts=options(goal_mode=True,plugins=['mobile_use','memory','subagent'])
        opts.update(updates)
        agent=AutonomousAgent(device,temp.name,'完成主线',opts,stop_event,model=model,emit=events.append)
        with patch.object(stop_event,'wait',return_value=False):result=agent.run()
        return result,model,device,agent,events,temp.name

    def test_child_context_is_isolated_and_main_goal_is_verified_separately(self):
        request=delegate(goal_progress=dict(completed=['主线部分'],remaining=['主线剩余']))
        result,model,device,agent,events,folder=self.run_loop([
            request,back(),done(goal_progress=dict(completed=['子目标'],remaining=[])),verdict(),
            done(goal_progress=dict(completed=['主线部分','主线剩余'],remaining=[]))])
        self.assertEqual(result['status'],'completed')
        self.assertEqual(model.complete.call_count,5)
        device.back.assert_called_once()
        child=json.loads(model.complete.call_args_list[1].args[1])
        self.assertEqual(child['role'],'subagent')
        self.assertEqual(child['goal_state']['objective'],'进入装备页面')
        self.assertEqual(child['working_memory'],[])
        self.assertNotIn('delegate_subtask',[s['name'] for s in child['skills']])
        self.assertEqual(model.complete.call_args_list[3].args[0],VERIFICATION_PROMPT)
        parent=json.loads(model.complete.call_args_list[-1].args[1])
        self.assertEqual(parent['goal_state']['progress']['remaining'],['主线剩余'])
        self.assertEqual(parent['subtask_results'][0]['status'],'completed')
        self.assertFalse(any(s['screen']=='子任务页面' for s in parent['working_memory']))
        self.assertTrue(all(e['run_id']==result['id'] for e in events if 'run_id' in e))
        with AgentMemory(folder) as memory:
            task=memory.subtasks()[0]
            self.assertEqual(task['status'],'completed')
            self.assertEqual(task['result']['usage']['model_calls'],3)
            self.assertEqual(task['result']['usage']['actions'],1)
            self.assertTrue((Path(folder)/task['result']['verification_path']).is_file())
            self.assertEqual(memory.latest_run()['id'],result['id'])
            self.assertEqual(memory.goal_state(result['id'])['status'],'completed')
            messages=memory.conversation()
            self.assertEqual(sum(m['kind']=='run' for m in messages),1)
            self.assertEqual(sum(m['kind']=='subtask' for m in messages),1)
            self.assertTrue(any(m.get('actor')=='subagent' for m in messages))

    def test_failed_acceptance_is_returned_without_completing_main_goal(self):
        result,model,device,agent,events,folder=self.run_loop([delegate(),done(),verdict(False),stop()])
        self.assertEqual(result['status'],'stopped')
        with AgentMemory(folder) as memory:
            self.assertEqual(memory.subtasks()[0]['status'],'failed')
            self.assertNotEqual(memory.goal_state(result['id'])['status'],'completed')
            parent_steps=memory.recent(20,result['id'])
            returned=next(s for s in parent_steps if s['action'].get('skill')=='delegate_subtask')
            self.assertNotEqual(returned['outcome'],'confirmed')

    def test_child_previews_forward_their_source_frame_and_clear_it(self):
        regions=[dict(source='yolo',label='按钮',bounds=[10,20,30,40],box=[.1,.1,.3,.2],clickable=None)]
        with patch.object(AutonomousAgent,'_candidate_regions',return_value=regions):
            result,model,device,agent,events,folder=self.run_loop([delegate(),back(),done(),verdict(),done()])
        self.assertEqual(result['status'],'completed')
        previews=[event for event in events if event.get('subtask') and event.get('candidate_regions')]
        self.assertTrue(previews)
        self.assertTrue(all(event.get('region_frame',{}).get('id') for event in previews))
        clears=[event for event in events if event.get('subtask') and event.get('candidate_regions')==[]]
        self.assertTrue(clears)
        self.assertTrue(all(event.get('region_frame','missing') is None for event in clears))

    def test_child_budget_is_hard_bounded_and_acceptance_is_not_faked(self):
        result,model,device,agent,events,folder=self.run_loop([delegate(max_model_calls=2),back(),stop()])
        self.assertEqual(model.complete.call_count,3)
        self.assertFalse(any(c.args[0]==VERIFICATION_PROMPT for c in model.complete.call_args_list))
        with AgentMemory(folder) as memory:
            task=memory.subtasks()[0]
            self.assertEqual(task['status'],'failed')
            self.assertLessEqual(task['result']['usage']['model_calls'],2)

    def test_recursive_request_does_not_create_another_child(self):
        result,model,device,agent,events,folder=self.run_loop([delegate(),delegate(),done(),verdict(),done()])
        self.assertEqual(result['status'],'completed')
        with AgentMemory(folder) as memory:self.assertEqual(len(memory.subtasks()),1)
        device.tap.assert_not_called()

    def test_request_cannot_expand_parent_permissions(self):
        result,model,device,agent,events,folder=self.run_loop([delegate(allowed_risks=['combat']),stop()])
        self.assertEqual(result['status'],'stopped')
        with AgentMemory(folder) as memory:self.assertEqual(memory.subtasks(),[])
        device.tap.assert_not_called()

    def test_child_cannot_expand_its_own_risk_scope(self):
        action=dict(screen='页面',action=dict(type='tap',label='战斗',risk='combat',confidence=1,box=[.1,.2,.3,.4]))
        result,model,device,agent,events,folder=self.run_loop([delegate(),action,stop()],plugins=['mobile_use','user_select','subagent'])
        self.assertEqual(result['status'],'stopped')
        self.assertEqual(agent.settings['allowed_risks'],['navigation'])
        device.tap.assert_not_called()
        with AgentMemory(folder) as memory:
            self.assertEqual(memory.subtasks()[0]['status'],'failed')
            self.assertFalse(any(s['action'].get('type')=='question' for s in memory.recent(30)))

    def test_child_cannot_use_action_outside_contract(self):
        tap=dict(screen='页面',action=dict(type='tap',label='点击',risk='navigation',confidence=1,box=[.1,.2,.3,.4]))
        result,model,device,agent,events,folder=self.run_loop([delegate(allowed_actions=['back']),tap,done(),verdict(),done()])
        self.assertEqual(result['status'],'completed')
        device.tap.assert_not_called()

    def test_model_retries_are_not_nested(self):
        with self.assertLogs('slg_agent.autonomous',level='ERROR'):
            result,model,device,agent,events,folder=self.run_loop([delegate()]+[VisionError('连接失败')]*6)
        self.assertEqual(result['status'],'failed')
        self.assertEqual(model.complete.call_count,7)
        with AgentMemory(folder) as memory:
            self.assertEqual(memory.subtasks()[0]['status'],'failed')
            self.assertEqual(memory.resumable_run()['id'],result['id'])

    def test_disabled_plugin_does_not_dispatch(self):
        result,model,device,agent,events,folder=self.run_loop([delegate(),stop()],plugins=['mobile_use'])
        self.assertEqual(result['status'],'stopped')
        with AgentMemory(folder) as memory:self.assertEqual(memory.subtasks(),[])
        first=json.loads(model.complete.call_args_list[0].args[1])
        self.assertNotIn('delegate_subtask',[s['name'] for s in first['skills']])

    def test_login_prerequisite_returns_waiting_user_without_acceptance(self):
        result,model,device,agent,events,folder=self.run_loop([delegate(),stop()])
        self.assertEqual(result['status'],'paused')
        self.assertEqual(model.complete.call_count,2)
        with AgentMemory(folder) as memory:
            self.assertEqual(memory.subtasks()[0]['status'],'waiting_user')
            self.assertEqual(memory.goal_state(result['id'])['status'],'paused')

    def test_unknown_device_result_stops_main_and_preserves_verification_requirement(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        model=Mock();model.complete.side_effect=[delegate(),back()]
        device=Mock(screenshot=Mock(return_value=frame()))
        device.back.side_effect=DeviceError('设备连接中断，执行结果未知')
        with self.assertLogs('slg_agent.autonomous',level='ERROR'):
            result=AutonomousAgent(device,temp.name,'主线',options(goal_mode=True,plugins=['mobile_use','subagent']),
                                   threading.Event(),model=model).run()
        self.assertEqual(result['status'],'attention')
        self.assertEqual(model.complete.call_count,2)
        with AgentMemory(temp.name) as memory:
            self.assertEqual(len(memory.unresolved()),1)
            self.assertEqual(memory.subtasks()[0]['status'],'attention')

    def test_delegation_does_not_enable_disabled_device_plugin(self):
        result,model,device,agent,events,folder=self.run_loop([
            delegate(allowed_actions=[]),done(),verdict(),done()],plugins=['subagent'])
        self.assertEqual(result['status'],'completed')
        request=json.loads(model.complete.call_args_list[1].args[1])
        self.assertNotIn('mobile_use',request['plugins'])
        device.tap.assert_not_called();device.back.assert_not_called()

    def test_child_without_text_permission_does_not_collect_phone(self):
        phone=dict(skill='ask_user',prompt='请提供手机号',fields=[dict(id='phone',type='text',label='手机号')])
        result,model,device,agent,events,folder=self.run_loop([
            delegate(allowed_actions=['back']),phone,stop()],plugins=['mobile_use','user_select','subagent'])
        self.assertEqual(result['status'],'stopped')
        with AgentMemory(folder) as memory:
            self.assertFalse(any(row['action'].get('type')=='question' for row in memory.recent(30)))
            self.assertEqual(memory.subtasks()[0]['status'],'failed')


class SubagentControlTests(unittest.TestCase):
    def test_old_child_question_does_not_block_resumed_main(self):
        with tempfile.TemporaryDirectory() as folder,AgentMemory(folder) as memory:
            parent=memory.start_run('主线',options())
            child=memory.start_run('子任务',dict(options(),manual=True,is_subagent=True),parent)
            question=memory.record_step(child,'问题','请选择',dict(type='question',prompt='请选择',fields=[]),
                                        'waiting_input','','',[])
            memory.finish(parent,'paused','用户暂停')
            resumed=memory.start_run('主线',options(),parent)
            message=next(m for m in memory.conversation() if m.get('step_id')==question)
            self.assertFalse(message['active'])
            self.assertEqual(memory.latest_run()['id'],resumed)

    def test_pause_cancels_child_without_continuing_or_verifying(self):
        with tempfile.TemporaryDirectory() as folder:
            stop_event=threading.Event();model=Mock();device=Mock(screenshot=Mock(return_value=frame()))
            calls=[]
            def complete(system,prompt,*args):
                calls.append(system)
                if len(calls)==1:return delegate()
                stop_event.set();return back()
            model.complete.side_effect=complete
            agent=AutonomousAgent(device,folder,'主线',options(goal_mode=True,plugins=['mobile_use','subagent']),stop_event,model=model)
            result=agent.run()
            self.assertEqual(result['status'],'paused')
            self.assertEqual(len(calls),2)
            device.back.assert_not_called()
            with AgentMemory(folder) as memory:
                self.assertEqual(memory.subtasks()[0]['status'],'cancelled')
                self.assertEqual(memory.goal_state(result['id'])['status'],'paused')

    def test_user_message_returns_to_main_without_child_consuming_it(self):
        with tempfile.TemporaryDirectory() as folder:
            stop_event=threading.Event();model=Mock();device=Mock(screenshot=Mock(return_value=frame()))
            calls=[]
            agent=AutonomousAgent(device,folder,'主线',options(goal_mode=True,plugins=['mobile_use','subagent']),stop_event,model=model)
            def complete(system,prompt,*args):
                calls.append(json.loads(prompt))
                if len(calls)==1:return delegate()
                if len(calls)==2:
                    with AgentMemory(folder,initialize=False) as memory:memory.queue_message(agent.run_id,'改为观察当前状态','user-update')
                    return back()
                return done()
            model.complete.side_effect=complete
            with patch.object(stop_event,'wait',return_value=False):result=agent.run()
            self.assertEqual(result['status'],'completed')
            self.assertEqual(calls[-1]['user_updates'][0]['content'],'改为观察当前状态')
            self.assertEqual(len(calls),3)
            with AgentMemory(folder) as memory:
                self.assertEqual(memory.subtasks()[0]['status'],'interrupted')
                self.assertEqual(len(memory.applied_messages(result['id'])),1)

    def test_plugin_setting_is_persistent_and_api_exposes_task_records(self):
        with tempfile.TemporaryDirectory() as folder:
            app=create_app(ROOT,Path(folder))
            with TestClient(app) as client:
                headers={'X-Playops-Token':client.get('/api/bootstrap').json()['token']}
                response=client.put('/api/agent-plugins',headers=headers,json={'plugins':['mobile_use','subagent']})
                self.assertEqual(response.status_code,200,response.text)
                self.assertIn('subagent',[p['id'] for p in response.json()['plugins'] if p['enabled']])
                response=client.post('/api/sessions/demo/agent/start',headers=headers,json={'goal':'观察','dry_run':True})
                aid=response.json()['agent']['id'];app.state.platform.sessions['demo'].worker.join(3)
                self.assertEqual(client.get('/api/agents/'+aid).json()['subtasks'],[])
            from slg_agent.platform import Platform
            restarted=Platform(ROOT,Path(folder))
            try:self.assertIn('subagent',[p['id'] for p in restarted.agent_plugins() if p['enabled']])
            finally:restarted.close()

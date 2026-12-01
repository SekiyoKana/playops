import base64
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from slg_agent.agent_memory import AgentMemory, agent_identity
from slg_agent.autonomous import AutonomousAgent
from slg_agent.errors import TaskError
from slg_agent.web import create_app
from tests.test_assistant_updates import options, finished
from tests.test_screen_memory import frame

ROOT=Path(__file__).resolve().parents[1]


class MessageQueueTests(unittest.TestCase):
    def test_fifo_idempotence_resume_and_history(self):
        with tempfile.TemporaryDirectory() as folder,AgentMemory(folder) as memory:
            run=memory.start_run('初始目标',options())
            first=memory.queue_message(run,'第一条','message-one')
            second=memory.queue_message(run,'第二条','message-two')
            self.assertEqual(memory.queue_message(run,'第一条','message-one')['id'],first['id'])
            self.assertEqual(memory.consume_message(run)['id'],first['id'])
            memory.finish(run,'paused','暂停')
            resumed=memory.start_run('初始目标',options(),run)
            self.assertEqual(memory.consume_message(resumed)['id'],second['id'])
            self.assertFalse(memory.has_pending_messages(resumed))
            self.assertEqual([m['content'] for m in memory.applied_messages(resumed)],['第一条','第二条'])
            messages=memory.conversation()
            self.assertEqual(sum(m['kind']=='run' for m in messages),1)
            self.assertEqual(sum(m['kind']=='user_message' for m in messages),2)
            self.assertTrue(all(m['status']=='applied' for m in messages if m['kind']=='user_message'))
            memory.clear_history()
            self.assertEqual(memory.db.execute('SELECT COUNT(*) FROM user_messages').fetchone()[0],0)

    def test_closed_goal_and_other_goal_are_not_queued_or_consumed(self):
        with tempfile.TemporaryDirectory() as folder,AgentMemory(folder) as memory:
            first=memory.start_run('目标一',options())
            memory.queue_message(first,'补充','one')
            second=memory.start_run('目标二',options())
            self.assertIsNone(memory.consume_message(second))
            memory.finish(second,'completed','完成')
            with self.assertRaises(TaskError):memory.queue_message(second,'过期消息','two')
            self.assertTrue(memory.has_pending_messages(first))


class SteeringLoopTests(unittest.TestCase):
    def test_followup_is_delivered_after_current_step_in_same_run(self):
        for current_done in (False,True):
            with self.subTest(current_done=current_done),tempfile.TemporaryDirectory() as folder:
                entered,release,stop=threading.Event(),threading.Event(),threading.Event()
                device=Mock(screenshot=Mock(return_value=frame()))
                prompts=[]
                def complete(system,prompt,*args):
                    prompts.append(json.loads(prompt))
                    if len(prompts)==1:
                        entered.set();self.assertTrue(release.wait(3))
                        return finished() if current_done else dict(screen='页面',action=dict(type='back',label='返回',risk='navigation'))
                    return finished()
                model=Mock();model.complete.side_effect=complete
                agent=AutonomousAgent(device,folder,'初始目标',options(goal_mode=True),stop,model=model)
                results=[]
                with patch.object(stop,'wait',return_value=False):
                    thread=threading.Thread(target=lambda:results.append(agent.run()));thread.start()
                    self.assertTrue(entered.wait(3))
                    with AgentMemory(folder,initialize=False) as memory:memory.queue_message(agent.run_id,'接着检查设置','message-one')
                    release.set();thread.join(3)
                self.assertFalse(thread.is_alive())
                self.assertEqual(results[0]['status'],'completed')
                self.assertEqual(len(prompts),2)
                self.assertEqual(prompts[1]['user_updates'][0]['content'],'接着检查设置')
                self.assertEqual(device.back.call_count,0 if current_done else 1)
                with AgentMemory(folder) as memory:self.assertEqual(memory.stats()['runs'],1)

    def test_followup_replaces_waiting_question_without_granting_authorization(self):
        with tempfile.TemporaryDirectory() as folder:
            waiting,stop=threading.Event(),threading.Event()
            device=Mock(screenshot=Mock(return_value=frame()))
            model=Mock();model.complete.side_effect=[dict(screen='页面',action=dict(type='tap',label='战斗',risk='combat',confidence=1,box=[.1,.2,.3,.4])),finished()]
            def emit(event):
                if event.get('waiting'):waiting.set()
            agent=AutonomousAgent(device,folder,'当前目标',options(goal_mode=True,plugins=['mobile_use','user_select']),stop,model=model,emit=emit)
            results=[];thread=threading.Thread(target=lambda:results.append(agent.run()));thread.start()
            self.assertTrue(waiting.wait(3))
            with AgentMemory(folder,initialize=False) as memory:memory.queue_message(agent.run_id,'先不要战斗，观察界面','skip-combat')
            thread.join(3)
            self.assertFalse(thread.is_alive())
            self.assertEqual(results[0]['status'],'completed')
            self.assertEqual(agent.settings['allowed_risks'],['navigation'])
            device.tap.assert_not_called()
            with AgentMemory(folder) as memory:
                questions=[s for s in memory.recent() if s['action'].get('type')=='question']
                self.assertEqual(questions[0]['outcome'],'question_superseded')

    def test_followup_wakes_long_timer(self):
        with tempfile.TemporaryDirectory() as folder:
            waiting,stop,wake=threading.Event(),threading.Event(),threading.Event()
            model=Mock();model.complete.side_effect=[dict(skill='timer',seconds=600,reason='等待资源'),finished()]
            def emit(event):
                if event.get('timer'):waiting.set()
            agent=AutonomousAgent(Mock(screenshot=Mock(return_value=frame())),folder,'当前目标',options(goal_mode=True),
                                  stop,model=model,emit=emit,wake=wake)
            results=[];thread=threading.Thread(target=lambda:results.append(agent.run()));thread.start()
            self.assertTrue(waiting.wait(3))
            with AgentMemory(folder,initialize=False) as memory:memory.queue_message(agent.run_id,'不用继续等待，重新观察','wake-timer')
            wake.set();thread.join(3)
            self.assertFalse(thread.is_alive())
            self.assertEqual(results[0]['status'],'completed')
            self.assertEqual(model.complete.call_count,2)
            with AgentMemory(folder) as memory:
                timers=[s for s in memory.recent() if s['action'].get('type')=='timer']
                self.assertEqual(timers[0]['outcome'],'timer_superseded')


class SteeringAPITests(unittest.TestCase):
    def test_api_auth_queue_and_closed_goal(self):
        with tempfile.TemporaryDirectory() as folder:
            app=create_app(ROOT,Path(folder));platform=app.state.platform
            session=platform.sessions['demo'];aid=agent_identity('demo','demo-workbench','demo.slg')
            with AgentMemory(platform.agents_directory/aid) as memory:
                run=memory.start_run('当前目标',options())
            session.running=True;session.execution_mode='agent';session.agent_state={'id':aid,'run_id':run}
            with TestClient(app) as client:
                headers={'X-Playops-Token':client.get('/api/bootstrap').json()['token']}
                endpoint='/api/sessions/demo/agent/messages'
                payload=dict(message='补充指令',message_id='user-message-one')
                self.assertEqual(client.post(endpoint,json=payload).status_code,403)
                response=client.post(endpoint,headers=headers,json=payload)
                self.assertEqual(response.status_code,200,response.text)
                self.assertEqual(response.json()['status'],'pending')
                self.assertTrue(session.agent_wake.is_set())
                self.assertEqual(client.post(endpoint,headers=headers,json=payload).json(),response.json())
                with AgentMemory(platform.agents_directory/aid,initialize=False) as memory:
                    self.assertEqual(memory.db.execute('SELECT COUNT(*) FROM user_messages').fetchone()[0],1)
                upload = dict(message_id='with-screenshot', screenshot=base64.b64encode(frame().png).decode())
                self.assertEqual(client.post(endpoint, headers=headers, json=upload).status_code, 200)
                self.assertEqual(client.post(endpoint, headers=headers, json={**upload, 'screenshot': 'bad'}).status_code, 400)
                stored = client.get(f'/api/agents/{aid}/user-screenshots/message/with-screenshot')
                self.assertEqual(stored.headers['content-type'], 'image/png')
                with AgentMemory(platform.agents_directory / aid) as memory:
                    self.assertIsNone(memory.goal_screenshot(run))
                    memory.consume_message(run)
                    memory.consume_message(run)
                    self.assertEqual(memory.goal_screenshot(run), stored.content)
                session.running=False
                self.assertEqual(client.post(endpoint,headers=headers,json=dict(message='目标结束后')).status_code,409)

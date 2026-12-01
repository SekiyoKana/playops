import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from slg_agent.agent_memory import AgentMemory
from slg_agent.autonomous import AutonomousAgent, model_frame
from slg_agent.device import Frame
from slg_agent.image_hash import dhash
from slg_agent.platform import Platform
from slg_agent.web import create_app

ROOT = Path(__file__).resolve().parents[1]


def frame(alternate=False):
    image = Image.new('RGB', (100, 200), 'black')
    if alternate:
        ImageDraw.Draw(image).rectangle((0, 0, 49, 199), fill='white')
    out = io.BytesIO()
    image.save(out, 'PNG')
    return Frame(out.getvalue(), 100, 200)


def settings(enabled=True):
    return dict(package='com.test.game', game_name='游戏', minutes=1, max_actions=4, max_model_calls=4,
                allowed_risks=['navigation'], frame_settle_attempts=0,
                plugins=['mobile_use', 'memory', 'screen_memory'] if enabled else ['mobile_use', 'memory'])


class ScreenMemoryTests(unittest.TestCase):
    def run_transition(self, folder, target='设置窗口', context='target_game', enabled=True):
        with AgentMemory(folder) as memory:
            source_step=memory.db.execute('SELECT COALESCE(MAX(id),0)+1 FROM steps').fetchone()[0]
        source, target_frame = frame(), frame(True)
        device = Mock()
        device.screenshot.side_effect = lambda: target_frame if device.tap.called else source
        model = Mock()
        responses = iter([dict(screen='主城', screen_context='target_game',
            action=dict(type='tap', label='打开设置', risk='navigation', confidence=.95, box=[.1,.2,.3,.4])),
            dict(screen=target, screen_context=context, done=True, reason='完成',
                 knowledge=[dict(category='operation_guide',title='设置入口',body='主城设置入口打开设置窗口',source_step=source_step)])])
        model.complete.side_effect = lambda system,*args: {'usable':False} if '历史导航脚本步骤' in system else next(responses)
        agent = AutonomousAgent(device, folder, '打开设置', settings(enabled), threading.Event(), model=model)
        result = agent.run()
        self.assertEqual(result['status'], 'completed')
        return model

    def test_successful_transition_persists_images_coordinates_and_retrieves_next_run(self):
        with tempfile.TemporaryDirectory() as folder:
            self.run_transition(folder)
            with AgentMemory(folder) as memory:
                rows = memory.navigation_memories()
                self.assertEqual(len(rows), 1)
                row = rows[0]
                self.assertEqual(row['source_screen'], '主城')
                self.assertEqual(row['target_screen'], '设置窗口')
                self.assertAlmostEqual(row['point_x'], 20/99)
                self.assertAlmostEqual(row['point_y'], 60/199)
                self.assertTrue((Path(folder)/row['before_path']).is_file())
                self.assertTrue((Path(folder)/row['after_path']).is_file())
                self.assertEqual(memory.match_navigation(frame(True)), [])
                rotated = Frame(frame().png, 200, 100)
                self.assertEqual(memory.match_navigation(rotated), [])
                model = Mock()
                agent = AutonomousAgent(Mock(), folder, '打开设置', settings(), threading.Event(), model=model)
                agent.memory = memory
                agent._decision(frame(), [], [], 4, 4)
                payload = json.loads(model.complete.call_args.args[1])
                self.assertEqual(payload['screen_memory'][0]['target_screen'], '设置窗口')
                self.assertEqual(payload['screen_memory'][0]['point'], [20/99, 60/199])
                self.assertNotEqual(model.complete.call_args.args[2].png, model_frame(frame()).png)
                agent.plugin_ids = ['mobile_use']
                agent._decision(frame(), [], [], 4, 4)
                self.assertNotIn('screen_memory', json.loads(model.complete.call_args.args[1]))
                self.assertEqual(model.complete.call_args.args[2].png, model_frame(frame()).png)
            with tempfile.TemporaryDirectory() as other, AgentMemory(other) as memory:
                self.assertEqual(memory.match_navigation(frame()), [])

    def test_duplicate_targets_are_collapsed_and_deleted_memory_is_not_retrieved(self):
        with tempfile.TemporaryDirectory() as folder:
            self.run_transition(folder)
            self.run_transition(folder)
            with AgentMemory(folder) as memory:
                self.assertEqual(len(memory.navigation_memories()), 2)
                self.assertEqual(len(memory.match_navigation(frame())), 1)
                for row in memory.navigation_memories():
                    memory.delete_navigation(row['id'])
                self.assertEqual(memory.match_navigation(frame()), [])

    def test_same_page_other_app_and_disabled_plugin_do_not_record(self):
        for target, context, enabled in [('主城','target_game',True), ('设置','other',True), ('窗口','target_game',False)]:
            with self.subTest(target=target, context=context, enabled=enabled), tempfile.TemporaryDirectory() as folder:
                self.run_transition(folder, target, context, enabled)
                with AgentMemory(folder) as memory:
                    self.assertEqual(memory.navigation_memories(), [])


class PluginManagementTests(unittest.TestCase):
    def test_defaults_persist_and_apply_to_new_run_and_memory_api(self):
        with tempfile.TemporaryDirectory() as folder:
            app = create_app(ROOT, Path(folder))
            with TestClient(app) as client:
                headers = {'X-Playops-Token': client.get('/api/bootstrap').json()['token']}
                self.assertEqual(client.put('/api/agent-plugins',json={'plugins':[]}).status_code,403)
                response = client.put('/api/agent-plugins',headers=headers,json={'plugins':['screen_memory']})
                self.assertEqual(response.status_code,200,response.text)
                self.assertEqual([p['id'] for p in response.json()['plugins'] if p['enabled']], ['screen_memory'])
                self.assertTrue(all('instructions' in p for p in response.json()['plugins']))
                response = client.post('/api/sessions/demo/agent/start',headers=headers,json={'goal':'观察','dry_run':True})
                self.assertEqual(response.status_code,200,response.text)
                self.assertEqual(response.json()['agent']['settings']['plugins'], ['screen_memory'])
                app.state.platform.sessions['demo'].worker.join(3)
                aid = response.json()['agent']['id']
                self.assertEqual(client.get('/api/agents/'+aid).json()['navigation_memories'], [])
                with AgentMemory(app.state.platform.agents_directory/aid) as memory:
                    step=memory.record_step(memory.latest_run()['id'],'主城','入口',{},'screen_changed','','',[])
                    memory.record_navigation(step,'主城','设置窗口',dhash(frame().png),100,200,
                        dict(type='tap',label='打开设置',box=[.1,.2,.3,.4]),.2,.3,'','')
                    record=memory.navigation_memories()[0]['id']
                self.assertEqual(client.delete(f'/api/agents/{aid}/navigation/{record}').status_code,403)
                self.assertEqual(client.delete(f'/api/agents/{aid}/navigation/{record}',headers=headers).status_code,200)
                self.assertEqual(client.get('/api/agents/'+aid).json()['navigation_memories'], [])
                self.assertEqual(client.delete(f'/api/agents/{aid}/navigation/{record}',headers=headers).status_code,400)
                self.assertEqual(client.put('/api/agent-plugins',headers=headers,json={'plugins':['unknown']}).status_code,400)
            restored = Platform(ROOT,Path(folder))
            try:
                self.assertEqual([p['id'] for p in restored.agent_plugins() if p['enabled']], ['screen_memory'])
            finally:
                restored.close()

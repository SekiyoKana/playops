import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock

from fastapi.testclient import TestClient
from PIL import Image

from slg_agent.assistant_plugins import (DEFAULT_PLUGIN_IDS, build_system_prompt, load_plugins,
                                         plugin_catalog, resolve_plugin_ids)
from slg_agent.autonomous import AutonomousAgent, validate_decision
from slg_agent.device import DemoDevice, Frame
from slg_agent.errors import ConfigError
from slg_agent.web import create_app
from tests.test_autonomous import ROOT, settings


def frame():
    out = io.BytesIO()
    Image.new('RGB', (24, 24), 'black').save(out, 'PNG')
    return Frame(out.getvalue(), 24, 24)


class PluginLibraryTests(unittest.TestCase):
    def test_catalog_and_selection(self):
        ids = [item['id'] for item in plugin_catalog()]
        self.assertEqual(ids, ['mobile_use', 'user_select', 'memory', 'plan_tasks', 'screen_memory', 'menu_tree', 'region_detect', 'timer', 'subagent'])
        self.assertIn('region_detect', DEFAULT_PLUGIN_IDS)
        self.assertEqual(resolve_plugin_ids(None), DEFAULT_PLUGIN_IDS)
        self.assertEqual(resolve_plugin_ids(['memory', 'mobile_use']), ['mobile_use', 'memory'])
        self.assertEqual(resolve_plugin_ids([]), [])
        with self.assertRaises(ConfigError):
            resolve_plugin_ids(['unknown'])

    def test_old_default_selection_follows_new_defaults(self):
        legacy = ['mobile_use', 'user_select', 'memory', 'plan_tasks', 'screen_memory']
        self.assertEqual(resolve_plugin_ids(legacy, migrate_legacy=True), DEFAULT_PLUGIN_IDS)
        # An explicit opt-out is preserved: only the exact legacy default set is migrated.
        self.assertEqual(resolve_plugin_ids(legacy[:-1]), legacy[:-1])
        self.assertEqual(resolve_plugin_ids(legacy + ['region_detect'], migrate_legacy=True), DEFAULT_PLUGIN_IDS)
        # Explicitly turning off only timer must remain possible after migration.
        self.assertEqual(resolve_plugin_ids(legacy + ['region_detect']), legacy + ['region_detect'])

    def test_system_prompt_identity_and_find_game(self):
        plugins = load_plugins(['mobile_use', 'memory'])
        prompt = build_system_prompt(plugins, {'game_name': '部落冲突', 'package': 'com.supercell.clashofclans'})
        self.assertIn('部落冲突', prompt)
        self.assertIn('当前画面不是目标游戏', prompt)
        self.assertIn('launch', prompt)
        self.assertIn('记忆', prompt)
        self.assertNotIn('ask_user', prompt)
        ask = build_system_prompt(load_plugins(['user_select']), {'game_name': 'X', 'package': 'a.b'})
        self.assertIn('ask_user', ask)
        self.assertIn('"fields":[{', ask)

    def test_phone_login_prompt_allows_requesting_sms_code(self):
        prompt = build_system_prompt(load_plugins(['mobile_use']), {'game_name': '游戏', 'package': 'com.test.game'})
        self.assertIn('允许点击“获取/发送验证码”按钮请求短信验证码', prompt)
        self.assertIn('点击后重新观察发送结果', prompt)
        self.assertIn('向用户询问并等待回答', prompt)
        self.assertIn('引用回答填写成功后可继续提交当前游戏登录', prompt)
        self.assertNotIn('不自动获取短信', prompt)

    def test_agent_filters_skills_by_plugins(self):
        model = Mock()
        model.complete.return_value = dict(screen='x', observation='x', action=dict(
            type='wait', risk='navigation', label='看', confidence=1), knowledge=[])
        skills = Mock()
        skills.describe.return_value = [{'name': 'plan_tasks'}]
        with tempfile.TemporaryDirectory() as folder:
            agent = AutonomousAgent(Mock(), folder, '目标', settings(plugins=['user_select']),
                                    threading.Event(), model=model, skills=skills)
            self.assertFalse(agent.mobile_use)
            self.assertFalse(agent.plan_tasks)
            self.assertTrue(agent.user_select)
            agent._decision(frame(), [], [], 10, 10)
            prompt = json.loads(model.complete.call_args.args[1])
            self.assertEqual([item['name'] for item in prompt['skills']], ['ask_user'])
            self.assertEqual(prompt['plugins'], ['user_select'])
            self.assertIn('游戏助手', model.complete.call_args.args[0])
            with self.assertRaisesRegex(ConfigError, '未启用手机操作'):
                validate_decision({'action': dict(type='back', risk='navigation', label='返回')},
                                  ['navigation'], allow_device=False)

    def test_home_and_launch_actions(self):
        home = validate_decision({'action': dict(type='home', risk='navigation', label='回桌面')}, ['navigation'])
        with self.assertRaises(ConfigError):
            validate_decision({'action': dict(type='launch', risk='navigation', label='打开游戏')}, ['navigation'])
        self.assertEqual(home['type'], 'home')
        self.assertEqual(home['confidence'], 1.0)
        device = Mock()
        with tempfile.TemporaryDirectory() as folder:
            agent = AutonomousAgent(device, folder, '目标', settings(plugins=['mobile_use']),
                                    threading.Event(), model=Mock())
            agent._execute(home, frame())
        device.home.assert_called_once()
        device.launch.assert_not_called()


class PluginAPITests(unittest.TestCase):
    def test_timer_opt_out_persists_and_applies_to_runs(self):
        from slg_agent.platform import Platform
        selected = [plugin for plugin in DEFAULT_PLUGIN_IDS if plugin not in {'timer', 'region_detect'}]
        with tempfile.TemporaryDirectory() as folder:
            app = create_app(ROOT, Path(folder))
            with TestClient(app) as client:
                headers = {'X-Playops-Token': client.get('/api/bootstrap').json()['token']}
                response = client.put('/api/agent-plugins', headers=headers, json={'plugins': selected})
                self.assertNotIn('timer', [p['id'] for p in response.json()['plugins'] if p['enabled']])
                response = client.post('/api/sessions/demo/agent/start', headers=headers,
                                       json={'goal': '观察', 'dry_run': True})
                self.assertNotIn('timer', response.json()['agent']['settings']['plugins'])
                app.state.platform.sessions['demo'].worker.join(3)
            restored = Platform(ROOT, Path(folder))
            try:
                self.assertNotIn('timer', [p['id'] for p in restored.agent_plugins() if p['enabled']])
            finally:
                restored.close()

    def test_catalog_and_start_with_selected_plugins(self):
        with tempfile.TemporaryDirectory() as folder:
            app = create_app(ROOT, Path(folder))
            with TestClient(app) as client:
                headers = {'X-Playops-Token': client.get('/api/bootstrap').json()['token']}
                catalog = client.get('/api/agent-plugins', headers=headers)
                self.assertEqual(catalog.status_code, 200)
                self.assertEqual([item['id'] for item in catalog.json()['plugins']],
                                 ['mobile_use', 'user_select', 'memory', 'plan_tasks', 'screen_memory', 'menu_tree', 'region_detect', 'timer', 'subagent'])
                r = client.post('/api/sessions/demo/agent/start', headers=headers,
                                json={'goal': '测试插件', 'dry_run': True,
                                      'plugins': ['mobile_use', 'memory']})
                self.assertEqual(r.status_code, 200, r.text)
                self.assertEqual(r.json()['agent']['settings']['plugins'], ['mobile_use', 'memory'])
                app.state.platform.sessions['demo'].worker.join(3)
                bad = client.post('/api/sessions/demo/agent/start', headers=headers,
                                  json={'goal': 'x', 'plugins': ['missing']})
                self.assertEqual(bad.status_code, 400)

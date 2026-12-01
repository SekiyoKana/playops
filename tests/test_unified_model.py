import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from slg_agent.platform import Platform
from slg_agent.web import create_app

ROOT = Path(__file__).resolve().parents[1]


class UnifiedModelTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        env = patch.dict(os.environ, {}, clear=True)
        env.start(); self.addCleanup(env.stop)
        self.platform = Platform(ROOT, Path(self.folder.name))
        self.addCleanup(self.platform.close)

    def assert_main_clients(self, name, url, key):
        clients = [self.platform.model_client(), self.platform.agent_model_client(),
                   self.platform.planner_model_factory(), self.platform.agent_model_client('loop_watchdog'),
                   self.platform.agent_model_client('progress_watchdog')]
        self.assertEqual(len({id(client) for client in clients}), 5)
        for client in clients:
            self.assertEqual((client.model,client.url,client.api_key),(name,url+'/chat/completions',key))
        public=self.platform.model_public()
        assistant=self.platform.agent_model_public()
        self.assertEqual(public,{k:assistant[k] for k in public})
        self.assertNotIn('api_key',json.dumps(assistant))
        self.assertTrue(assistant['unified'])

    def test_legacy_workspace_model_is_visible_in_assistant_and_preserved_on_save(self):
        self.platform.settings['model']=dict(base_url='https://legacy.invalid/v1',name='old',api_key='legacy-key')
        self.platform.settings['agent_model']=dict(context_window=8192,detector_labels='icon')
        self.assert_main_clients('old','https://legacy.invalid/v1','legacy-key')
        self.platform.set_agent_model('https://legacy.invalid/v1/','new','',8192,detector_labels='icon')
        self.assert_main_clients('new','https://legacy.invalid/v1','legacy-key')
        saved=json.loads(self.platform.settings_path.read_text())
        self.assertNotIn('model',saved)
        self.assertEqual(saved['agent_model']['context_window'],8192)
        self.assertEqual(saved['agent_model']['detector_labels'],'icon')
        self.assertEqual(saved['agent_model']['api_key'],'legacy-key')

    def test_existing_assistant_override_becomes_main_without_mixing_keys(self):
        self.platform.settings['model']=dict(base_url='https://workspace.invalid/v1',name='workspace',api_key='workspace-key')
        self.platform.settings['agent_model']=dict(base_url='https://assistant.invalid/v1',name='assistant',api_key='assistant-key')
        self.assert_main_clients('assistant','https://assistant.invalid/v1','assistant-key')
        self.platform.settings['agent_model']['api_key']=''
        self.assert_main_clients('assistant','https://assistant.invalid/v1','')

    def test_old_api_alias_updates_single_source_and_preserves_metadata(self):
        self.platform.set_agent_model('https://same.invalid/v1','first','key',8192,detector_labels='icon')
        self.platform.set_model('https://same.invalid/v1','second','')
        self.assert_main_clients('second','https://same.invalid/v1','key')
        self.assertEqual(self.platform.agent_model_public()['context_window'],8192)
        self.assertEqual(self.platform.agent_model_public()['detector_labels'],'icon')
        self.assertNotIn('model',self.platform.settings)

    def test_endpoint_change_does_not_forward_saved_or_environment_key(self):
        self.platform.set_model('https://first.invalid/v1','first','first-key')
        with patch.dict(os.environ,{'SLG_MODEL_API_KEY':'env-key'}):
            self.platform.set_agent_model('https://second.invalid/v1','second','')
            self.assert_main_clients('second','https://second.invalid/v1','')

    def test_environment_configuration_remains_available(self):
        with patch.dict(os.environ,{'SLG_MODEL_BASE_URL':'https://environment.invalid/v1','SLG_MODEL_NAME':'env','SLG_MODEL_API_KEY':'env-key'}):
            self.assert_main_clients('env','https://environment.invalid/v1','env-key')
            self.platform.set_agent_model('https://environment.invalid/v1','updated','')
            self.assert_main_clients('updated','https://environment.invalid/v1','env-key')

    def test_independent_watchdog_survives_main_model_changes(self):
        self.platform.set_model('https://main.invalid/v1','main','main-key')
        self.platform.set_agent_watchdog_model('progress_watchdog',False,'https://progress.invalid/v1','progress','progress-key')
        self.platform.set_model('https://updated.invalid/v1','updated','updated-key')
        progress=self.platform.agent_model_client('progress_watchdog')
        self.assertEqual((progress.model,progress.api_key),('progress','progress-key'))
        self.assertEqual(self.platform.agent_model_client('loop_watchdog').model,'updated')
        self.assertEqual(self.platform.planner_model_factory().model,'updated')

    def test_saved_unified_configuration_survives_reopen(self):
        self.platform.set_agent_model('https://saved.invalid/v1','saved','saved-key',16384)
        restored=Platform(ROOT,Path(self.folder.name))
        try:
            self.assertEqual(restored.model_client().model,'saved')
            self.assertEqual(restored.agent_model_client().api_key,'saved-key')
            self.assertEqual(restored.agent_model_public()['context_window'],16384)
        finally:restored.close()


class UnifiedModelAPITests(unittest.TestCase):
    def test_planner_override_routes_both_planning_entries_and_inherits_on_reset(self):
        with tempfile.TemporaryDirectory() as folder:
            app = create_app(ROOT, Path(folder))
            with TestClient(app) as client:
                headers = {'X-Playops-Token': client.get('/api/bootstrap').json()['token']}
                main = dict(base_url='https://assistant.invalid/v1', name='assistant', api_key='assistant-test-key')
                self.assertEqual(client.put('/api/agent-model', headers=headers, json=main).status_code, 200)
                role_url = '/api/agent-model/task_planner'
                planner = dict(inherit=False, base_url='https://planner.invalid/v1', name='planner', reasoning_effort='low')
                updated = client.put(role_url, headers=headers, json=planner)
                self.assertEqual(updated.status_code, 200, updated.text)
                self.assertEqual(updated.json()['roles']['task_planner']['name'], 'planner')
                self.assertFalse(updated.json()['roles']['task_planner']['has_key'])
                self.assertNotIn('assistant-test-key', updated.text)
                with patch('slg_agent.model.ModelClient.plan', autospec=True, return_value=['alliance_help']) as plan:
                    legacy = client.post('/api/sessions/demo/plan', headers=headers, json={'goal': 'help allies'})
                    self.assertEqual(legacy.status_code, 404)
                    second = client.post('/api/sessions/demo/agent/skill', headers=headers,
                                         json={'skill': 'plan_tasks', 'goal': 'help allies'})
                    self.assertEqual(second.status_code, 200, second.text)
                    self.assertEqual([t['id'] for t in second.json()['tasks']], ['alliance_help'])
                    model = plan.call_args.args[0]
                    self.assertEqual((model.model, model.api_key, model.reasoning_effort), ('planner', '', 'low'))
                    self.assertEqual(plan.call_count, 1)
                self.assertEqual(app.state.platform.agent_model_client().model, 'assistant')
                saved = json.loads((Path(folder) / 'platform.json').read_text())
                self.assertEqual(saved['task_planner_model']['name'], 'planner')
                reset = client.put(role_url, headers=headers, json={'inherit': True})
                self.assertTrue(reset.json()['roles']['task_planner']['inherit'])
                self.assertEqual(app.state.platform.planner_model_factory().model, 'assistant')

    def test_both_api_names_share_configuration_and_public_responses_hide_secrets(self):
        with tempfile.TemporaryDirectory() as folder:
            app=create_app(ROOT,Path(folder))
            # In-process ASGI requests, no listener or live device.
            with TestClient(app) as client:
                headers={'X-Playops-Token':client.get('/api/bootstrap').json()['token']}
                for path,name in [('/api/model','legacy-alias'),('/api/agent-model','assistant')]:
                    result=client.put(path,headers=headers,json=dict(base_url='https://test.invalid/v1',name=name,api_key='private-test-key'))
                    self.assertEqual(result.status_code,200)
                    bootstrap=client.get('/api/bootstrap')
                    public=bootstrap.json()
                    self.assertEqual(public['model']['name'],name)
                    self.assertEqual(public['agent_model']['name'],name)
                    self.assertNotIn('private-test-key',bootstrap.text)
                    self.assertNotIn('private-test-key',client.get('/api/agents').text)
                self.assertEqual(client.put('/api/model',json=dict(base_url='https://test.invalid/v1',name='unauthorized')).status_code,403)


if __name__=='__main__':
    unittest.main()

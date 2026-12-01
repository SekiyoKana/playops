import json
import os
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from slg_agent.device import Frame
from slg_agent.errors import ConfigError
from slg_agent.model import ModelClient, REASONING_EFFORTS
from slg_agent.platform import Platform
from slg_agent.web import create_app


ROOT = Path(__file__).resolve().parents[1]


class ReasoningTransportTests(unittest.TestCase):
    def test_levels_are_sent_and_default_omits_parameter(self):
        response = json.dumps({'choices': [{'message': {
            'content': '{"done":true}', 'reasoning_content': 'internal reasoning'}}],
            'usage': {'prompt_tokens': 12, 'completion_tokens': 4}}).encode()
        for effort in sorted(REASONING_EFFORTS):
            for with_frame in (False, True):
                with self.subTest(effort=effort, with_frame=with_frame):
                    client = ModelClient('https://api.deepseek.com', 'deepseek-flash', 'test-key',
                                         reasoning_effort=effort)
                    frame = Frame(b'image-data', 1, 1) if with_frame else None
                    with patch('slg_agent.model.urllib.request.urlopen',
                               return_value=nullcontext(Mock(read=Mock(return_value=response)))) as request:
                        result = client.complete('system', 'goal', frame)
                    sent = request.call_args.args[0]
                    payload = json.loads(sent.data)
                    self.assertEqual(result, {'done': True})
                    self.assertEqual(sent.get_header('Authorization'), 'Bearer test-key')
                    if effort == 'default':
                        self.assertNotIn('reasoning_effort', payload)
                    else:
                        self.assertEqual(payload['reasoning_effort'], effort)
                    self.assertEqual(payload['response_format'], {'type': 'json_object'})
                    if with_frame:
                        self.assertEqual(payload['messages'][1]['content'][1]['type'], 'image_url')
                    else:
                        self.assertEqual(payload['messages'][1]['content'], 'goal')
                    self.assertEqual(client.last_usage['prompt_tokens'], 12)

    def test_invalid_levels_are_rejected_before_transport(self):
        for value in ('invalid', '', 'HIGH', 1, True, [], None):
            with self.subTest(value=value), self.assertRaises(ConfigError):
                ModelClient('https://example.invalid/v1', 'model', reasoning_effort=value)

    def test_existing_positional_timeout_is_preserved(self):
        client = ModelClient('https://example.invalid/v1', 'model', 'key', 7)
        self.assertEqual(client.timeout, 7)
        self.assertEqual(client.reasoning_effort, 'default')


class ReasoningSettingsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)
        env = patch.dict(os.environ, {}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.platform = Platform(ROOT, self.directory)
        self.addCleanup(self.platform.close)

    def set_main(self, effort):
        self.platform.set_agent_model('https://example.invalid/v1', 'main', 'main-secret',
                                      context_window=1_000_000, reasoning_effort=effort)

    def test_main_level_persists_and_inherited_clients_use_it(self):
        self.set_main('max')
        clients = [self.platform.model_client(), self.platform.agent_model_client(),
                   self.platform.planner_model_factory(),
                   self.platform.agent_model_client('loop_watchdog'),
                   self.platform.agent_model_client('progress_watchdog')]
        self.assertTrue(all(client.reasoning_effort == 'max' for client in clients))
        restored = Platform(ROOT, self.directory)
        self.addCleanup(restored.close)
        self.assertEqual(restored.agent_model_client().reasoning_effort, 'max')
        public = restored.agent_model_public()
        self.assertTrue(public['reasoning_effort_supported'])
        self.assertEqual(public['reasoning_effort'], 'max')
        self.assertEqual(public['context_window'], 1_000_000)
        self.assertNotIn('main-secret', json.dumps(public))

    def test_watchdog_override_and_omitted_fields_preserve_levels(self):
        self.set_main('high')
        self.platform.set_agent_watchdog_model('progress_watchdog', False,
            'https://watchdog.invalid/v1', 'watchdog', 'watchdog-secret', reasoning_effort='low')
        self.set_main('max')
        self.assertEqual(self.platform.agent_model_client('progress_watchdog').reasoning_effort, 'low')
        self.assertEqual(self.platform.agent_model_client('loop_watchdog').reasoning_effort, 'max')
        self.platform.set_agent_watchdog_model('progress_watchdog', False,
            'https://watchdog.invalid/v1', 'updated', '')
        self.assertEqual(self.platform.agent_model_client('progress_watchdog').reasoning_effort, 'low')
        self.platform.set_agent_watchdog_model('progress_watchdog', True)
        self.assertEqual(self.platform.agent_model_client('progress_watchdog').reasoning_effort, 'max')

    def test_legacy_saves_preserve_level_and_explicit_default_clears_it(self):
        self.set_main('high')
        self.platform.set_model('https://example.invalid/v1', 'renamed', '')
        self.assertEqual(self.platform.model_client().reasoning_effort, 'high')
        self.platform.set_agent_model('https://example.invalid/v1', 'renamed-again', '')
        self.assertEqual(self.platform.model_client().reasoning_effort, 'high')
        self.platform.set_model('https://example.invalid/v1', 'renamed-again', '', reasoning_effort='default')
        self.assertEqual(self.platform.model_client().reasoning_effort, 'default')

    def test_legacy_model_configuration_retains_level(self):
        self.platform.settings['model'] = dict(base_url='https://example.invalid/v1',
            name='legacy', api_key='legacy-secret', reasoning_effort='medium')
        self.platform.settings['agent_model'] = {'context_window': 131072}
        self.assertEqual(self.platform.agent_model_client().reasoning_effort, 'medium')
        self.assertEqual(self.platform.agent_model_public()['reasoning_effort'], 'medium')

    def test_invalid_save_does_not_mutate_existing_settings(self):
        self.set_main('low')
        before = self.platform.settings_path.read_bytes()
        with self.assertRaises(ConfigError):
            self.set_main('invalid')
        with self.assertRaises(ConfigError):
            self.platform.set_agent_watchdog_model('loop_watchdog', reasoning_effort=10)
        self.assertEqual(self.platform.settings_path.read_bytes(), before)


class ReasoningAPITests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.app = create_app(ROOT, Path(folder.name))
        self.addCleanup(self.app.state.platform.close)
        # No lifespan, listeners, ADB startup or device actions are needed here.
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)
        self.headers = {'X-Playops-Token': self.client.get('/api/bootstrap').json()['token']}

    def test_main_and_role_settings_round_trip_to_transport(self):
        payload = dict(base_url='https://example.invalid/v1', name='model', api_key='private-test-key',
                       context_window=1_000_000, reasoning_effort='max')
        result = self.client.put('/api/agent-model', headers=self.headers, json=payload)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()['reasoning_effort'], 'max')
        self.assertNotIn('private-test-key', result.text)
        self.assertEqual(self.app.state.platform.agent_model_client().reasoning_effort, 'max')
        result = self.client.put('/api/agent-model/loop_watchdog', headers=self.headers,
            json=dict(payload, inherit=False, reasoning_effort='none'))
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.json()['roles']['loop_watchdog']['reasoning_effort'], 'none')
        self.assertEqual(self.app.state.platform.agent_model_client('loop_watchdog').reasoning_effort, 'none')
        result = self.client.put('/api/model', headers=self.headers,
            json=dict(base_url=payload['base_url'], name='renamed'))
        self.assertEqual(result.json()['reasoning_effort'], 'max')

    def test_rejects_invalid_values_and_requires_authentication(self):
        payload = dict(base_url='https://example.invalid/v1', name='model', reasoning_effort='high')
        self.assertEqual(self.client.put('/api/agent-model', json=payload).status_code, 403)
        for path in ('/api/agent-model', '/api/agent-model/progress_watchdog', '/api/model'):
            for invalid in ('invalid', '', True, 5):
                with self.subTest(path=path, invalid=invalid):
                    result = self.client.put(path, headers=self.headers, json=dict(payload, reasoning_effort=invalid))
                    self.assertEqual(result.status_code, 422, result.text)


if __name__ == '__main__':
    unittest.main()

import json
import tempfile
import threading
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

from slg_agent.agent_memory import AgentMemory, agent_identity
from slg_agent.errors import VisionError
from slg_agent.model import ModelClient
from slg_agent.model_retry import retry_model_request
from slg_agent.platform import Platform
from tests.test_assistant_updates import options


ROOT = Path(__file__).resolve().parents[1]


class LocalModelTransportTests(unittest.TestCase):
    def test_complete_allows_long_context_reasoning_and_keeps_explicit_timeout(self):
        response = json.dumps({'choices': [{'message': {'content': '{"summary":"ok"}'}}]}).encode()
        for explicit, expected in ((None, 180), (7, 7)):
            with self.subTest(timeout=explicit):
                args = {} if explicit is None else {'timeout': explicit}
                client = ModelClient('http://example.invalid/v1', 'local', reasoning_effort='xhigh', **args)
                with patch('slg_agent.model.urllib.request.urlopen',
                           return_value=nullcontext(Mock(read=Mock(return_value=response)))) as request:
                    self.assertEqual(client.complete('system', 'history'), {'summary': 'ok'})
                self.assertEqual(request.call_args.kwargs['timeout'], expected)
                self.assertEqual(json.loads(request.call_args.args[0].data)['reasoning_effort'], 'xhigh')

    def test_timeout_reports_wait_limit_without_exposing_credentials(self):
        client = ModelClient('http://example.invalid/v1', 'local', 'private-key', timeout=180)
        with patch('slg_agent.model.urllib.request.urlopen', side_effect=TimeoutError('private-key')):
            with self.assertRaises(VisionError) as error:
                client.complete('system', 'history')
        self.assertIn('180', str(error.exception))
        self.assertIn('超时', str(error.exception))
        self.assertNotIn('private-key', str(error.exception))

    def test_retries_report_the_last_transport_failure(self):
        stop, events = threading.Event(), []
        call = Mock(side_effect=VisionError('模型 API 请求超时（180 秒）'))
        with patch.object(stop, 'wait', return_value=False), self.assertRaises(VisionError) as error:
            retry_model_request(call, stop, events.append, max_retries=1)
        self.assertIn('180 秒', str(error.exception))
        self.assertEqual(events[0]['api_retry_error'], '模型 API 请求超时（180 秒）')
        self.assertEqual(call.call_count, 2)


class ResumeModelSettingsTests(unittest.TestCase):
    def test_resume_uses_current_model_limits_without_rewriting_saved_run(self):
        with tempfile.TemporaryDirectory() as folder:
            platform = Platform(ROOT, Path(folder))
            self.addCleanup(platform.close)
            platform.set_agent_model('http://example.invalid/v1', 'local', '',
                                     context_window=65536, reasoning_effort='xhigh')
            aid = agent_identity('demo', 'demo-workbench', 'demo.slg')
            directory = platform.agents_directory / aid
            with AgentMemory(directory) as memory:
                old_settings = options(context_window=32768, reasoning_effort='low')
                run = memory.start_run('继续未完成的目标', old_settings)
                memory.record_step(run, '页面', '已确认事项', {}, 'observation', '', '', [])
                memory.finish(run, 'failed', '模型请求超时')
                old_run = memory.get_run(run)
                old_steps = [tuple(row) for row in memory.db.execute('SELECT * FROM steps')]
            # Inspect launch settings without starting a worker, listener or device action.
            with patch('slg_agent.platform.threading.Thread') as thread:
                session = platform.start_agent('demo', dict(resume=True, plugins=['mobile_use']))
            try:
                settings = session.agent_state['settings']
                self.assertEqual(settings['context_window'], 65536)
                self.assertEqual(settings['reasoning_effort'], 'xhigh')
                self.assertEqual(settings['resume_run_id'], run)
                self.assertEqual(session.agent_state['goal'], old_run['goal'])
                self.assertEqual(settings['allowed_risks'], old_settings['allowed_risks'])
                thread.return_value.start.assert_called_once()
                with AgentMemory(directory) as memory:
                    self.assertEqual(memory.get_run(run), old_run)
                    self.assertEqual([tuple(row) for row in memory.db.execute('SELECT * FROM steps')], old_steps)
            finally:
                session.running = False
                session.worker = None


if __name__ == '__main__':
    unittest.main()

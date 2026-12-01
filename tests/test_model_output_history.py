import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from slg_agent.agent_memory import AgentMemory, agent_identity
from slg_agent.errors import ConfigError
from slg_agent.platform import Platform
from slg_agent.web import create_app
from tests.test_screen_memory import frame


ROOT = Path(__file__).resolve().parents[1]


def output(request_id, role='main', status='completed', **updates):
    now = time.time()
    return dict(id=request_id, role=role, status=status, revision=3, started_at=now, updated_at=now,
                reasoning='分析当前界面', content='{"summary":"结果"}', **updates)


class ModelOutputHistoryTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.directory = Path(self.folder.name)
        self.memory = AgentMemory(self.directory)
        self.addCleanup(self.memory.close)
        self.run = self.memory.start_run('观察', {})
        self.memory.record_step(self.run, '主界面', '原始观察', {}, 'observation', '', '', [])

    def test_requests_and_retries_survive_reopen_without_changing_operation_context(self):
        original = [tuple(row) for row in self.memory.db.execute('SELECT * FROM steps')]
        recent = self.memory.recent()
        for value in (output('first'), output('failed-attempt', status='failed'),
                      output('retry'), output('progress', role='progress_watchdog')):
            self.memory.save_model_output(self.run, value)
        with AgentMemory(self.directory, initialize=False) as reopened:
            values = [m for m in reopened.conversation() if m['kind'] == 'model_output']
            self.assertEqual({m['id'] for m in values}, {'first', 'failed-attempt', 'retry', 'progress'})
            self.assertEqual([m['at'] for m in values], sorted(m['at'] for m in values))
            self.assertEqual(reopened.recent(), recent)
            self.assertEqual([tuple(row) for row in reopened.db.execute('SELECT * FROM steps')], original)
            self.assertEqual(reopened.db.execute('SELECT COUNT(*) FROM context_summaries').fetchone()[0], 0)
        self.memory.save_model_output(self.run, dict(output('first'), content='{"summary":"不得覆盖"}'))
        self.assertEqual(self.memory.model_output('first')['content'], '{"summary":"结果"}')

    def test_terminal_full_text_is_saved_while_polling_returns_bounded_previews(self):
        text = json.dumps({'summary': '内容' * 12000}, ensure_ascii=False)
        thinking = '思考' * 12000
        self.memory.save_model_output(self.run, output('long', full_content=text, full_reasoning=thinking))
        preview = self.memory.model_outputs()[0]
        self.assertTrue(preview['content_truncated'])
        self.assertTrue(preview['reasoning_truncated'])
        self.assertEqual(preview['content'], text[:16000])
        self.assertEqual(preview['reasoning'], thinking[-16000:])
        saved = self.memory.model_output('long')
        self.assertEqual(saved['content'], text)
        self.assertEqual(saved['reasoning'], thinking)
        self.assertFalse(saved['content_truncated'])
        self.assertNotIn('full_content', saved)

    def test_transient_chunks_are_not_saved_and_clear_history_removes_responses(self):
        self.memory.save_model_output(self.run, output('active', status='thinking'))
        self.assertEqual(self.memory.model_outputs(), [])
        record = output('done')
        self.memory.save_model_input('done', record['started_at'], '用户输入', frame().png)
        self.memory.save_model_output(self.run, record)
        self.memory.finish(self.run, 'paused', '暂停')
        self.memory.clear_history()
        self.assertEqual(self.memory.model_outputs(), [])
        self.assertEqual(self.memory.conversation(), [])
        with self.assertRaises(ConfigError):
            self.memory.model_output('done')
        with self.assertRaises(ConfigError):
            self.memory.model_input('done', image=True)

    def test_legacy_read_only_database_does_not_run_schema_migration(self):
        self.memory.db.execute('DROP TABLE model_outputs')
        with AgentMemory(self.directory, initialize=False) as legacy:
            self.assertEqual(legacy.model_outputs(), [])
            self.assertTrue(legacy.conversation())
            self.assertIsNone(legacy.db.execute("SELECT name FROM sqlite_master WHERE name='model_outputs'").fetchone())
        with AgentMemory(self.directory) as upgraded:
            upgraded.save_model_output(self.run, output('after-migration'))
            self.assertEqual(len(upgraded.model_outputs()), 1)


class ModelOutputPublicationTests(unittest.TestCase):
    def test_two_fast_requests_are_retained_before_any_frontend_poll(self):
        with tempfile.TemporaryDirectory() as folder:
            platform = Platform(ROOT, Path(folder))
            self.addCleanup(platform.close)
            with patch('slg_agent.platform.threading.Thread') as thread:
                session = platform.start_agent('demo', dict(goal='观察', plugins=['mobile_use'], allowed_risks=['navigation']))
            def agent(*args, **kwargs):
                emit = kwargs['emit']
                emit({'model_stream': output('first', status='waiting', input_prompt='用户目标', input_png=frame().png)})
                for value in (output('first'), output('second'), output('watchdog', role='progress_watchdog')):
                    emit({'model_stream': value})
                return Mock()
            with patch('slg_agent.platform.AutonomousAgent', side_effect=agent):
                thread.call_args.kwargs['target']()
            session.worker = None
            self.assertEqual(set(session.agent_state['model_streams']), {'first', 'second', 'watchdog'})
            self.assertTrue(session.agent_state['model_streams']['first']['has_input'])
            self.assertTrue(session.agent_state['model_streams']['first']['has_input_image'])
            self.assertNotIn('input_png', session.agent_state['model_streams']['first'])
            self.assertEqual(session.agent_state['events'], [])
            with AgentMemory(platform.agent_directory(session.agent_state['id']), initialize=False) as memory:
                self.assertEqual(len(memory.model_outputs()), 3)

    def test_persistence_failure_does_not_retry_or_fail_the_model_request(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as folder:
            platform = Platform(ROOT, Path(folder))
            self.addCleanup(platform.close)
            with patch('slg_agent.platform.threading.Thread') as thread:
                session = platform.start_agent('demo', dict(goal='观察', plugins=['mobile_use'], allowed_risks=['navigation']))
            def agent(*args, **kwargs):
                kwargs['emit']({'model_stream': output('completed')})
                return Mock()
            with patch('slg_agent.platform.AutonomousAgent', side_effect=agent), \
                 patch.object(AgentMemory, 'save_model_output', side_effect=sqlite3.OperationalError('locked')), \
                 self.assertLogs('slg_agent.platform', level='ERROR'):
                thread.call_args.kwargs['target']()
            session.worker = None
            stream = session.agent_state['model_streams']['completed']
            self.assertEqual(stream['status'], 'completed')
            self.assertIn('保存失败', stream['history_error'])


class ModelOutputApiTests(unittest.TestCase):
    def test_full_response_lookup_is_isolated_to_its_assistant(self):
        with tempfile.TemporaryDirectory() as folder:
            app = create_app(ROOT, Path(folder))
            self.addCleanup(app.state.platform.close)
            aid = agent_identity('demo', 'test', 'demo.slg')
            other = agent_identity('demo', 'other', 'demo.slg')
            for identity in (aid, other):
                with AgentMemory(app.state.platform.agents_directory / identity) as memory:
                    run = memory.start_run('观察', {})
                    if identity == aid:
                        record = output('request', full_content='{"summary":"完整内容"}')
                        memory.save_model_input('request', record['started_at'], '用户目标', frame().png)
                        memory.save_model_output(run, record)
            client = TestClient(app)
            response = client.get(f'/api/agents/{aid}/model-outputs/request')
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['content'], '{"summary":"完整内容"}')
            self.assertNotEqual(client.get(f'/api/agents/{other}/model-outputs/request').status_code, 200)
            record, = [m for m in client.get(f'/api/agents/{aid}/conversation').json()['messages']
                       if m['kind'] == 'model_output']
            self.assertTrue(record['has_input'])
            self.assertTrue(record['has_input_image'])
            self.assertEqual(client.get(f'/api/agents/{aid}/model-outputs/request/input').json(),
                             {'prompt': '用户目标', 'has_image': True})
            self.assertEqual(client.get(f'/api/agents/{aid}/model-outputs/request/input/image').content, frame().png)
            self.assertNotEqual(client.get(f'/api/agents/{other}/model-outputs/request/input/image').status_code, 200)


if __name__ == '__main__':
    unittest.main()

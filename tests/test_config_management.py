import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from slg_agent.adapter_generation import adapter_id_for_package, task_id_for_title
from slg_agent.device import DemoDevice
from slg_agent.errors import ConfigError, TaskError
from slg_agent.platform import Platform, Session
from slg_agent.web import create_app
from tests.test_yolo_adapter import bundle, multi_task_bundle

ROOT = Path(__file__).resolve().parents[1]


class ConfigManagementTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.runtime = Path(temp.name)
        self.app = create_app(ROOT, self.runtime)
        self.platform = self.app.state.platform
        self.addCleanup(self.platform.close)
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)
        self.headers = {'X-Playops-Token': self.client.get('/api/bootstrap').json()['token']}
        self.adapter = bundle(self.runtime, key='yolo.org.playops.game.fixture')
        config = dict(id='test', name='Test device', account='test', serial='test',
                      mode='adb', adapter_id='android_manual')
        self.session = Session(self.platform, config, self.platform.adapters['android_manual'], DemoDevice())
        self.platform.sessions['test'] = self.session
        self.platform.settings['sessions'].append(config)
        identity = patch.object(self.platform, 'assistant_identity', return_value=('test', self.adapter.package, 'Test game'))
        identity.start()
        self.addCleanup(identity.stop)
        self.url = '/api/sessions/test/adapter-generation'

    def test_legacy_manual_generation_and_publish_http_routes_are_removed(self):
        manual = self.client.post(self.url, headers=self.headers, json={
            'sources': ['a', 'b', 'c'], 'title': 'daily', 'timezone': 'Asia/Shanghai', 'reset_hour': 0,
        })
        self.assertEqual(manual.status_code, 405)
        publish = self.client.post(self.url + '/publish', headers=self.headers,
                                   json={'adapter': self.adapter.id, 'revision': 1})
        self.assertEqual(publish.status_code, 404)

    def test_verified_bundle_survives_restart_and_is_bound(self):
        pending = self.client.get(self.url).json()
        self.assertEqual(pending['status'], 'validated')
        self.platform.publish_adapter('test', self.adapter.id, 1)
        self.assertEqual(self.session.adapter.id, self.adapter.id)
        self.assertEqual(self.client.get('/api/sessions/test').json()['tasks'][0]['id'], 'daily_rewards')
        with patch('slg_agent.platform.ADBDevice', return_value=DemoDevice()):
            restored = Platform(ROOT, self.runtime)
        self.addCleanup(restored.close)
        self.assertEqual(restored.sessions['test'].adapter.revision, 1)

    def test_publish_rejects_busy_devices_and_tampered_weights(self):
        self.session.running = True
        with self.assertRaises(TaskError):
            self.platform.publish_adapter('test', self.adapter.id, 1)
        self.session.running = False
        self.adapter.detector.write_bytes(b'changed')
        with self.assertRaises(ConfigError):
            self.platform.publish_adapter('test', self.adapter.id, 1)
        self.assertEqual(self.session.adapter.id, 'android_manual')

    def test_delete_requires_unbound_adapter_and_keeps_replay_artifacts(self):
        self.platform.publish_adapter('test', self.adapter.id, 1)
        endpoint = '/api/adapters/' + self.adapter.id
        self.assertEqual(self.client.delete(endpoint).status_code, 403)
        result = self.client.delete(endpoint, headers=self.headers)
        self.assertEqual(result.status_code, 400)
        self.assertIn('Test device', result.json()['error'])
        self.platform.set_session_adapter('test', 'android_manual')
        self.assertEqual(self.client.delete(endpoint, headers=self.headers).status_code, 200)
        self.assertTrue(self.adapter.path.is_file())
        self.assertNotIn(self.adapter.id, self.platform.adapters)

    def test_publish_updates_all_idle_bindings_under_same_id(self):
        self.platform.publish_adapter('test', self.adapter.id, 1)
        replacement = bundle(self.runtime, key=self.adapter.id, revision=2)
        self.platform.publish_adapter('test', self.adapter.id, 2)
        self.assertEqual(self.session.adapter, replacement)
        self.assertEqual(self.session.selection, ['daily_rewards'])

    def test_multi_task_adapter_task_deletion_and_plan_tasks_integration(self):
        multi = multi_task_bundle(self.runtime, package=self.adapter.package, revision=1)
        self.platform.publish_adapter('test', multi.id, 1)
        detail = self.client.get('/api/sessions/test').json()
        self.assertEqual([t['id'] for t in detail['tasks']], ['daily_rewards', 'alliance_help'])
        by_id = {t['id']: t for t in detail['tasks']}
        self.assertFalse(by_id['daily_rewards']['deletable'])
        self.assertIn('alliance_help', by_id['daily_rewards']['delete_reason'])
        self.assertTrue(by_id['alliance_help']['deletable'])

        # plan_tasks works across all merged tasks in the single per-game adapter.
        planner = Mock()
        planner.plan.return_value = ['alliance_help']
        with patch.object(self.platform, 'model_client', return_value=planner):
            planned = self.client.post('/api/sessions/test/agent/skill', headers=self.headers,
                                       json={'skill': 'plan_tasks', 'goal': '做联盟帮助'})
        self.assertEqual(planned.status_code, 200, planned.text)
        # select_tasks pulls in depends_on=['daily_rewards'] automatically!
        self.assertEqual([t['id'] for t in planned.json()['tasks']], ['daily_rewards', 'alliance_help'])

        # Busy device blocks task deletion (409).
        self.session.running = True
        self.assertEqual(self.client.delete(f'/api/adapters/{multi.id}/tasks/alliance_help', headers=self.headers).status_code, 409)
        self.session.running = False

        # Dependency blocks deleting daily_rewards (400).
        blocked = self.client.delete(f'/api/adapters/{multi.id}/tasks/daily_rewards', headers=self.headers)
        self.assertEqual(blocked.status_code, 400)
        self.assertIn('依赖', blocked.json()['error'])

        # Deleting alliance_help succeeds, bumps revision to v2, hot-reloads session, and persists across restart.
        deleted = self.client.delete(f'/api/adapters/{multi.id}/tasks/alliance_help', headers=self.headers)
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertEqual(self.session.adapter.revision, 2)
        self.assertEqual([t.id for t in self.session.adapter.tasks], ['daily_rewards'])

        # Deleting the last remaining task is rejected (400).
        last = self.client.delete(f'/api/adapters/{multi.id}/tasks/daily_rewards', headers=self.headers)
        self.assertEqual(last.status_code, 400)
        self.assertIn('最后一项', last.json()['error'])

        with patch('slg_agent.platform.ADBDevice', return_value=DemoDevice()):
            restored = Platform(ROOT, self.runtime)
        self.addCleanup(restored.close)
        self.assertEqual(restored.sessions['test'].adapter.revision, 2)
        self.assertEqual([t.id for t in restored.sessions['test'].adapter.tasks], ['daily_rewards'])

    def test_automatic_job_collects_missing_evidence_and_enables_verified_result(self):
        title = 'Open daily task list'
        adapter_id = adapter_id_for_package(self.adapter.package)
        tid = task_id_for_title(title)
        fixture = multi_task_bundle(
            self.runtime / 'fixture',
            package=self.adapter.package,
            tasks=[dict(id=tid, description=title, depends_on=[])],
            revision=1,
            key=adapter_id,
        )
        directory = self.runtime / 'agents' / 'test'
        directory.mkdir(parents=True, exist_ok=True)

        def fake_start(*args, **kwargs):
            self.assertTrue(self.session.planning)
            self.session.worker = Mock()
            self.session.agent_state = {'status': 'completed'}

        def fake_generate(memory, sources, title, package, timezone, reset_hour, folder, model, emit, revision, **kwargs):
            self.assertEqual(sources, ['one', 'two', 'three'])
            self.assertEqual((timezone, reset_hour), ('Asia/Shanghai', 0))
            self.assertEqual(kwargs['task_id'], tid)
            shutil.copytree(fixture.path.parent, folder)
            return adapter_id, {'replay': [{'status': 'complete'}]}

        with patch.object(self.platform, 'agent_directory', return_value=directory), \
                patch.object(self.platform, 'planner_model_factory'), \
                patch.object(self.platform, 'start_agent', side_effect=fake_start) as capture, \
                patch.object(self.session.device, 'foreground_package', create=True, return_value=self.adapter.package), \
                patch('slg_agent.adapter_service.require_training'), \
                patch('slg_agent.adapter_service.automatic_sources', side_effect=[[], [], [], ['one', 'two', 'three']]), \
                patch('slg_agent.adapter_service.generate', side_effect=fake_generate):
            accepted = self.client.post(self.url + '/automatic', headers=self.headers, json={'title': title})
            self.assertEqual(accepted.status_code, 202)
            job = self.wait_automatic()
            self.assertEqual(job['status'], 'published', job)
            self.assertEqual(job['task_id'], tid)
            self.assertEqual(capture.call_count, 3)
            self.assertEqual(capture.call_args.args[1]['allowed_risks'], ['navigation'])
            self.assertEqual(capture.call_args.args[1]['plugins'], ['mobile_use'])
            self.assertTrue(capture.call_args.args[1]['navigation_capture'])
        self.assertEqual(self.session.adapter.id, adapter_id)
        self.assertFalse(self.session.planning)

    def test_automatic_job_stops_after_first_failed_capture(self):
        directory = self.runtime / 'agents' / 'test'
        directory.mkdir(parents=True, exist_ok=True)

        def fail_capture(*args, **kwargs):
            self.session.agent_state = dict(status='failed', error='连续 3 轮采集未推进')
            self.session.worker = Mock()

        with patch.object(self.platform, 'agent_directory', return_value=directory), \
                patch.object(self.platform, 'planner_model_factory'), \
                patch.object(self.platform, 'start_agent', side_effect=fail_capture) as capture, \
                patch.object(self.session.device, 'foreground_package', create=True, return_value=self.adapter.package), \
                patch('slg_agent.adapter_service.require_training'), \
                patch('slg_agent.adapter_service.automatic_sources', return_value=[]), \
                patch('slg_agent.adapter_service.generate') as generate:
            accepted = self.client.post(self.url + '/automatic', headers=self.headers, json={'title': '查看每日任务'})
            self.assertEqual(accepted.status_code, 202)
            job = self.wait_automatic()
            self.assertEqual((job['status'], job['stage']), ('failed', '连续 3 轮采集未推进'))
            capture.assert_called_once()
            generate.assert_not_called()

    def test_automatic_job_does_not_enable_failed_validation(self):
        directory = self.runtime / 'agents' / 'test'
        directory.mkdir(parents=True, exist_ok=True)
        with patch.object(self.platform, 'agent_directory', return_value=directory), \
                patch.object(self.platform, 'planner_model_factory'), \
                patch('slg_agent.adapter_service.require_training'), \
                patch('slg_agent.adapter_service.automatic_sources', return_value=['one', 'two', 'three']), \
                patch('slg_agent.adapter_service.generate', side_effect=ConfigError('回放未通过')) as generate:
            accepted = self.client.post(self.url + '/automatic', headers=self.headers, json={})
            self.assertEqual(accepted.status_code, 202)
            self.assertEqual(self.wait_automatic()['stage'], '回放未通过')
            self.assertTrue(generate.call_args.kwargs['require_daily'])
        self.assertEqual(self.session.adapter.id, 'android_manual')

    def wait_automatic(self):
        for _ in range(100):
            job = self.client.get(self.url).json()
            if job['status'] != 'running' and not self.session.planning:
                return job
            time.sleep(.01)
        self.fail('Automatic adapter job did not finish')

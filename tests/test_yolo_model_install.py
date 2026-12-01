"""Managed model install tests use synthetic bytes and a mocked inference session."""
import hashlib
import io
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
from fastapi.testclient import TestClient

from slg_agent import detectors
from slg_agent.agent_memory import AgentMemory, agent_identity
from slg_agent.autonomous import AutonomousAgent
from slg_agent.errors import ConfigError
from slg_agent.platform import Platform
from slg_agent.web import create_app
from tests.test_screen_memory import frame

ROOT = Path(__file__).resolve().parents[1]
DATA = b'managed-yolo-test-model'


class Download(io.BytesIO):
    url = 'https://cas-bridge.xethub.hf.co/model'


class ManagedModelTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.runtime = Path(self.temp.name) / 'runtime'
        self.folder = detectors.directory(self.runtime)
        self.model = dict(detectors.MODEL, bytes=len(DATA), sha256=hashlib.sha256(DATA).hexdigest())
        self.definition = patch.dict(detectors.MODEL, self.model)
        self.definition.start()
        self.session = Mock()
        self.session.get_inputs.return_value = [Mock(type='tensor(float)')]
        self.session.get_inputs.return_value[0].name = 'images'
        self.session.run.return_value = [np.zeros((1, 5, 8400), np.float32)]
        self.runtime_patch = patch('slg_agent.detectors.model_session', return_value=self.session)
        self.runtime_patch.start()
        self.download_patch = patch('slg_agent.detectors.urllib.request.urlopen', side_effect=lambda *a, **kw: Download(DATA))
        self.download = self.download_patch.start()

    def tearDown(self):
        self.download_patch.stop()
        self.runtime_patch.stop()
        self.definition.stop()
        self.temp.cleanup()

    def test_missing_model_exposes_download_metadata_without_network(self):
        result = detectors.status(self.runtime)
        self.assertFalse(result['ready'])
        self.assertIsNone(result['model'])
        self.assertEqual(result['available_model']['sha256'], self.model['sha256'])
        self.download.assert_not_called()

    def test_install_downloads_pinned_model_checks_inference_and_reuses_it(self):
        progress = Mock()
        with patch('slg_agent.detectors._install_extra') as extra:
            result = detectors.install(self.runtime, ROOT, progress)
        self.assertEqual(result['status'], 'ready')
        self.assertEqual(Path(result['model']['path']).read_bytes(), DATA)
        self.assertEqual(result['model']['labels'], 'icon')
        self.assertTrue(detectors.status(self.runtime)['ready'])
        self.assertIn(self.model['revision'], self.download.call_args.args[0].full_url)
        self.assertGreaterEqual(progress.call_count, 3)
        extra.assert_not_called()
        calls = self.session.run.call_count
        detectors.install(self.runtime, ROOT)
        self.assertEqual(self.download.call_count, 1)
        self.assertEqual(self.session.run.call_count, calls)

    def test_truncated_corrupted_oversized_or_foreign_downloads_stay_disabled(self):
        for value, url in ((DATA[:-1], Download.url), (b'x' * len(DATA), Download.url),
                           (DATA+b'x', Download.url), (DATA, 'https://example.com/weights')):
            with self.subTest(size=len(value), url=url):
                response = Download(value)
                response.url = url
                self.download.side_effect = lambda *a, **kw: response
                with self.assertRaises(ConfigError):
                    detectors.install(self.runtime, ROOT)
                self.assertFalse((self.folder / self.model['filename']).exists())
                self.assertFalse(detectors.status(self.runtime)['ready'])
                self.assertFalse(list(self.folder.glob('.install-*')))

    def test_network_failure_cleans_staging_and_allows_retry(self):
        self.download.side_effect = TimeoutError('offline')
        service = detectors.DetectorPlugin(self.runtime, ROOT)
        service.start(True)
        service.thread.join(3)
        self.assertEqual(service.status()['status'], 'failed')
        self.assertFalse(list(self.folder.glob('.install-*')))
        self.download.side_effect = lambda *a, **kw: Download(DATA)
        service.start(True)
        service.thread.join(3)
        self.assertTrue(service.status()['ready'])

    def test_wrong_inference_output_is_not_published(self):
        self.session.run.return_value = [np.zeros((1, 6, 8400), np.float32)]
        with self.assertRaisesRegex(ConfigError, '推理验证失败'):
            detectors.install(self.runtime, ROOT)
        self.assertFalse((self.folder / self.model['filename']).exists())

    def test_local_corruption_is_detected_and_repaired(self):
        detectors.install(self.runtime, ROOT)
        target = self.folder / self.model['filename']
        target.write_bytes(b'broken')
        self.assertFalse(detectors.status(self.runtime)['ready'])
        self.assertIn('大小不符', detectors.status(self.runtime)['error'])
        detectors.install(self.runtime, ROOT)
        self.assertTrue(detectors.status(self.runtime)['ready'])

    def test_confirmation_is_required_before_any_download(self):
        service = detectors.DetectorPlugin(self.runtime, ROOT)
        for consent in (False, None, 'true', 1):
            with self.subTest(consent=consent), self.assertRaises(ConfigError):
                service.start(consent)
        self.download.assert_not_called()
        self.assertIsNone(service.thread)

    def test_duplicate_start_requests_share_one_installation(self):
        entered, release = threading.Event(), threading.Event()
        def download(*args, **kwargs):
            entered.set()
            release.wait(3)
            return Download(DATA)
        self.download.side_effect = download
        service = detectors.DetectorPlugin(self.runtime, ROOT)
        try:
            first = service.start(True)
            self.assertTrue(entered.wait(2))
            thread = service.thread
            second = service.start(True)
            self.assertEqual((first['status'], second['status']), ('installing', 'installing'))
            self.assertIs(service.thread, thread)
        finally:
            release.set()
            service.thread.join(3)
        self.assertEqual(self.download.call_count, 1)
        self.assertTrue(service.status()['ready'])

    def test_dependency_failure_never_downloads_weights(self):
        with patch('slg_agent.detectors.dependencies', return_value={'ok': False, 'error': 'missing'}), \
                patch('slg_agent.detectors._install_extra', return_value=(False, 'pip failed')):
            with self.assertRaisesRegex(ConfigError, 'pip failed'):
                detectors.install(self.runtime, ROOT)
        self.download.assert_not_called()

    def test_switch_requires_model_and_binds_verified_model(self):
        platform = Platform(ROOT, self.runtime)
        try:
            self.assertFalse(next(p for p in platform.agent_plugins() if p['id']=='region_detect')['enabled'])
            with self.assertRaisesRegex(ConfigError, '必须安装模型'):
                platform.set_agent_plugins(['region_detect'])
            platform.install_detector(True)
            platform.detector_plugin.thread.join(3)
            platform.set_agent_plugins(['mobile_use', 'region_detect'])
            saved = platform.settings['agent_model']
            self.assertEqual(Path(saved['detector_model']).name, self.model['filename'])
            self.assertEqual(saved['detector_labels'], 'icon')
            platform.set_agent_plugins(['mobile_use'])
            self.assertTrue(platform.detector_status()['ready'])
            self.assertFalse(next(p for p in platform.agent_plugins() if p['id']=='region_detect')['enabled'])
        finally:
            platform.close()

    def test_real_device_run_cannot_bypass_installation(self):
        platform = Platform(ROOT, self.runtime)
        try:
            platform.sessions['demo'].config['mode'] = 'adb'
            with self.assertRaisesRegex(ConfigError, '必须安装模型'):
                platform.start_agent('demo', dict(goal='观察', plugins=['mobile_use','region_detect']))
            self.assertFalse(platform.sessions['demo'].running)
        finally:
            platform.close()

    def test_resume_uses_current_model_instead_of_stale_run_settings(self):
        platform = Platform(ROOT, self.runtime)
        try:
            model = detectors.install(self.runtime, ROOT)['model']
            session = platform.sessions['demo']
            session.config['mode'] = 'adb'
            aid = agent_identity('android', session.config['account'], 'com.test.game')
            with AgentMemory(platform.agents_directory / aid) as memory:
                memory.set_profile(dict(id=aid, platform='android', account=session.config['account'],
                    package='com.test.game', session_id='demo', name='测试', game_name='测试'))
                old = memory.start_run('继续测试', dict(plugins=['mobile_use','region_detect'],
                    allowed_risks=['navigation'], detector_model='', detector_labels='stale'))
                memory.finish(old, 'paused', '用户暂停')
            with patch.object(platform, 'agent_model_client', return_value=Mock()), \
                    patch('slg_agent.platform.AutonomousAgent') as agent:
                result = platform.start_agent('demo', dict(resume=True, plugins=['mobile_use','region_detect']))
                session.worker.join(3)
                self.assertEqual(result.agent_state['settings']['detector_model'], model['path'])
                self.assertEqual(result.agent_state['settings']['detector_labels'], 'icon')
                self.assertEqual(agent.call_args.args[3]['detector_model'], model['path'])
        finally:
            platform.close()

    def test_auto_discovered_model_is_not_cleared_at_run_start(self):
        target = self.folder / 'custom.onnx'
        target.write_bytes(b'x')
        options = dict(package='com.test.game', plugins=['mobile_use','region_detect'],
                       minutes=1, max_actions=1, max_model_calls=1, allowed_risks=['navigation'],
                       detector_dir=str(self.folder), frame_settle_attempts=0)
        model = Mock()
        model.complete.return_value = dict(done=True)
        device = Mock(screenshot=Mock(return_value=frame()), accessibility_nodes=Mock(return_value=[]))
        with tempfile.TemporaryDirectory() as folder, patch('slg_agent.autonomous.detect_yolo_regions', return_value=[]) as detect:
            agent = AutonomousAgent(device, folder, '观察', options, threading.Event(), model=model)
            agent.run()
            self.assertEqual(detect.call_args.args[1], str(target))

    def test_confirmation_download_progress_and_enable_endpoints(self):
        app = create_app(ROOT, self.runtime)
        with TestClient(app) as client:
            headers = {'X-Playops-Token': client.get('/api/bootstrap').json()['token']}
            self.assertEqual(client.post('/api/plugins/detector/install', json={'accepted':True}).status_code, 403)
            self.assertEqual(client.post('/api/plugins/detector/install', headers=headers, json={}).status_code, 400)
            self.assertEqual(client.post('/api/plugins/detector/install', headers=headers, json={'accepted':'true'}).status_code, 422)
            self.assertEqual(client.put('/api/agent-plugins', headers=headers, json={'plugins':['region_detect']}).status_code, 400)
            self.download.assert_not_called()
            response = client.post('/api/plugins/detector/install', headers=headers, json={'accepted':True})
            self.assertEqual(response.status_code, 202, response.text)
            app.state.platform.detector_plugin.thread.join(3)
            ready = client.get('/api/plugins/detector').json()
            self.assertTrue(ready['ready'])
            self.assertEqual(ready['downloaded_bytes'], len(DATA))
            enabled = client.put('/api/agent-plugins', headers=headers, json={'plugins':['region_detect']})
            self.assertEqual(enabled.status_code, 200, enabled.text)
            self.assertTrue(next(p for p in enabled.json()['plugins'] if p['id']=='region_detect')['enabled'])

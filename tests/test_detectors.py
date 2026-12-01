import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from slg_agent import detectors
from slg_agent.platform import Platform
from slg_agent.web import create_app

ROOT = Path(__file__).resolve().parents[1]


class DetectorDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.runtime = Path(self.temp.name) / 'runtime'
        self.folder = detectors.directory(self.runtime)

    def tearDown(self):
        self.temp.cleanup()

    def test_empty_folder_requires_model_install(self):
        status = detectors.status(self.runtime)
        self.assertTrue(status['deps']['ok'], 'this environment ships OpenCV')
        self.assertFalse(status['ready'])
        self.assertEqual(status['source'], 'none')
        self.assertIsNone(status['model'])

    def test_newest_weights_with_labels_sidecar_are_discovered(self):
        old = self.folder / 'old.onnx'
        old.write_bytes(b'0' * 32)
        new = self.folder / 'game-ui.onnx'
        new.write_bytes(b'1' * 64)
        (self.folder / 'labels.txt').write_text('button\nicon\nbubble\n', encoding='utf-8')
        found = detectors.discover(self.runtime)
        self.assertEqual(found['name'], 'game-ui.onnx')
        self.assertEqual(found['labels'], 'button, icon, bubble')
        status = detectors.status(self.runtime)
        self.assertFalse(status['ready'])
        self.assertEqual(status['source'], 'none')

    def test_json_labels_are_accepted(self):
        (self.folder / 'ui.onnx').write_bytes(b'x' * 16)
        (self.folder / 'ui-labels.json').write_text('["ok","close"]', encoding='utf-8')
        self.assertEqual(detectors.discover(self.runtime)['labels'], 'ok, close')

    def test_install_skips_pip_when_dependencies_exist(self):
        with patch('slg_agent.detectors._install_extra') as install, \
                patch('slg_agent.detectors.installed_model', return_value={'path':'managed.onnx'}):
            result = detectors.install(self.runtime, root=ROOT)
        self.assertFalse(install.called)
        self.assertEqual(result['status'], 'ready')
        self.assertEqual(result['source'], 'yolo')

    def test_install_failure_is_reported(self):
        with patch('slg_agent.detectors.dependencies', return_value={'ok': False, 'error': 'no cv2', 'opencv': '', 'numpy': ''}), \
                patch('slg_agent.detectors._install_extra', return_value=(False, 'pip exploded')):
            with self.assertRaises(Exception) as caught:
                detectors.install(self.runtime, root=ROOT)
        self.assertIn('pip exploded', str(caught.exception))

    def test_platform_rejects_unverified_discovered_model(self):
        platform = Platform(ROOT, self.runtime)
        try:
            self.assertFalse(platform.detector_status()['ready'])
            (detectors.directory(self.runtime) / 'ui.onnx').write_bytes(b'z' * 32)
            (detectors.directory(self.runtime) / 'labels.txt').write_text('button', encoding='utf-8')
            with self.assertRaisesRegex(Exception, '必须安装模型'):
                platform.set_agent_plugins(['region_detect'])
        finally:
            platform.close()


class DetectorAPITests(unittest.TestCase):
    def test_status_and_install_endpoints(self):
        with tempfile.TemporaryDirectory() as folder:
            app = create_app(ROOT, Path(folder))
            platform = app.state.platform
            with TestClient(app) as client:
                headers = {'X-Playops-Token': client.get('/api/bootstrap').json()['token']}
                status = client.get('/api/plugins/detector', headers=headers)
                self.assertEqual(status.status_code, 200)
                self.assertIn('deps', status.json())
                installed = client.post('/api/plugins/detector/install', headers=headers, json={'accepted':False})
                self.assertEqual(installed.status_code, 400, installed.text)
                enabled = client.put('/api/agent-plugins', headers=headers,
                                     json={'plugins': ['region_detect']})
                self.assertEqual(enabled.status_code, 400)
            platform.close()


if __name__ == '__main__':
    unittest.main()

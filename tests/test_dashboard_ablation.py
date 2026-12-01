import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient
from tools.dashboard_ablation import CASES, build_app

ROOT = Path(__file__).resolve().parents[1]


class DashboardAblationTests(unittest.TestCase):
    def test_each_case_preserves_planning_with_independent_state_and_no_device_input(self):
        with tempfile.TemporaryDirectory() as folder:
            for case, selector in CASES.items():
                with self.subTest(case=case):
                    app = build_app(ROOT, Path(folder) / case)
                    platform = app.state.platform
                    try:
                        with TestClient(app) as client:
                            page = client.get('/review/' + case)
                            self.assertEqual(page.status_code, 200)
                            if selector:
                                self.assertIn(selector + '{display:none!important}', page.text)
                            else:
                                self.assertNotIn('display:none!important', page.text)
                            headers = {'X-Playops-Token': client.get('/api/bootstrap').json()['token']}
                            result = client.post('/api/sessions/demo/agent/skill', headers=headers,
                                                 json={'skill': 'plan_tasks', 'goal': '规划今日任务'})
                            self.assertEqual(result.status_code, 200, result.text)
                            self.assertEqual([t['id'] for t in result.json()['tasks']], ['daily_rewards'])
                            self.assertEqual(platform.sessions['demo'].device.inner.actions, [])
                            self.assertFalse(platform.sessions['demo'].running)
                    finally:
                        platform.close()


if __name__ == '__main__':
    unittest.main()

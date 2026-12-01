import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from slg_agent.config import load_adapter
from slg_agent.device import DemoDevice
from slg_agent.errors import ConfigError, VisionError
from slg_agent.model import ModelClient
from slg_agent.platform import Platform, Session
from slg_agent.web import create_app
from tests.test_yolo_adapter import bundle

ROOT=Path(__file__).resolve().parents[1]


class PlannerModelTests(unittest.TestCase):
    def setUp(self):
        self.model=ModelClient('http://localhost:8000/v1','test')
        self.adapter=load_adapter(ROOT/'src/slg_agent/adapters/demo_slg.json')

    def test_empty_catalog_does_not_call_model(self):
        with patch.object(self.model,'complete') as complete:
            with self.assertRaisesRegex(ConfigError,'未配置自动化任务'):
                self.model.plan(replace(self.adapter,tasks=()),'领取奖励')
        complete.assert_not_called()

    def test_no_match_returns_empty_selection(self):
        with patch.object(self.model,'complete',return_value={'tasks':[]}):
            self.assertEqual(self.model.plan(self.adapter,'unavailable task'),[])

    def test_distinct_output_errors(self):
        cases=[({},'tasks 必须'),({'tasks':[{}]},'任务 ID'),({'tasks':['invented']},'未定义'),
               ({'tasks':['daily_rewards','daily_rewards']},'重复')]
        for output,message in cases:
            with self.subTest(output=output),patch.object(self.model,'complete',return_value=output):
                with self.assertRaisesRegex(VisionError,message):self.model.plan(self.adapter,'test')

    def test_known_ids_remain_unchanged(self):
        with patch.object(self.model,'complete',return_value={'tasks':['alliance_help','daily_rewards']}):
            self.assertEqual(self.model.plan(self.adapter,'test'),['alliance_help','daily_rewards'])


class PlannerAPITests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.runtime=Path(self.temp.name)
        self.app=create_app(ROOT,self.runtime)
        self.platform=self.app.state.platform
        self.config=dict(id='phone-test',name='Test',mode='adb',serial='test',account='test',adapter_id='android_manual')
        self.session=Session(self.platform,self.config,self.platform.adapters['android_manual'],DemoDevice())
        self.platform.sessions['phone-test']=self.session
        self.platform.settings['sessions'].append(self.config)
        self.adapter=bundle(self.runtime)
        self.platform.adapters[self.adapter.id]=self.adapter
        self.client=TestClient(self.app);self.client.__enter__()
        self.headers={'X-Playops-Token':self.client.get('/api/bootstrap').json()['token']}

    def tearDown(self):
        self.client.__exit__(None,None,None);self.temp.cleanup()

    def test_legacy_plan_endpoint_is_removed(self):
        self.assertEqual(self.client.post('/api/sessions/phone-test/plan', headers=self.headers,
                                          json={'goal': 'test'}).status_code, 404)

    def test_manual_session_has_actionable_error_before_model_request(self):
        self.session.detected_game = {'package': 'org.playops.game', 'game_name': 'Test'}
        with patch.object(self.platform,'model_client') as model:
            r=self.client.post('/api/sessions/phone-test/agent/skill',headers=self.headers,
                               json={'skill':'plan_tasks','goal':'test'})
        self.assertEqual(r.status_code,400)
        self.assertIn('没有可规划的任务目录',r.json()['error']);model.assert_not_called()
        self.assertFalse(self.session.planning)

    def test_rebind_enables_planning_and_persists(self):
        r=self.client.put('/api/sessions/phone-test/adapter',headers=self.headers,json={'adapter_id':'test_game'})
        self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(self.session.adapter.id,'test_game')
        settings=json.loads((self.runtime/'platform.json').read_text())
        self.assertEqual(settings['sessions'][0]['adapter_id'],'test_game')
        self.assertIs(self.session.device.inner.__class__,DemoDevice)
        with patch.object(self.platform,'model_client') as model:
            model.return_value.plan.return_value=['daily_rewards']
            r=self.client.post('/api/sessions/phone-test/agent/skill',headers=self.headers,
                               json={'skill':'plan_tasks','goal':'领取奖励'})
            self.assertEqual(r.status_code,200,r.text)
            self.assertEqual([t['id'] for t in r.json()['tasks']],['daily_rewards'])
        self.assertFalse(self.session.planning)

    def test_rebind_refuses_busy_platform_mismatch_and_demo(self):
        for field in ['running','planning','installing']:
            setattr(self.session,field,True)
            r=self.client.put('/api/sessions/phone-test/adapter',headers=self.headers,json={'adapter_id':'test_game'})
            self.assertEqual(r.status_code,409);setattr(self.session,field,False)
        self.assertEqual(self.client.put('/api/sessions/demo/adapter',headers=self.headers,json={'adapter_id':'test_game'}).status_code,400)
        self.assertEqual(self.client.put('/api/sessions/phone-test/adapter',headers=self.headers,json={'adapter_id':'demo_slg'}).status_code,400)
        self.platform.adapters['ios_test']=replace(self.adapter,id='ios_test',platform='ios')
        self.assertEqual(self.client.put('/api/sessions/phone-test/adapter',headers=self.headers,json={'adapter_id':'ios_test'}).status_code,400)
        self.assertEqual(self.session.adapter.id,'android_manual')

    def test_empty_plan_and_failed_plan_release_busy_flag(self):
        self.platform.set_session_adapter('phone-test','test_game')
        with patch.object(self.platform,'model_client') as model:
            model.return_value.plan.return_value=[]
            r=self.client.post('/api/sessions/phone-test/agent/skill',headers=self.headers,
                               json={'skill':'plan_tasks','goal':'test'})
            self.assertEqual(r.status_code,200,r.text)
            self.assertEqual(r.json()['tasks'],[])
            model.return_value.plan.side_effect=VisionError('test failure')
            self.assertEqual(self.client.post('/api/sessions/phone-test/agent/skill',headers=self.headers,
                                              json={'skill':'plan_tasks','goal':'test'}).status_code,400)
        self.assertFalse(self.session.planning)

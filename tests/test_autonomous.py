import io
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from slg_agent.adapter_generation import trace
from slg_agent.agent_memory import AgentMemory, agent_identity
from slg_agent.autonomous import (AutonomousAgent, annotate_regions, detect_panel_regions, infer_scope_request,
                                  model_frame, validate_decision, validate_skill)
from PIL import Image, ImageDraw

from slg_agent.device import DemoDevice, Frame
from slg_agent.errors import ConfigError, DeviceError, TaskError
from slg_agent.web import create_app

ROOT=Path(__file__).resolve().parents[1]


def settings(**extra):
    return dict(package='org.playops.test',minutes=1,max_actions=5,max_model_calls=5,
                allowed_risks=['navigation'],resume=True,dry_run=False,**extra)


def decision(label='每日任务',box=None,**extra):
    return dict(screen='主城',observation='截图中的任务入口',reason='进入任务列表',
                action=dict(type='tap',label=label,risk='navigation',confidence=.99,
                            box=list(box or DemoDevice.boxes['daily_tab'])),
                knowledge=[],**extra)


class NavigationCaptureTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.device = DemoDevice()
        self.device.foreground_package = lambda: 'org.playops.test'
        self.model = Mock()
        self.events = []
        self.agent = AutonomousAgent(self.device, self.path, '采集导航：查看任务', settings(
            navigation_capture=True, capture_title='查看任务', capture_daily=False,
            game_name='演示游戏', plugins=['mobile_use'], allowed_actions=['tap', 'back']),
            threading.Event(), model=self.model, emit=self.events.append)

    def test_capture_separates_preparation_and_records_replayable_route(self):
        self.device.state['screen'] = 'alliance'
        self.model.complete.side_effect = [
            dict(screen='活动列表', screen_context='target_game', observation='可见返回控件', capture_phase='prepare',
                 action=dict(type='back', risk='navigation', label='返回主城')),
            decision('打开任务列表', screen_context='target_game', capture_phase='route'),
            dict(screen='每日任务', screen_context='target_game', observation='显示每日任务列表',
                 capture_phase='route', done=True),
        ]
        result = self.agent.run()
        self.assertEqual(result['status'], 'completed', result)
        self.assertTrue(self.agent.mobile_use)
        self.assertEqual(self.model.complete.call_count, 3)
        self.assertEqual([action[0] for action in self.device.actions], ['back', 'tap'])
        with AgentMemory(self.path) as memory:
            task = memory.db.execute("SELECT id FROM assistant_tasks WHERE title='查看任务'").fetchone()
            _, actions, _ = trace(memory, task['id'])
            self.assertEqual([action.label for action in actions], ['打开任务列表'])
            self.assertEqual(memory.recent(1)[0]['screen'], '每日任务')

    def test_missing_screen_and_premature_completion_stop_at_three_calls(self):
        self.model.complete.side_effect = [
            {'task': {'title': '查看任务'}},
            dict(screen='每日任务', screen_context='target_game', observation='任务列表', capture_phase='route', done=True),
            dict(screen='每日任务', screen_context='target_game', observation='可见奖励', capture_phase='route',
                 action=dict(type='tap', label='领取奖励', risk='navigation', confidence=.99, box=[.1, .2, .3, .4])),
        ]
        result = self.agent.run()
        self.assertEqual(result['status'], 'failed')
        self.assertIn('连续 3 轮', result['reason'])
        self.assertEqual(self.model.complete.call_count, 3)
        self.assertEqual(self.events[-1]['actions'], 0)
        self.assertIn('界面未确认', [event.get('screen') for event in self.events])
        with AgentMemory(self.path) as memory:
            self.assertIsNone(memory.resumable_run())


class MemoryRAGTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.path=Path(self.temp.name)
        self.memory=AgentMemory(self.path/'a')
        self.run=self.memory.start_run('每日任务',{})
        self.step=self.memory.record_step(self.run,'主城','入口可见',{},'observation','a.jpg','b.jpg',[])

    def tearDown(self):
        self.memory.close();self.temp.cleanup()

    def test_knowledge_is_searchable_immediately_and_delete_retains_evidence(self):
        cid = self.memory.propose('每日任务入口', '从主城进入每日任务', self.step)
        self.assertEqual(self.memory.retrieve('每日任务 主城')[0]['id'], cid)
        self.memory.delete_knowledge(cid)
        self.assertEqual(self.memory.retrieve('每日任务'), [])
        self.assertEqual(self.memory.candidates(), [])
        self.assertEqual(self.memory.recent()[0]['id'], self.step)
        self.assertIsNone(self.memory.propose('每日任务入口', '从主城进入每日任务', self.step))

    def test_isolated_and_persistent(self):
        cid=self.memory.propose('每日任务','进入任务界面',self.step)
        with AgentMemory(self.path/'b') as other:
            self.assertEqual(other.retrieve('每日任务'),[])
            self.assertEqual(other.recent(),[])
        with AgentMemory(self.path/'a') as reopen:
            self.assertEqual(reopen.retrieve('每日任务')[0]['id'],cid)
            self.assertEqual(reopen.recent()[0]['id'],self.step)
        self.assertNotEqual(agent_identity('android','a','org.game'),agent_identity('android','b','org.game'))
        self.assertNotEqual(agent_identity('android','a','org.game'),agent_identity('android','a','org.other'))

    def test_dedup_and_source_validation(self):
        cid=self.memory.propose('任务','界面入口',self.step)
        self.assertEqual(cid,self.memory.propose('任务','界面入口',self.step))
        self.assertEqual(self.memory.stats()['documents'],1)
        with self.assertRaises(ConfigError):self.memory.propose('new','knowledge',999)

    def test_scope_approvals_are_visible_to_resume(self):
        run=self.memory.start_run('scope',{})
        self.memory.record_step(run,'授权','选择',
            {'type':'question','scope_risk':'combat','answer':{'decision':'allow'}},'answered','','',[],'')
        self.assertEqual(self.memory.approved_scope_risks(run),{'combat'})
        self.memory.update_run_settings(run,{'allowed_risks':['navigation','combat']})
        self.assertEqual(self.memory.latest_run()['settings']['allowed_risks'],['navigation','combat'])
        other=self.memory.start_run('scope all',{})
        self.memory.record_step(other,'授权','全部',
            {'type':'question','scope_risk':'combat','answer':{'decision':'allow_all'}},'answered','','',[],'')
        self.assertIn('*',self.memory.approved_scope_risks(other))

    def test_conversation_keeps_run_steps_evidence_and_knowledge(self):
        cid=self.memory.propose('每日任务入口','从主城进入每日任务',self.step)
        self.memory.record_step(self.run,'每日任务','任务列表可见',{},'observation','a.jpg','b.jpg',[cid])
        self.memory.finish(self.run,'completed','观察完成')
        messages=self.memory.conversation()
        self.assertEqual([m['kind'] for m in messages],['run','step','step','run_end'])
        self.assertEqual(messages[0]['goal'],'每日任务')
        self.assertEqual(messages[0]['steps'],2)
        self.assertEqual(messages[1]['proposals'][0]['title'],'每日任务入口')
        self.assertEqual(messages[2]['retrieved'][0]['title'],'每日任务入口')
        self.assertEqual(messages[3]['status'],'completed')
        self.assertEqual(messages[3]['reason'],'观察完成')
        self.assertNotIn('_order',messages[0])

    def test_unconfirmed_device_action_requires_resolution(self):
        self.memory.update_step(self.step,'uncertain','b.jpg','request interrupted')
        self.assertEqual(len(self.memory.unresolved()),1)
        self.memory.resolve_step(self.step,'not_applied','operator','checked phone')
        self.assertEqual(self.memory.unresolved(),[])


class AutonomousLoopTests(unittest.TestCase):
    def test_sparse_candidates_do_not_block_visible_target(self):
        for source,clickable in [('accessibility',True),('yolo',None)]:
            with self.subTest(source=source),tempfile.TemporaryDirectory() as folder:
                device=DemoDevice()
                model=Mock()
                model.complete.side_effect=[decision(),dict(screen='每日任务',observation='任务列表可见',
                                                          done=True,reason='任务列表已打开')]
                stop=threading.Event()
                agent=AutonomousAgent(device,folder,'查看每日任务',settings(plugins=['mobile_use','region_detect']),
                                      stop,model=model)
                regions=[dict(source=source,clickable=clickable,label='头像',box=[.7,.01,.9,.05],
                              bounds=[378,10,486,48])]
                with patch.object(agent,'_candidate_regions',return_value=regions), \
                        patch.object(stop,'wait',return_value=False):
                    result=agent.run()
                self.assertEqual(result['status'],'completed')
                self.assertEqual(device.state['screen'],'daily')
                self.assertEqual(len(device.actions),1)
                self.assertEqual(device.actions[0][0],'tap')
                self.assertEqual(model.complete.call_count,2)
                with AgentMemory(folder) as memory:
                    steps=memory.recent(10)
                self.assertIn('screen_changed',[step['outcome'] for step in steps])
                self.assertNotIn('decision_error',[step['outcome'] for step in steps])

    def test_stores_knowledge_and_reads_it_next_run(self):
        with tempfile.TemporaryDirectory() as folder:
            model=Mock();model.complete.side_effect=[decision(),dict(screen='每日任务',observation='任务界面可见',stop=True,reason='完成观察',
                knowledge=[dict(category='operation_guide',source_step=1,title='每日任务入口',body='主城每日任务按钮可用于进入任务列表')])]
            result=AutonomousAgent(DemoDevice(),folder,'了解每日任务',settings(),threading.Event(),model=model).run()
            self.assertEqual(model.complete.call_count,2)
            prompts=[json.loads(call.args[1]) for call in model.complete.call_args_list]
            self.assertEqual(prompts[0]['approved_knowledge'],[])
            self.assertEqual(prompts[1]['approved_knowledge'],[])
            self.assertTrue(prompts[1]['working_memory'])
            with AgentMemory(folder) as memory:
                self.assertGreater(memory.stats()['documents'],0)
                candidate=memory.candidates()[0]
            next_model=Mock();next_model.complete.return_value=dict(screen='主城',observation='主城可见',stop=True,reason='test')
            AutonomousAgent(DemoDevice(),folder,'了解每日任务',settings(),threading.Event(),model=next_model).run()
            prompt=json.loads(next_model.complete.call_args.args[1])
            self.assertEqual(prompt['approved_knowledge'][0]['id'],candidate['id'])
            self.assertTrue(prompt['working_memory'])
            self.assertEqual(result['status'],'stopped')

    def test_candidate_regions_are_published_for_the_human_overlay(self):
        with tempfile.TemporaryDirectory() as folder:
            device=DemoDevice()
            device.accessibility_nodes=lambda limit=80:[dict(text='每日任务',class_name='android.widget.Button',
                bounds=[40,180,240,260],clickable=True)]
            box=[40/540,180/960,240/540,260/960]
            events=[]
            model=Mock()
            def complete(*args):
                # Publication must precede the potentially slow model request.
                preview=events[-1]
                self.assertTrue(preview.get('candidate_regions'))
                self.assertTrue((Path(folder)/'region-previews'/(preview['region_frame']['id']+'.jpg')).is_file())
                return (decision('每日任务',box=box) if model.complete.call_count == 1 else
                        dict(screen='每日任务',observation='任务列表可见',stop=True,reason='完成'))
            model.complete.side_effect=complete
            original_tap=device.tap
            def tap(*args):
                # The preview must be cleared before the actual device changes.
                preview=next(event for event in reversed(events) if 'candidate_regions' in event)
                self.assertEqual(preview['candidate_regions'],[])
                self.assertIsNone(preview['region_frame'])
                original_tap(*args)
            device.tap=Mock(side_effect=tap)
            AutonomousAgent(device,folder,'查看每日任务',settings(),threading.Event(),model=model,
                            emit=events.append).run()
            published=[event for event in events if event.get('candidate_regions')]
            self.assertEqual(len(published),2)
            device.tap.assert_called_once()
            region=published[0]['candidate_regions'][0]
            self.assertEqual(region['id'],'R1')
            self.assertEqual(region['source'],'accessibility')
            self.assertEqual(region['label'],'每日任务')
            self.assertTrue(region['clickable'])
            counts=published[0]['region_counts']
            self.assertEqual((counts['accessibility'],counts['yolo']),(1,0))
            self.assertIn('panel',counts)
            self.assertGreater(published[0]['region_at'],0)

    def test_identical_candidate_regions_refresh_the_source_frame(self):
        with tempfile.TemporaryDirectory() as folder:
            events=[]
            agent=AutonomousAgent(DemoDevice(),folder,'观察',settings(),threading.Event(),
                                  model=Mock(),emit=events.append)
            regions=[dict(id='R1',source='accessibility',label='每日任务',box=[0,0,.1,.1],clickable=True)]
            frame=DemoDevice().screenshot()
            agent._publish_regions(regions,frame)
            first=events[-1]['region_frame']
            first_path=Path(folder)/'region-previews'/(first['id']+'.jpg')
            self.assertTrue(first_path.is_file())
            with Image.open(first_path) as image:
                self.assertEqual(image.size,(frame.width,frame.height))
            agent._clear_regions()
            source=io.BytesIO()
            Image.new('RGB',(frame.width,frame.height),(10,20,30)).save(source,'PNG')
            updated_frame=Frame(source.getvalue(),frame.width,frame.height)
            agent._publish_regions([dict(regions[0])],updated_frame)
            second=events[-1]['region_frame']
            self.assertNotEqual(first['id'],second['id'])
            self.assertFalse(first_path.exists())
            with Image.open(agent.region_preview_path) as image:
                self.assertTrue(all(abs(a-b)<=2 for a,b in zip(image.getpixel((100,100)),(10,20,30))))
            self.assertEqual(len(list((Path(folder)/'region-previews').glob('*.jpg'))),1)
            self.assertEqual(len([event for event in events if event.get('candidate_regions')]),2)
            agent._publish_regions([],frame)
            self.assertEqual(events[-1]['candidate_regions'],[])
            self.assertIsNone(events[-1]['region_frame'])

    def test_model_error_clears_candidate_preview(self):
        with tempfile.TemporaryDirectory() as folder:
            events=[]
            agent=AutonomousAgent(DemoDevice(),folder,'观察',settings(),threading.Event(),
                                  model=Mock(),emit=events.append)
            regions=[dict(source='yolo',label='按钮',box=[0,0,.1,.1],bounds=[0,0,54,96],clickable=None)]
            with patch.object(agent,'_candidate_regions',return_value=regions), \
                    patch.object(agent.model,'complete',side_effect=RuntimeError('model failed')):
                with self.assertRaisesRegex(RuntimeError,'model failed'):
                    agent._decision(DemoDevice().screenshot(),[],[],1,1)
            self.assertTrue(events[-2]['candidate_regions'])
            self.assertEqual(events[-1]['candidate_regions'],[])
            self.assertIsNone(events[-1]['region_frame'])

    def test_stop_after_model_does_not_send_action(self):
        with tempfile.TemporaryDirectory() as folder:
            stop=threading.Event();device=DemoDevice();model=Mock()
            def complete(*args):stop.set();return decision()
            model.complete.side_effect=complete
            result=AutonomousAgent(device,folder,'test',settings(),stop,model=model).run()
            self.assertEqual(device.actions,[])
            self.assertEqual(result['status'],'paused')

    def test_dry_run_never_sends_game_input(self):
        with tempfile.TemporaryDirectory() as folder:
            device=DemoDevice();model=Mock();model.complete.return_value=decision()
            opts=settings();opts.update(resume=False,dry_run=True)
            result=AutonomousAgent(device,folder,'test',opts,threading.Event(),model=model).run()
            self.assertEqual(device.actions,[])
            self.assertEqual(result['status'],'completed')
            with AgentMemory(folder) as memory:self.assertEqual(memory.recent()[0]['outcome'],'observation')

    def test_skill_call_is_recorded_as_experience_without_device_input(self):
        with tempfile.TemporaryDirectory() as folder:
            device=DemoDevice();skills=Mock()
            skills.describe.return_value=[{'name':'plan_tasks'}]
            skills.call.return_value=dict(skill='plan_tasks',goal='规划每日任务',
                                          tasks=[dict(id='daily_rewards',description='领取奖励')],
                                          summary='建议执行 1 项任务：daily_rewards')
            model=Mock();model.complete.side_effect=[
                dict(skill='plan_tasks',goal='规划每日任务',reason='先规划再操作'),
                dict(screen='主城',observation='主城可见',stop=True,reason='观察完成')]
            result=AutonomousAgent(device,folder,'帮我安排今日任务',settings(),threading.Event(),model=model,skills=skills).run()
            self.assertEqual(device.actions,[])
            skills.call.assert_called_once_with('plan_tasks','规划每日任务')
            prompt=json.loads(model.complete.call_args_list[0].args[1])
            self.assertEqual(prompt['skills'][0]['name'],'plan_tasks')
            with AgentMemory(folder) as memory:
                steps=memory.recent()
                skill_step=next(s for s in steps if s['action'].get('type')=='skill')
                self.assertEqual(skill_step['outcome'],'skill_result')
                self.assertIn('daily_rewards',skill_step['note'])
                conversation=memory.conversation()
                message=next(m for m in conversation if m['kind']=='step' and m['action'].get('type')=='skill')
                self.assertFalse(message['has_evidence'])
            self.assertEqual(result['status'],'stopped')
            with self.assertRaises(ConfigError):
                validate_skill(dict(skill='plan_tasks',goal='x',action={'type':'tap'}),{'plan_tasks'})
            with self.assertRaises(ConfigError):
                validate_skill(dict(skill='other',goal='x'),{'plan_tasks'})

    def test_device_failure_leaves_unconfirmed_intent(self):
        with tempfile.TemporaryDirectory() as folder:
            device=Mock(wraps=DemoDevice());device.tap.side_effect=DeviceError('transport lost')
            model=Mock();model.complete.return_value=decision()
            result=AutonomousAgent(device,folder,'test',settings(),threading.Event(),model=model).run()
            self.assertEqual(result['status'],'attention')
            with AgentMemory(folder) as memory:self.assertEqual(memory.unresolved()[0]['outcome'],'uncertain')

    def test_invalid_actions_are_rejected(self):
        for action in [dict(type='tap',risk='premium',label='buy',confidence=1,box=[0,0,1,1]),
                       dict(type='tap',risk='navigation',label='tap',confidence=1,box=[.5,.5,.1,.1]),
                       dict(type='swipe',risk='navigation',label='swipe',confidence=1,path=[0,0,2,1]),
                       dict(type='wait',risk='navigation',label='wait',confidence=float('nan')),
                       dict(type='tap',risk='navigation',label='tap',box=[.1,.1,.2,.2])]:
            with self.subTest(action=action),self.assertRaises(ConfigError):validate_decision({'action':action},['navigation'])
        self.assertEqual(validate_decision({'action':dict(type='wait',risk='navigation',label='wait')},['navigation'])['confidence'],1.0)
        self.assertEqual(validate_decision({'action':dict(type='back',risk='navigation',label='back')},['navigation'])['confidence'],1.0)

    def test_invalid_decision_retries_instead_of_failing(self):
        with tempfile.TemporaryDirectory() as folder:
            device=DemoDevice();model=Mock()
            bad=dict(screen='主城',observation='主城可见',reason='尝试点击',
                     action=dict(type='tap',label='点击',risk='navigation',confidence=.5,box=[.5,.5,.6,.6]))
            model.complete.side_effect=[bad,dict(screen='主城',observation='主城可见',stop=True,reason='完成')]
            result=AutonomousAgent(device,folder,'test',settings(),threading.Event(),model=model).run()
            self.assertEqual(result['status'],'stopped')
            self.assertIsNone(result['error'])
            self.assertEqual(device.actions,[])
            self.assertEqual(model.complete.call_count,2)
            with AgentMemory(folder) as memory:
                errors=[step for step in memory.recent() if step['outcome']=='decision_error']
                self.assertTrue(errors)
                self.assertIn('置信度',errors[0]['note'])
            prompt=json.loads(model.complete.call_args_list[1].args[1])
            self.assertTrue(any(step['outcome']=='decision_error' for step in prompt['working_memory']))

    def test_repeated_invalid_decisions_fail_only_after_watchdog_recovery(self):
        with tempfile.TemporaryDirectory() as folder:
            device=DemoDevice();model=Mock()
            bad=dict(screen='主城',observation='主城可见',reason='尝试点击',
                     action=dict(type='tap',label='点击',risk='navigation',confidence=.5,box=[.5,.5,.6,.6]))
            model.complete.return_value=bad
            opts=settings();opts['max_model_calls']=10
            result=AutonomousAgent(device,folder,'test',opts,threading.Event(),model=model).run()
            self.assertEqual(result['status'],'failed')
            self.assertIn('连续返回无效动作',result['reason'])
            self.assertIn('watchdog',result['error'])
            self.assertEqual(device.actions,[])
            self.assertEqual(model.complete.call_count,8)

    def test_knowledge_delete_in_parallel_does_not_block_the_model_choice(self):
        with tempfile.TemporaryDirectory() as folder:
            with AgentMemory(folder) as memory:
                run=memory.start_run('old',{});step=memory.record_step(run,'主城','入口',{},'observation','','',[])
                cid=memory.propose('每日任务','入口知识',step)
            model=Mock();inside=threading.Event();continue_model=threading.Event()
            def complete(*args):inside.set();continue_model.wait(3);return {'screen':'主城','stop':True,'reason':'test'}
            model.complete.side_effect=complete
            worker=threading.Thread(target=lambda:AutonomousAgent(DemoDevice(),folder,'每日任务',settings(),threading.Event(),model=model).run())
            worker.start();self.assertTrue(inside.wait(2))
            try:
                with AgentMemory(folder) as memory: memory.delete_knowledge(cid)
            finally:continue_model.set();worker.join(4)
            self.assertFalse(worker.is_alive())


class CandidateAnnotationTests(unittest.TestCase):
    def test_candidate_boxes_follow_resized_model_frames(self):
        for width,height in [(1080,1920),(1920,1080)]:
            with self.subTest(size=(width,height)):
                out=io.BytesIO()
                Image.new('RGB',(width,height),'black').save(out,'PNG')
                original=Frame(out.getvalue(),width,height)
                resized=model_frame(original)
                box=[.1,.6,.3,.7]
                region=dict(source='accessibility',clickable=True,box=box,
                            bounds=[round(box[0]*width),round(box[1]*height),
                                    round(box[2]*width),round(box[3]*height)])
                annotated=annotate_regions(resized,[region])
                self.assertEqual((annotated.width,annotated.height),(resized.width,resized.height))
                with Image.open(io.BytesIO(annotated.png)) as image:
                    self.assertEqual(image.getpixel((round(.1*image.width),round(.65*image.height))),
                                     (70,230,165))
                self.assertEqual(region['id'],'R1')


class SnapRegionTests(unittest.TestCase):
    """Real numbers from the emulator: 1080x1920, immersive cling button android:id/ok."""

    FRAME = (1080, 1920)
    GOT_IT = [835/1080, 436/1920, 1017/1080, 562/1920]

    def region(self, rid='R1', label='Got it', box=None, source='accessibility', clickable=True):
        return dict(id=rid, label=label, box=list(box or self.GOT_IT), source=source, clickable=clickable)

    def tap(self, box, label='关闭全屏提示'):
        return dict(type='tap', label=label, risk='navigation', confidence=.95, box=list(box))

    def test_offset_box_snaps_to_the_node_centre(self):
        action = self.tap([.75, .20, .95, .30])
        snapped = AutonomousAgent.snap_tap_region(action, [self.region()])
        self.assertEqual(snapped['box'], self.region()['box'])
        self.assertEqual(snapped['snapped'], 'R1')
        self.assertEqual(snapped['snap_source'], 'accessibility')
        self.assertEqual(snapped['snap_label'], 'Got it')
        self.assertGreater(snapped['snap_distance'], 0)
        self.assertEqual(action['box'], [.75, .20, .95, .30], 'the model box must not be mutated')

    def test_smallest_containing_node_wins(self):
        big = self.region('R1', 'dialog', [.6, .15, 1.0, .4])
        small = self.region('R2', 'Got it')
        snapped = AutonomousAgent.snap_tap_region(self.tap([.75, .20, .95, .30]), [big, small])
        self.assertEqual(snapped['snapped'], 'R2')

    def test_matching_label_outranks_size(self):
        tiny = self.region('R1', 'icon', [.84, .25, .87, .27])
        named = self.region('R2', 'Got it', [.8, .22, .95, .3])
        snapped = AutonomousAgent.snap_tap_region(self.tap([.84, .24, .9, .28], label='点击 Got it'), [tiny, named])
        self.assertEqual(snapped['snapped'], 'R2')

    def test_centre_outside_every_candidate_keeps_model_coordinates(self):
        action = self.tap([.1, .1, .2, .2])
        self.assertIs(AutonomousAgent.snap_tap_region(action, [self.region()]), action)

    def test_overlapping_candidate_does_not_move_a_tap_outside_its_bounds(self):
        action = self.tap([.7, .1, .9, .25])
        self.assertIs(AutonomousAgent.snap_tap_region(action, [self.region()]), action)

    def test_without_candidates_the_action_is_untouched(self):
        action = self.tap([.1, .1, .2, .2])
        self.assertIs(AutonomousAgent.snap_tap_region(action, []), action)

    def test_swipes_and_back_are_never_snapped(self):
        for action in (dict(type='swipe', label='翻页', risk='navigation', confidence=.9, path=[.1,.5,.9,.5], duration_ms=450),
                       dict(type='back', label='返回', risk='navigation', confidence=1)):
            self.assertIs(AutonomousAgent.snap_tap_region(action, [self.region()]), action)

    def test_yolo_candidates_can_be_snapped_too(self):
        yolo = self.region('R3', 'candidate', [.1, .1, .3, .3], source='yolo', clickable=None)
        snapped = AutonomousAgent.snap_tap_region(self.tap([.15, .15, .25, .25]), [yolo])
        self.assertEqual(snapped['snapped'], 'R3')
        self.assertEqual(snapped['snap_source'], 'yolo')

    def test_screen_sized_yolo_candidate_keeps_model_coordinates(self):
        yolo = self.region('R3', 'icon', [0, .007, .999, 1], source='yolo', clickable=None)
        action = self.tap([.89, .76, .95, .81], label='关闭联盟招募横幅')
        self.assertIs(AutonomousAgent.snap_tap_region(action, [yolo]), action)


def solid_frame(width, height, reverse=False):
    image = Image.new('RGB', (width, height), 'black')
    for x in range(width):
        shade = int(255*(x/(width-1) if reverse else 1-x/(width-1)))
        for y in range(height):
            image.putpixel((x, y), (shade, shade, shade))
    out = io.BytesIO()
    image.save(out, 'PNG')
    return Frame(out.getvalue(), width, height)


class PanelCandidateTests(unittest.TestCase):
    def panel_frame(self):
        image = Image.new('RGB', (120, 240), (30, 90, 40))
        draw = ImageDraw.Draw(image)
        draw.rectangle((10, 120, 110, 160), fill=(232, 226, 214))
        for x in range(20, 100, 12):
            draw.rectangle((x, 132, x+6, 148), fill=(40, 40, 40))
        out = io.BytesIO()
        image.save(out, 'PNG')
        return Frame(out.getvalue(), 120, 240)

    def test_panel_proposals_are_advisory_and_bounded(self):
        regions = detect_panel_regions(self.panel_frame())
        self.assertTrue(regions, 'a bright text panel must be proposed')
        for region in regions:
            self.assertEqual(region['source'], 'panel')
            self.assertIsNone(region['clickable'], 'panel boxes must never count as confirmed')
            self.assertEqual(len(region['box']), 4)
            self.assertTrue(0 <= region['box'][0] < region['box'][2] <= 1)
        self.assertLessEqual(len(regions), 8)

    def test_flat_frame_yields_no_panels(self):
        out = io.BytesIO()
        Image.new('RGB', (120, 240), (20, 20, 20)).save(out, 'PNG')
        self.assertEqual(detect_panel_regions(Frame(out.getvalue(), 120, 240)), [])

    def test_plugin_gates_the_detector(self):
        device = Mock()
        frame = self.panel_frame()
        device.screenshot.return_value = frame
        device.accessibility_nodes.return_value = []
        off = settings(plugins=['mobile_use'])
        on = settings(plugins=['mobile_use', 'region_detect'])
        with tempfile.TemporaryDirectory() as folder:
            without = AutonomousAgent(device, folder, '观察', off, threading.Event(), model=Mock())
            self.assertEqual(without._candidate_regions(frame), [])
            with_plugin = AutonomousAgent(device, folder, '观察', on, threading.Event(), model=Mock())
            self.assertTrue(with_plugin._candidate_regions(frame))


class DetectorFallbackTests(unittest.TestCase):
    def test_broken_yolo_keeps_nodes_and_reports_once(self):
        device = Mock()
        device.screenshot.return_value = DemoDevice().screenshot()
        device.accessibility_nodes.return_value = [
            dict(text='Got it', class_name='android.widget.Button', bounds=[40, 120, 240, 200], clickable=True)]
        events = []
        opts = settings(plugins=['mobile_use', 'region_detect'])
        opts.update(detector_model='/no/such/model.onnx', detector_labels='button')
        with tempfile.TemporaryDirectory() as folder:
            agent = AutonomousAgent(device, folder, '关闭提示', opts, threading.Event(),
                                    model=Mock(), emit=events.append)
            regions = agent._candidate_regions(device.screenshot())
            self.assertIn('Got it', [region['label'] for region in regions],
                          'nodes survive a broken detector, and panels are added as a fallback')
            self.assertIn('ONNX', agent.detector_error)
            self.assertEqual(len([event for event in events if event.get('detector_error')]), 1)
            agent._candidate_regions(device.screenshot())
            self.assertEqual(len([event for event in events if event.get('detector_error')]), 1,
                             'the warning must not repeat every decision')

    def test_no_detector_configured_never_reports_an_error(self):
        device = Mock()
        device.screenshot.return_value = DemoDevice().screenshot()
        device.accessibility_nodes.return_value = []
        with tempfile.TemporaryDirectory() as folder:
            agent = AutonomousAgent(device, folder, '观察', settings(plugins=['mobile_use']),
                                    threading.Event(), model=Mock(), emit=lambda event: None)
            self.assertEqual(agent._candidate_regions(device.screenshot()), [])
            self.assertIsNone(agent.detector_error)


class ProbeTapTests(unittest.TestCase):
    def device(self, hit_at=None):
        class ProbeDevice:
            def __init__(self):
                self.taps = []
                self.frames = [solid_frame(60, 120), solid_frame(60, 120, reverse=True)]
                self.changed = False
            def screenshot(self):
                return self.frames[1] if self.changed else self.frames[0]
            def tap(self, x, y):
                self.taps.append((x, y))
                if hit_at and abs(x-hit_at[0]) <= 4 and abs(y-hit_at[1]) <= 3:
                    self.changed = True
            def swipe(self, *args): raise AssertionError('probe must not swipe')
            def back(self): raise AssertionError('probe must not press back')
            def launch(self, package): raise AssertionError('probe must not launch')
        return ProbeDevice()

    def agent(self, device, **extra):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        opts = settings()
        opts.update(extra)
        return AutonomousAgent(device, folder.name, '关闭提示', opts, threading.Event(),
                               model=Mock(), emit=lambda event: None)

    def action(self, box=(.35, .35, .65, .65), risk='navigation'):
        return dict(type='tap', label='关闭提示', risk=risk, confidence=.95, box=list(box))

    def test_missed_centre_is_corrected_inside_the_box(self):
        # 60x120 frame, box (.35,.35,.65,.65): the model's centre is (30,60); the probe grid's
        # fourth point is one box-quarter lower -> (30,68).
        device = self.device(hit_at=(30, 68))
        agent = self.agent(device)
        probe = agent._probe_tap(self.action(), device.frames[0], 0, 5)
        self.assertEqual(probe['attempts'], 4)
        self.assertAlmostEqual(probe['point'][0], .5, places=3)
        self.assertAlmostEqual(probe['point'][1], .575, places=3, msg='probe points are screen-normalised')
        self.assertEqual(len(device.taps), 4)
        self.assertEqual(probe['frame'].png, device.frames[1].png)

    def test_probe_stops_at_the_first_hit(self):
        device = self.device(hit_at=(30, 51))
        agent = self.agent(device)
        probe = agent._probe_tap(self.action(), device.frames[0], 0, 5)
        self.assertEqual(probe['attempts'], 1, 'the first edge midpoint already worked')
        self.assertEqual(len(device.taps), 1)

    def test_probe_reports_a_total_miss_without_raising(self):
        device = self.device()
        agent = self.agent(device)
        probe = agent._probe_tap(self.action(), device.frames[0], 0, 5)
        self.assertIsNone(probe['point'])
        self.assertEqual(probe['attempts'], 4)

    def test_probe_is_skipped_for_risky_or_large_targets(self):
        device = self.device(hit_at=(30, 68))
        agent = self.agent(device)
        self.assertIsNone(agent._probe_tap(self.action(risk='reward'), device.frames[0], 0, 5))
        self.assertIsNone(agent._probe_tap(self.action(box=(0, 0, .9, .9)), device.frames[0], 0, 5))
        self.assertIsNone(agent._probe_tap(self.action(), device.frames[0], 5, 5), 'action budget exhausted')
        self.assertEqual(device.taps, [])
        dry = self.agent(device, dry_run=True)
        self.assertIsNone(dry._probe_tap(self.action(), device.frames[0], 0, 5))

    def test_run_loop_corrects_a_missed_tap_and_records_it(self):
        device = self.device(hit_at=(30, 68))
        miss = dict(type='tap', label='关闭提示', risk='navigation', confidence=.95, box=[.35, .35, .65, .65])
        model = Mock()
        model.complete.side_effect = [
            dict(screen='全屏提示', observation='教程气泡可见', action=dict(miss), knowledge=[]),
            dict(screen='加载中', observation='气泡已关闭', stop=True, reason='提示已处理'),
        ]
        with tempfile.TemporaryDirectory() as folder:
            result = AutonomousAgent(device, folder, '关闭提示', settings(), threading.Event(), model=model).run()
            self.assertEqual(result['status'], 'stopped')
            with AgentMemory(folder) as memory:
                steps = memory.recent()
            changed = [step for step in steps if step['outcome'] == 'screen_changed']
            self.assertTrue(changed, steps)
            self.assertIn('校正点命中', changed[0]['note'])
        self.assertEqual(len(device.taps), 5, 'one original tap plus four in-box probes')


class ScopeApprovalTests(unittest.TestCase):
    def test_detects_disallowed_risk_request(self):
        raw = dict(stop=True, screen='新手引导村庄',
                   observation='下一步要求部署法师攻击哥布林营地',
                   reason='风险类型为 combat；本轮 allowed_risks 仅包含 navigation、reward、alliance_help，需要你确认是否允许战斗部署后再继续。')
        self.assertEqual(infer_scope_request(raw, ['navigation', 'reward', 'alliance_help']), 'combat')
        self.assertIsNone(infer_scope_request(raw, ['navigation', 'combat']))
        self.assertIsNone(infer_scope_request(dict(stop=True, reason='需要你确认是否继续'),
                                              ['navigation']))
        self.assertIsNone(infer_scope_request(dict(stop=True, reason='需要你确认是否支付并允许 combat'),
                                              ['navigation']))
        action = dict(screen='x', action=dict(type='tap', risk='combat', label='部署',
                                              confidence=.95, box=[.1, .1, .2, .2]))
        self.assertEqual(infer_scope_request(action, ['navigation']), 'combat')

    def test_scope_approval_expands_allowed_risks_and_resumes(self):
        class Scripted:
            def __init__(self, frame):
                self.frame = frame
                self.taps = 0
                self.calls = 0
            def screenshot(self):
                self.calls += 1
                return self.frame
            def launch(self, *args): pass
            def tap(self, *args): self.taps += 1
            def swipe(self, *args): pass
            def back(self): pass
        out = io.BytesIO()
        Image.new('RGB', (24, 24), 'black').save(out, 'PNG')
        frame = Frame(out.getvalue(), 24, 24)
        device = Scripted(frame)
        model = Mock()
        model.complete.side_effect = [
            dict(stop=True, screen='新手引导村庄', observation='下一步需要部署法师攻击哥布林营地',
                 reason='风险类型为 combat；本轮 allowed_risks 仅包含 navigation、reward、alliance_help，需要你确认是否允许战斗部署后再继续。'),
            dict(screen='哥布林营地', observation='可以部署部队',
                 action=dict(type='tap', risk='combat', label='部署法师', confidence=.95,
                             box=[.2, .2, .3, .3])),
            dict(screen='哥布林营地', observation='完成', stop=True, reason='完成')]
        opts = settings(frame_settle_attempts=0)
        stop = threading.Event()
        with tempfile.TemporaryDirectory() as folder:
            agent = AutonomousAgent(device, folder, '完成教学战斗', opts, stop, model=model)
            worker = threading.Thread(target=agent.run, daemon=True)
            worker.start()
            step = None
            for _ in range(150):
                try:
                    with AgentMemory(folder, initialize=False) as memory:
                        rows = [item for item in memory.recent(8)
                                if item['action'].get('scope_risk') == 'combat']
                except Exception:
                    rows = []
                if rows:
                    step = rows[0]
                    break
                time.sleep(.05)
            if step is None:
                stop.set(); worker.join(2)
                self.fail('scope authorization was not requested')
            self.assertEqual(step['action']['type'], 'question')
            with AgentMemory(folder, initialize=False) as memory:
                memory.answer_question(step['id'], {'decision': 'allow'})
            worker.join(6)
            self.assertFalse(worker.is_alive())
            with AgentMemory(folder, initialize=False) as memory:
                combat = [item for item in memory.recent(10)
                          if item['action'].get('risk') == 'combat']
                self.assertTrue(combat)
                self.assertEqual(memory.question(step['id'])['action']['answer'], {'decision': 'allow'})
        self.assertIn('combat', opts['allowed_risks'])
        self.assertEqual(device.taps, 1)
        self.assertEqual(model.complete.call_count, 3)
        prompt = json.loads(model.complete.call_args_list[1].args[1])
        self.assertIn('combat', prompt['allowed_risks'])

    def test_scope_denied_stops_without_combat(self):
        out = io.BytesIO()
        Image.new('RGB', (24, 24), 'black').save(out, 'PNG')
        frame = Frame(out.getvalue(), 24, 24)
        class Scripted:
            def __init__(self): self.taps = 0
            def screenshot(self): return frame
            def launch(self, *args): pass
            def tap(self, *args): self.taps += 1
            def swipe(self, *args): pass
            def back(self): pass
        device = Scripted()
        model = Mock()
        model.complete.return_value = dict(stop=True, screen='新手引导村庄',
            reason='风险类型为 combat，需要你确认是否允许战斗部署后再继续。')
        opts = settings(frame_settle_attempts=0)
        stop = threading.Event()
        with tempfile.TemporaryDirectory() as folder:
            result = []
            worker = threading.Thread(target=lambda: result.append(
                AutonomousAgent(device, folder, '完成教学战斗', opts, stop, model=model).run()), daemon=True)
            worker.start()
            step = None
            for _ in range(150):
                try:
                    with AgentMemory(folder, initialize=False) as memory:
                        rows = [item for item in memory.recent(8) if item['action'].get('scope_risk') == 'combat']
                except Exception:
                    rows = []
                if rows:
                    step = rows[0]
                    break
                time.sleep(.05)
            if step is None:
                stop.set(); worker.join(2)
                self.fail('scope authorization was not requested')
            with AgentMemory(folder, initialize=False) as memory:
                memory.answer_question(step['id'], {'decision': 'deny'})
            worker.join(6)
            self.assertFalse(worker.is_alive())
            self.assertEqual(result[0]['status'], 'stopped')
            self.assertIn('未授权', result[0]['reason'])
            self.assertEqual(device.taps, 0)
            self.assertNotIn('combat', opts['allowed_risks'])


class CaptureRecoveryTests(unittest.TestCase):
    def test_screenshot_retries_transient_adb_failure(self):
        out = io.BytesIO()
        Image.new('RGB', (24, 24), 'black').save(out, 'PNG')
        frame = Frame(out.getvalue(), 24, 24)
        class Flaky:
            def __init__(self): self.calls = 0
            def screenshot(self):
                self.calls += 1
                if self.calls < 3:
                    raise DeviceError('ADB returned an invalid screenshot')
                return frame
        device = Flaky()
        events = []
        with tempfile.TemporaryDirectory() as folder:
            agent = AutonomousAgent(device, folder, 'test', settings(frame_settle_attempts=0),
                                    threading.Event(), emit=events.append)
            self.assertIs(agent._screenshot(), frame)
        self.assertEqual(device.calls, 3)
        self.assertTrue(any(event.get('phase') == '画面获取失败，正在重试' for event in events))

    def test_capture_only_uncertain_step_is_auto_resolved(self):
        with tempfile.TemporaryDirectory() as folder:
            app = create_app(ROOT, Path(folder))
            platform = app.state.platform
            session = platform.sessions['demo']
            aid = agent_identity('demo', 'demo-workbench', 'demo.slg')
            directory = platform.agents_directory / aid
            directory.mkdir(parents=True, exist_ok=True)
            evidence = directory / 'evidence' / 'run' / 'before.jpg'
            evidence.parent.mkdir(parents=True, exist_ok=True)
            Image.new('RGB', (540, 960), 'black').save(evidence, 'JPEG')
            with AgentMemory(directory) as memory:
                run = memory.start_run('capture', {})
                memory.record_step(run, '主城', '操作后截图失败',
                                   dict(type='tap', risk='navigation', label='点击', confidence=.95,
                                        box=[.1, .1, .2, .2]),
                                   'uncertain', 'evidence/run/before.jpg', '', [],
                                   'ADB returned an invalid screenshot')
                memory.finish(run, 'attention', '设备操作结果未确认')
                unresolved = memory.unresolved()
                self.assertEqual(len(unresolved), 1)
                platform._auto_resolve_capture(session, memory, unresolved)
                self.assertEqual(memory.unresolved(), [])
                with AgentMemory(directory) as reopened:
                    step = reopened.question(unresolved[0]['id'])
                    self.assertEqual(step['outcome'], 'confirmed')
                    self.assertTrue(step['note'].startswith('自动核实'))


class RepeatedTapTests(unittest.TestCase):
    def test_watchdog_adds_strict_correction_after_four_unresolved_cycles(self):
        out=io.BytesIO();Image.new('RGB',(24,24),'black').save(out,'PNG')
        frame=Frame(out.getvalue(),24,24)
        class Same:
            def screenshot(self): return frame
            def tap(self,*args): pass
            def swipe(self,*args): pass
            def back(self): pass
            def home(self): pass
        boxes=[[.01,.01,.03,.03],[.05,.01,.07,.03],[.09,.01,.11,.03]]
        model=Mock()
        decisions=[dict(screen='桌面',screen_context='launcher',observation='主屏',
            action=dict(type='tap',label=f'图标{i%3}',risk='navigation',confidence=.99,box=boxes[i%3]))
            for i in range(4)]
        decisions.append(dict(screen='桌面',screen_context='launcher',stop=True,reason='停止重复尝试'))
        model.complete.side_effect=decisions
        opts=settings(plugins=['mobile_use'],frame_settle_attempts=0,probe_after_miss=False)
        opts.update(max_actions=10,max_model_calls=10)
        with tempfile.TemporaryDirectory() as folder:
            agent=AutonomousAgent(Same(),folder,'启动目标游戏',opts,
                                  threading.Event(),model=model)
            result=agent.run()
        self.assertEqual(result['status'],'failed')
        self.assertEqual(model.complete.call_count,5)
        corrective=json.loads(model.complete.call_args_list[4].args[1])['watchdog_correction']
        self.assertIn('严格矫正',corrective['instruction'])
        self.assertIn('candidate_regions',corrective['instruction'])

    def test_repeated_no_change_tap_is_blocked(self):
        import io
        from PIL import Image
        out=io.BytesIO();Image.new('RGB',(24,24),'black').save(out,'PNG')
        frame=Frame(out.getvalue(),24,24)
        class Same:
            def __init__(self): self.taps=0
            def screenshot(self): return frame
            def tap(self,*a): self.taps+=1
            def swipe(self,*a): pass
            def back(self): pass
            def home(self): pass
            def launch(self,*a): pass
        device=Same(); model=Mock()
        model.complete.return_value=dict(screen='新手引导界面',observation='对话框',
            action=dict(type='tap',label='点击对话框继续',risk='navigation',confidence=.99,
                        box=[.01,.01,.03,.03]),knowledge=[])
        with tempfile.TemporaryDirectory() as folder:
            opts=settings(plugins=['mobile_use'],frame_settle_attempts=0,probe_after_miss=False)
            opts['max_model_calls']=10
            agent=AutonomousAgent(device,folder,'过新手关',opts,
                                  threading.Event(),model=model)
            result=agent.run()
            with AgentMemory(folder,initialize=False) as memory:
                recent=memory.recent(30)
        self.assertEqual(device.taps,2)
        self.assertEqual(result['status'],'failed')
        self.assertIn('重复点击',result['reason'])
        self.assertGreaterEqual(sum(1 for row in recent if row['outcome']=='decision_error'),3)

    def test_four_cycle_watchdog_triggers_on_repeated_loop(self):
        from slg_agent.autonomous import LoopWatchdog
        device=DemoDevice()
        watch=LoopWatchdog()
        with tempfile.TemporaryDirectory() as folder:
            from slg_agent.device import Frame
            out=io.BytesIO();Image.new('RGB',(24,24),'black').save(out,'PNG')
            frame=Frame(out.getvalue(),24,24)
            action=dict(type='tap',label='错误的应用图标',box=[.1,.1,.2,.2])
            self.assertEqual([watch.observe(frame,action,'no_visible_change','桌面') for _ in range(3)], [False]*3)
            self.assertTrue(watch.observe(frame,action,'no_visible_change','桌面'))
            watch.clear()
            self.assertFalse(watch.history)
        self.assertIsNotNone(device)


class UnsupportedHomeTests(unittest.TestCase):
    def test_home_is_blocked_before_device_when_capability_missing(self):
        import io
        from PIL import Image
        out=io.BytesIO();Image.new('RGB',(24,24),'black').save(out,'PNG')
        frame=Frame(out.getvalue(),24,24)
        class Same:
            def __init__(self): self.homes=0
            def screenshot(self): return frame
            def tap(self,*a): pass
            def swipe(self,*a): pass
            def back(self): pass
            def home(self): self.homes+=1
            def launch(self,*a): pass
        device=Same(); model=Mock()
        model.complete.return_value=dict(screen='桌面',observation='桌面',
            action=dict(type='home',label='回到桌面',risk='navigation'),knowledge=[])
        with tempfile.TemporaryDirectory() as folder:
            agent=AutonomousAgent(device,folder,'打开游戏',settings(plugins=['mobile_use'],frame_settle_attempts=0,
                                  device_capabilities=['screenshot','gesture','launch']),threading.Event(),model=model)
            result=agent.run()
            with AgentMemory(folder,initialize=False) as memory:
                recent=memory.recent(30)
        self.assertEqual(device.homes,0)
        self.assertEqual(result['status'],'stopped')
        self.assertTrue(any('不支持 home' in (row['note'] or '') for row in recent))

    def test_unsupported_action_is_failed_not_uncertain(self):
        import io
        from PIL import Image
        from slg_agent.errors import UnsupportedAction
        out=io.BytesIO();Image.new('RGB',(24,24),'black').save(out,'PNG')
        frame=Frame(out.getvalue(),24,24)
        class Same:
            def screenshot(self): return frame
            def tap(self,*a): pass
            def swipe(self,*a): pass
            def back(self): pass
            def home(self): raise UnsupportedAction('当前 App 版本不支持 home')
            def launch(self,*a): pass
        device=Same(); model=Mock()
        model.complete.side_effect=[
            dict(screen='桌面',observation='桌面',action=dict(type='home',label='回到桌面',risk='navigation'),knowledge=[]),
            dict(screen='桌面',observation='桌面',done=True,action=None,knowledge=[]),
        ]
        with tempfile.TemporaryDirectory() as folder:
            agent=AutonomousAgent(device,folder,'打开游戏',settings(plugins=['mobile_use'],frame_settle_attempts=0,
                                  device_capabilities=['home','screenshot','gesture','launch']),threading.Event(),model=model)
            result=agent.run()
            with AgentMemory(folder,initialize=False) as memory:
                recent=memory.recent(30)
        self.assertEqual(result['status'],'completed')
        self.assertTrue(any(row['outcome']=='failed' and '不支持 home' in (row['note'] or '') for row in recent))


class FrameSettleTests(unittest.TestCase):
    def frame(self, color):
        out = io.BytesIO()
        Image.new('RGB', (24, 24), color).save(out, 'PNG')
        return Frame(out.getvalue(), 24, 24)

    def options(self, **extra):
        opts = settings()
        opts.update(frame_settle_seconds=0, frame_settle_attempts=2, **extra)
        return opts

    def test_identical_frames_wait_before_calling_the_model(self):
        class Scripted:
            def __init__(self, frames):
                self.frames = frames
            def screenshot(self):
                frame = self.frames.pop(0) if len(self.frames) > 1 else self.frames[0]
                self.calls = getattr(self, 'calls', 0) + 1
                return frame
            def launch(self, *args): pass
            def tap(self, *args): pass
            def swipe(self, *args): pass
            def back(self): pass
        still = self.frame('black')
        device = Scripted([still])
        events = []
        model = Mock()
        model.complete.side_effect = [
            dict(screen='主城', observation='等待', action=dict(type='wait', risk='navigation', label='等待', duration_ms=100)),
            dict(screen='主城', observation='完成', stop=True, reason='完成')]
        with tempfile.TemporaryDirectory() as folder:
            AutonomousAgent(device, folder, 'test', self.options(), threading.Event(),
                            model=model, emit=events.append).run()
        self.assertEqual(model.complete.call_count, 2)
        self.assertEqual(device.calls, 6)
        self.assertTrue(any(event.get('phase') == '画面未变化，等待刷新' and event.get('settle_attempt') == 1
                            for event in events))

    def test_changed_frame_calls_the_model_without_waiting(self):
        class Scripted:
            def __init__(self, frames):
                self.frames = frames
            def screenshot(self):
                self.calls = getattr(self, 'calls', 0) + 1
                return self.frames.pop(0) if len(self.frames) > 1 else self.frames[0]
            def launch(self, *args): pass
            def tap(self, *args): pass
            def swipe(self, *args): pass
            def back(self): pass
        first, second = self.frame('black'), self.frame('white')
        device = Scripted([first, first, first, second])
        model = Mock()
        model.complete.side_effect = [
            dict(screen='主城', observation='等待', action=dict(type='wait', risk='navigation', label='等待', duration_ms=100)),
            dict(screen='主城', observation='完成', stop=True, reason='完成')]
        with tempfile.TemporaryDirectory() as folder:
            AutonomousAgent(device, folder, 'test', self.options(), threading.Event(), model=model).run()
        self.assertEqual(model.complete.call_count, 2)
        self.assertEqual(device.calls, 4)
        self.assertEqual(model.complete.call_args_list[1].args[2].png, second.png)


class AutonomousAPITests(unittest.TestCase):
    def test_demo_agent_without_task_adapter_and_knowledge_delete_api(self):
        with tempfile.TemporaryDirectory() as folder:
            app=create_app(ROOT,Path(folder));app.state.platform.sessions['demo'].device.demo_delay=0
            with TestClient(app) as client:
                token=client.get('/api/bootstrap').json()['token'];headers={'X-Playops-Token':token}
                body=dict(goal='了解主城与每日任务',package='demo.slg',max_actions=2,max_model_calls=3,minutes=.5,goal_mode=False)
                self.assertEqual(client.post('/api/sessions/demo/agent/start',json=body).status_code,403)
                r=client.post('/api/sessions/demo/agent/start',json=body,headers=headers)
                self.assertEqual(r.status_code,200,r.text);aid=r.json()['agent']['id']
                for _ in range(100):
                    d=client.get('/api/sessions/demo').json()
                    if not d['running']:break
                    time.sleep(.04)
                self.assertFalse(d['running'])
                knowledge=client.get('/api/agents/'+aid).json()
                self.assertGreater(knowledge['stats']['steps'],0)
                self.assertEqual(knowledge['candidates'],[])
                with AgentMemory(app.state.platform.agent_directory(aid)) as memory:
                    memory.propose('主城任务入口','从主城点击已验证的任务入口',knowledge['steps'][0]['id'],'operation_guide')
                    c=memory.candidates()[0]
                response=client.get('/api/agents/'+aid+'?query=主城').json()
                self.assertGreater(response['stats']['documents'],0)
                self.assertEqual(client.get(f'/api/agents/{aid}/evidence/{c["source_step"]}/before').status_code,200)
                chat=client.get(f'/api/agents/{aid}/conversation').json()
                kinds=[m['kind'] for m in chat['messages']]
                self.assertIn('run',kinds);self.assertIn('step',kinds)
                self.assertEqual(chat['stats']['steps'],knowledge['stats']['steps'])
                self.assertEqual(chat['profile']['package'],'demo.slg')
                self.assertEqual(client.get('/api/agents/invalid/conversation').status_code,400)
                self.assertEqual(client.get('/api/agents/invalid').status_code,400)
                self.assertEqual(client.get('/api/agents').json()['agents'][0]['id'],aid)
                delete_url = f'/api/agents/{aid}/knowledge/{c["id"]}'
                self.assertEqual(client.delete(delete_url).status_code, 403)
                self.assertEqual(client.delete(delete_url, headers=headers).status_code, 200)
                self.assertEqual(client.get('/api/agents/'+aid+'?query=主城').json()['knowledge'], [])
                self.assertEqual(client.get(f'/api/agents/{aid}/evidence/{c["source_step"]}/before').status_code, 200)
                self.assertFalse(app.state.platform.sessions['demo'].running)

    def test_task_planning_skill_is_recorded_in_assistant_memory(self):
        with tempfile.TemporaryDirectory() as folder:
            app=create_app(ROOT,Path(folder));platform=app.state.platform
            model=Mock();model.plan.return_value=['daily_rewards','alliance_help']
            with TestClient(app) as client:
                headers={'X-Playops-Token':client.get('/api/bootstrap').json()['token']}
                with patch.object(platform,'model_client',return_value=model):
                    r=client.post('/api/sessions/demo/agent/skill',headers=headers,
                                  json={'skill':'plan_tasks','goal':'领取奖励并帮助盟友'})
                self.assertEqual(r.status_code,200,r.text)
                data=r.json()
                self.assertEqual([t['id'] for t in data['tasks']],['daily_rewards','alliance_help'])
                self.assertEqual(data['summary'],'建议执行 2 项任务：daily_rewards、alliance_help')
                with AgentMemory(platform.agent_directory(data['agent'])) as memory:
                    conversation=memory.conversation()
                    skill=next(m for m in conversation if m['kind']=='step' and m['action'].get('type')=='skill')
                    self.assertEqual(skill['action']['skill'],'plan_tasks')
                    self.assertEqual(skill['outcome'],'skill_result')
                    self.assertFalse(skill['has_evidence'])
                    self.assertEqual(memory.latest_run()['status'],'completed')
                with patch.object(platform,'model_client',return_value=model):
                    r=client.post('/api/sessions/demo/agent/skill',headers=headers,
                                  json={'skill':'unknown','goal':'test'})
                self.assertEqual(r.status_code,400)
                self.assertIn('未知',r.json()['error'])

    def test_separate_vision_model_secret_not_returned(self):
        with tempfile.TemporaryDirectory() as folder:
            with TestClient(create_app(ROOT,Path(folder))) as client:
                headers={'X-Playops-Token':client.get('/api/bootstrap').json()['token']}
                r=client.put('/api/agent-model',headers=headers,json=dict(base_url='http://localhost:9988/v1',name='vision-test',api_key='private-agent-secret'))
                self.assertEqual(r.status_code,200)
                self.assertNotIn('private-agent-secret',client.get('/api/bootstrap').text)
                self.assertNotIn('private-agent-secret',client.get('/api/agents').text)

class AgentRecoveryTests(unittest.TestCase):
    def test_resume_reuses_goal_with_saved_knowledge(self):
        with tempfile.TemporaryDirectory() as folder:
            app=create_app(ROOT,Path(folder));platform=app.state.platform
            platform.sessions['demo'].device.demo_delay=0
            with TestClient(app) as client:
                headers={'X-Playops-Token':client.get('/api/bootstrap').json()['token']}
                body=dict(goal='先前目标',max_actions=1,max_model_calls=2,minutes=.5,goal_mode=False)
                r=client.post('/api/sessions/demo/agent/start',headers=headers,json=body)
                aid=r.json()['agent']['id']
                for _ in range(100):
                    if not platform.sessions['demo'].running:break
                    time.sleep(.02)
                with AgentMemory(platform.agent_directory(aid)) as memory:
                    prior=memory.latest_run()
                    memory.propose('目标入口','已观察的页面入口',memory.recent()[0]['id'],'operation_guide')
                    self.assertGreater(memory.stats()['documents'],0)
                r=client.post('/api/sessions/demo/agent/start',headers=headers,json={'resume':True,'goal_mode':False})
                self.assertEqual(r.status_code,200,r.text)
                self.assertEqual(r.json()['agent']['goal'],'先前目标')
                for _ in range(100):
                    if not platform.sessions['demo'].running:break
                    time.sleep(.02)
                with AgentMemory(platform.agent_directory(aid)) as memory:
                    self.assertEqual(memory.latest_run()['parent_id'],prior['id'])
                    self.assertGreaterEqual(memory.stats()['runs'],2)

    def test_unresolved_intent_prevents_repeat_until_resolved(self):
        with tempfile.TemporaryDirectory() as folder:
            app=create_app(ROOT,Path(folder));platform=app.state.platform
            aid=agent_identity('demo','demo-workbench','demo.slg')
            with AgentMemory(platform.agents_directory/aid) as memory:
                run=memory.start_run('goal',settings());step=memory.record_step(run,'主城','事实',{},'pending','','',[])
            with TestClient(app) as client:
                headers={'X-Playops-Token':client.get('/api/bootstrap').json()['token']}
                r=client.post('/api/sessions/demo/agent/start',headers=headers,json={'goal':'test'})
                self.assertEqual(r.status_code,409)
                self.assertIn('未确认',r.json()['error'])
                r=client.post(f'/api/agents/{aid}/steps/{step}/resolve',headers=headers,json={'outcome':'not_applied','reviewer':'human','reason':'verified'})
                self.assertEqual(r.status_code,200)
                r=client.post('/api/sessions/demo/agent/start',headers=headers,json={'goal':'test','dry_run':True})
                self.assertEqual(r.status_code,200)

    def test_recall_finds_older_episodes_separately_from_knowledge(self):
        with tempfile.TemporaryDirectory() as folder:
            with AgentMemory(folder) as memory:
                run=memory.start_run('goal',{})
                first=memory.record_step(run,'每日任务','任务入口',{},'observation','','',[])
                cid=memory.propose('任务入口','已观察的知识',first)
                for i in range(12):memory.record_step(run,'联盟','帮助入口',{},'observation','','',[])
                recalled=memory.recall('每日任务')
                self.assertEqual(recalled[0]['id'],first)
                self.assertNotIn('已观察的知识',json.dumps(recalled,ensure_ascii=False))
                self.assertEqual(memory.retrieve('任务')[0]['id'],cid)

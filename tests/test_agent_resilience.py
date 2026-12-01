import io
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock

from PIL import Image

from slg_agent.agent_memory import AgentMemory
from slg_agent.autonomous import AutonomousAgent, detect_yolo_regions
from slg_agent.device import ADBDevice, Frame
from slg_agent.errors import ConfigError
from slg_agent.platform import Platform

ROOT=Path(__file__).resolve().parents[1]


def frame():
    image=Image.new('RGB',(24,48),'black');out=io.BytesIO();image.save(out,'PNG')
    return Frame(out.getvalue(),24,48)


class AccessibilityRegionTests(unittest.TestCase):
    def test_clickable_nodes_are_parsed_and_bounded(self):
        device=object.__new__(ADBDevice)
        device._run=Mock(side_effect=[b'dumped',b'''<?xml version="1.0"?><hierarchy>
          <node clickable="true" text="Game" class="Icon" bounds="[10,20][110,120]"/>
          <node clickable="false" text="Skip" bounds="[0,0][20,20]"/>
          <node clickable="true" content-desc="Settings" bounds="[120,20][220,120]"/>
        </hierarchy>'''])
        nodes=device.accessibility_nodes(limit=1)
        self.assertEqual(len(nodes),1)
        self.assertEqual(nodes[0]['text'],'Game')
        self.assertEqual(nodes[0]['bounds'],[10,20,110,120])
        self.assertEqual(device._run.call_args_list[0].args,
                         ('shell','uiautomator','dump','/sdcard/window.xml'))

    def test_yolo_is_optional_and_invalid_paths_are_rejected(self):
        self.assertEqual(detect_yolo_regions(frame(),''),[])
        with self.assertRaises(ConfigError):detect_yolo_regions(frame(),'/no/such/model.onnx')

    def test_candidates_snap_containing_taps_without_restricting_other_targets(self):
        action={'type':'tap','label':'开始游戏','box':[.15,.15,.25,.25]}
        candidate=[dict(id='R1',source='accessibility',clickable=True,label='开始游戏',box=[.1,.1,.3,.3])]
        snapped=AutonomousAgent.snap_tap_region(action,candidate)
        self.assertEqual(snapped['snapped'],'R1')
        self.assertEqual(snapped['box'],[.1,.1,.3,.3])
        self.assertEqual(action['box'],[.15,.15,.25,.25])
        for source,clickable in [('accessibility',True),('yolo',None)]:
            with self.subTest(source=source):
                outside=[dict(source=source,clickable=clickable,box=[.5,.5,.9,.9])]
                self.assertIs(AutonomousAgent.snap_tap_region(action,outside),action)


class ContextCompressionTests(unittest.TestCase):
    def test_older_steps_are_summarized_persisted_and_slid_out(self):
        with tempfile.TemporaryDirectory() as folder, AgentMemory(folder) as memory:
            run=memory.start_run('goal',{})
            model=Mock();model.complete.return_value={'summary':'已确认：第 1 步进入设置；当前需确认保存按钮。'}
            agent=AutonomousAgent(Mock(),folder,'goal',dict(context_window=1024,plugins=[]),threading.Event(),model=model)
            agent.memory=memory
            recent=[dict(id=i,screen='界面',observation='已观察的操作证据',action={'type':'tap'},outcome='screen_changed') for i in range(1,16)]
            agent.settings['context_window']=32768
            recent[0]['observation'] = '证' * 25000
            compact=agent._compact_context(memory,run,recent)
            saved=memory.latest_context_summary(run)
            self.assertIn('已确认',saved['summary'])
            self.assertEqual(len(compact),15)
            self.assertEqual(compact[0]['outcome'],'compressed_memory')
            self.assertEqual(compact[-1]['id'],15)
            self.assertEqual(saved['through_step'],1)
            unchanged=agent._compact_context(memory,run,[dict(id=16,screen='x',observation='short')])
            self.assertEqual(unchanged[0]['observation'],saved['summary'])
            self.assertEqual(model.complete.call_count,1)
            next_run=memory.start_run('different goal',{})
            inherited=agent._compact_context(memory,next_run,[dict(id=17,screen='y',observation='short')])
            self.assertEqual(inherited[0]['observation'],'short')
            resumed_run=memory.start_run('goal',{},parent_id=run)
            resumed=agent._compact_context(memory,resumed_run,[dict(id=18,screen='z',observation='short')])
            self.assertEqual(resumed[0]['observation'],saved['summary'])

    def test_single_oversized_recent_step_is_compacted(self):
        with tempfile.TemporaryDirectory() as folder, AgentMemory(folder) as memory:
            run=memory.start_run('goal',{})
            model=Mock();model.complete.return_value={'summary':'压缩的长步骤摘要'}
            agent=AutonomousAgent(Mock(),folder,'goal',dict(context_window=1024,plugins=[]),threading.Event(),model=model)
            agent.memory=memory
            recent=[dict(id=1,screen='界面',observation='较长事实。'*1000,outcome='screen_changed')]
            compact=agent._compact_context(memory,run,recent)
            self.assertEqual(compact[0]['outcome'],'compressed_memory')
            self.assertEqual(compact[0]['observation'],'压缩的长步骤摘要')

    def test_before_action_evidence_path_is_validated(self):
        with tempfile.TemporaryDirectory() as folder, AgentMemory(folder) as memory:
            run=memory.start_run('goal',{})
            step=memory.record_step(run,'screen','observation',{'type':'tap'},'screen_changed','','',[])
            path=Path(folder)/'evidence'/run/f'{step:04d}-before-action.jpg'
            path.parent.mkdir(parents=True)
            path.write_bytes(b'image evidence')
            self.assertEqual(memory.evidence(step,'before-action'),path.resolve())
            with self.assertRaises(ConfigError):memory.evidence(step+1,'before-action')


class ModelConfigurationTests(unittest.TestCase):
    def test_context_window_is_saved_and_validated(self):
        with tempfile.TemporaryDirectory() as folder:
            platform=Platform(ROOT,Path(folder))
            try:
                with self.assertRaises(ConfigError):platform.set_agent_model('http://localhost/v1','test','',100)
                platform.set_agent_model('http://localhost/v1','test','secret',8192)
                public=platform.agent_model_public()
                self.assertEqual(public['context_window'],8192)
                self.assertNotIn('secret',str(public))
                platform.set_agent_model('http://localhost/v1','test','',1_000_000)
                self.assertEqual(platform.agent_model_public()['context_window'],1_000_000)
                with self.assertRaises(ConfigError):platform.set_agent_model('http://localhost/v1','test','',1_000_001)
            finally:platform.close()

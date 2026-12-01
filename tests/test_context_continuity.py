import json
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from slg_agent.agent_memory import AgentMemory
from slg_agent.autonomous import AutonomousAgent
from slg_agent.errors import ConfigError
from tests.test_assistant_updates import options, finished
from tests.test_screen_memory import frame


class ContextContinuityTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.memory = AgentMemory(self.folder)
        self.addCleanup(self.memory.close)
        self.run = self.memory.start_run('进入设置', options())
        self.model = Mock()
        self.model.complete.return_value = {'summary': '已确认入口，设置待核对。'}
        self.events = []
        self.agent = AutonomousAgent(Mock(), self.folder, '进入设置', options(context_window=32768),
                                     threading.Event(), model=self.model, emit=self.events.append)

    def record(self, run=None, observation='入口可见'):
        return self.memory.record_step(run or self.run, '页面', observation,
                                       {'type':'back', 'label':'返回'}, 'screen_changed', '', '', [])

    def compact(self):
        return self.agent._compact_context(self.memory, self.run, self.memory.uncompressed_context(self.run))

    def test_short_records_are_not_compacted_by_count(self):
        ids = [self.record() for _ in range(11)]
        result = self.compact()
        self.assertEqual([item['id'] for item in result], ids)
        ids.extend(self.record() for _ in range(8))
        self.assertEqual([item['id'] for item in self.compact()], ids)
        self.model.complete.assert_not_called()
        self.assertIsNone(self.memory.latest_context_summary(self.run))

    def test_length_trigger_summarizes_a_contiguous_prefix(self):
        ids = [self.record(observation='证' * 3000) for _ in range(11)]
        result = self.compact()
        request = json.loads(self.model.complete.call_args.args[1])
        count = len(request['older_steps'])
        self.assertGreater(count, 0)
        self.assertEqual([item['id'] for item in request['older_steps']], ids[:count])
        self.assertEqual([item['id'] for item in result[1:]], ids[count:])
        self.assertEqual(self.memory.latest_context_summary(self.run)['through_step'], ids[count-1])
        self.assertEqual(self.memory.db.execute('SELECT COUNT(*) FROM steps').fetchone()[0],11)
        self.compact()
        self.assertEqual(self.model.complete.call_count,1)
        ids.extend(self.record(observation='证' * 3000) for _ in range(8))
        self.compact()
        request = json.loads(self.model.complete.call_args.args[1])
        self.assertEqual([item['id'] for item in request['older_steps']], ids[count:count+len(request['older_steps'])])
        self.assertIn('已确认入口', request['previous_summary'])

    def test_large_backlog_is_read_oldest_first_without_skipping_steps(self):
        ids = [self.record(observation='证' * 3000) for _ in range(151)]
        seen = []
        for _ in range(len(ids)):
            pending = self.memory.uncompressed_context(self.run)
            self.assertEqual(pending[0]['id'], ids[len(seen)])
            self.agent._compact_context(self.memory, self.run, pending)
            request = json.loads(self.model.complete.call_args.args[1])
            seen.extend(item['id'] for item in request['older_steps'])
            if not self.agent.context_pending:
                break
        else:
            self.fail('Context compaction did not converge')
        self.assertEqual(seen, ids[:len(seen)])
        self.assertEqual([r['id'] for r in self.memory.uncompressed_context(self.run)],ids[len(seen):])
        calls = self.model.complete.call_count
        self.compact()
        self.assertEqual(self.model.complete.call_count, calls)

    def test_large_record_and_output_are_bounded_without_skipping_prefix(self):
        self.agent.settings['context_window']=1024
        first=self.record(observation='入口证据。'*6000)
        self.record()
        self.model.complete.return_value={'summary':'已确认入口。'*6000}
        result=self.compact()
        request=json.loads(self.model.complete.call_args.args[1])
        self.assertEqual([r['id'] for r in request['older_steps']],[first])
        self.assertIn('record_excerpt',request['older_steps'][0])
        self.assertLessEqual(self.agent._estimate_tokens(self.model.complete.call_args.args[1]),int(1024*.6))
        self.assertLessEqual(self.agent._estimate_tokens(result[0]['observation']),int(1024*.2))
        self.assertEqual(self.memory.latest_context_summary(self.run)['summary'],result[0]['observation'])

    def test_invalid_summary_keeps_cursor_and_original_records(self):
        ids=[self.record(observation='证' * 3000) for _ in range(11)]
        self.model.complete.return_value={'summary':''}
        with self.assertRaises(ConfigError):self.compact()
        self.assertIsNone(self.memory.latest_context_summary(self.run))
        self.assertEqual([r['id'] for r in self.memory.uncompressed_context(self.run)],ids)

    def test_resume_inherits_summary_but_new_goal_and_subagent_are_isolated(self):
        ids=[self.record(observation='证' * 3000) for _ in range(11)]
        self.compact()
        pending = [r['id'] for r in self.memory.uncompressed_context(self.run)]
        through = self.memory.latest_context_summary(self.run)['through_step']
        self.memory.finish(self.run,'paused','暂停')
        resumed=self.memory.start_run('进入设置',options(resume=True),self.run)
        own=self.record(resumed)
        child=self.memory.start_run('检查子页面',options(is_subagent=True),resumed)
        child_step=self.record(child)
        fresh=self.memory.start_run('新目标',options())
        self.assertEqual([r['id'] for r in self.memory.uncompressed_context(resumed)],pending+[own])
        self.assertEqual([r['id'] for r in self.memory.uncompressed_context(child,inherit=False)],[child_step])
        self.assertEqual(self.memory.uncompressed_context(fresh),[])
        inherited=self.memory.conversation_context(fresh)
        self.assertTrue(any('已确认入口' in item['context_summary'] for item in inherited))
        with AgentMemory(self.folder) as reopened:
            self.assertEqual(reopened.latest_context_summary(resumed)['through_step'],through)

    def test_sensitive_question_values_are_redacted_in_compression_input(self):
        step=self.memory.record_step(self.run,'登录','填写手机号',
            {'type':'question','fields':[{'id':'phone','type':'text','label':'手机号','purpose':'phone_number'}],
             'answer':{'phone':'13800138000'}},'answered','','',[])
        context=self.memory.uncompressed_context(self.run)
        self.assertEqual(context[0]['id'],step)
        self.assertNotIn('13800138000',json.dumps(context))

    def test_demo_can_compact_without_model_calls(self):
        for _ in range(11):self.record(observation='证' * 3000)
        self.agent.demo=True
        self.agent.model=None
        self.compact()
        self.assertEqual(self.agent.context_compactions,1)
        self.assertEqual(self.agent.context_model_calls,0)

    def test_run_compacts_resumed_backlog_before_decision_and_accounts_budget(self):
        ids=[self.record(observation='证' * 3000)]+[self.record() for _ in range(20)]
        self.memory.finish(self.run,'paused','暂停')
        def response(system,prompt,*args):
            data=json.loads(prompt)
            if 'older_steps' in data:return {'summary':'入口已核对，设置待完成。'}
            self.assertEqual(data['working_memory'][0]['outcome'],'compressed_memory')
            self.assertEqual([row['id'] for row in data['working_memory'][1:]],ids[1:])
            return finished()
        self.model.complete.side_effect=response
        device=Mock(screenshot=Mock(return_value=frame()))
        stop=threading.Event()
        agent=AutonomousAgent(device,self.folder,'进入设置',
            options(resume=True,resume_run_id=self.run,goal_mode=True,max_model_calls=1,context_window=4096),
            stop,model=self.model,emit=self.events.append)
        with patch.object(stop,'wait',return_value=False):result=agent.run()
        self.assertEqual(result['status'],'completed')
        self.assertEqual(self.model.complete.call_count,2)
        self.assertTrue(any(e.get('goal_segment')==1 for e in self.events))
        device.tap.assert_not_called()


if __name__=='__main__':unittest.main()

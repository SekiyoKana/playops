import json
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from slg_agent.agent_memory import AgentMemory
from slg_agent.autonomous import AutonomousAgent
from tests.test_assistant_updates import finished, options, tap
from tests.test_screen_memory import frame


class CompactionRegressionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.memory = AgentMemory(self.folder)
        self.addCleanup(self.memory.close)
        self.run = self.memory.start_run('进入设置', options())
        self.events = []
        self.model = Mock()
        self.stop = threading.Event()
        self.device = Mock(screenshot=Mock(return_value=frame()))

    def record(self, count, observation='入口可见'):
        return [self.memory.record_step(self.run, '页面', observation,
                {'type': 'back', 'label': '返回'}, 'screen_changed', '', '', [])
                for _ in range(count)]

    def agent(self, **settings):
        return AutonomousAgent(self.device, self.folder, '进入设置',
            options(resume=True, resume_run_id=self.run, goal_mode=True,
                    frame_settle_attempts=2, frame_settle_seconds=0, **settings),
            self.stop, model=self.model, emit=self.events.append)

    def test_backlog_compaction_does_not_wait_for_frames_or_change_history(self):
        ids = self.record(151)
        self.memory.finish(self.run, 'paused', '暂停')
        original = [tuple(row) for row in self.memory.db.execute('SELECT * FROM steps ORDER BY id')]
        conversation = self.memory.conversation(60)
        summarized, decisions = [], []

        def complete(system, prompt, *args):
            data = json.loads(prompt)
            if 'older_steps' in data:
                self.device.screenshot.assert_not_called()
                summarized.extend(item['id'] for item in data['older_steps'])
                return {'summary': '旧操作已核对，当前需要打开设置。'}
            decisions.append(data)
            if len(decisions) == 1:
                return dict(screen='页面', observation='返回上一页',
                            action=dict(type='back', label='返回', risk='navigation'))
            return finished()

        self.model.complete.side_effect = complete
        with patch.object(self.stop, 'wait', return_value=False):
            result = self.agent(context_window=8192).run()
        self.assertEqual(result['status'], 'completed', result.get('error'))
        self.assertGreater(len(summarized), 0)
        self.assertEqual(summarized, ids[:len(summarized)])
        self.assertEqual([row['id'] for row in decisions[0]['working_memory'][1:]], ids[len(summarized):])
        self.device.back.assert_called_once()
        self.assertGreater(sum('上下文已压缩' == e.get('phase') for e in self.events), 0)
        settling = [e for e in self.events if e.get('settle_attempt')]
        self.assertEqual(len(settling), 2)
        self.assertTrue(all(e['actions'] == 1 for e in settling))
        self.assertEqual(original, [tuple(row) for row in self.memory.db.execute(
            'SELECT * FROM steps WHERE run_id=? ORDER BY id', (self.run,))])
        after = self.memory.conversation(60)
        old_messages = {self.message_key(m): m for m in conversation}
        for message in after:
            if self.message_key(message) in old_messages:
                self.assertEqual(message, old_messages[self.message_key(message)])

    @staticmethod
    def message_key(message):
        return message['kind'], message.get('step_id', message['run_id'])

    def test_multiple_batches_advance_without_screenshots_between_them(self):
        ids = self.record(151, '入口证据。' * 80)
        self.memory.finish(self.run, 'paused', '暂停')
        summarized = []

        def complete(system, prompt, *args):
            data = json.loads(prompt)
            if 'older_steps' in data:
                self.device.screenshot.assert_not_called()
                summarized.extend(item['id'] for item in data['older_steps'])
                return {'summary': '已确认历史入口，设置待检查。'}
            self.assertEqual([row['id'] for row in data['working_memory'][1:]], ids[len(summarized):])
            return finished()

        self.model.complete.side_effect = complete
        with patch.object(self.stop, 'wait', return_value=False):
            result = self.agent(max_model_calls=1).run()
        self.assertEqual(result['status'], 'completed', result.get('error'))
        self.assertEqual(summarized, ids[:len(summarized)])
        summaries = list(self.memory.db.execute(
            'SELECT through_step FROM context_summaries WHERE run_id=? ORDER BY id', (result['id'],)))
        cursors = [row['through_step'] for row in summaries]
        self.assertGreater(len(cursors), 1)
        self.assertEqual(cursors, sorted(set(cursors)))
        self.assertFalse(any(e.get('settle_attempt') for e in self.events))

    def test_oversized_inherited_summary_without_new_steps_never_recompresses(self):
        self.memory.save_context_summary(self.run, 0, '历史事实。' * 2000)
        agent = self.agent(context_window=1024)
        before = list(self.memory.db.execute('SELECT * FROM context_summaries'))
        result = agent._compact_context(self.memory, self.run, [])
        self.model.complete.assert_not_called()
        self.assertLessEqual(agent._estimate_tokens(result[0]['observation']), int(1024 * .2))
        self.assertFalse(agent.context_pending)
        self.assertEqual(before, list(self.memory.db.execute('SELECT * FROM context_summaries')))

    def test_pause_during_compaction_preserves_cursor_without_observing_or_acting(self):
        self.record(21)
        self.memory.finish(self.run, 'paused', '暂停')

        def complete(*args):
            self.stop.set()
            return {'summary': '已核对历史，设置待检查。'}

        self.model.complete.side_effect = complete
        result = self.agent(context_window=1024).run()
        self.assertEqual(result['status'], 'paused')
        self.device.screenshot.assert_not_called()
        self.device.tap.assert_not_called()
        self.assertEqual(self.model.complete.call_count, 1)
        self.assertGreater(self.memory.latest_context_summary(result['id'], inherit=False)['through_step'], 0)

    def test_more_than_512_short_records_fit_large_window_and_reach_decision(self):
        ids = self.record(600)
        self.memory.finish(self.run, 'paused', '暂停')

        def complete(system, prompt, *args):
            data = json.loads(prompt)
            self.assertNotIn('older_steps', data)
            self.assertEqual([row['id'] for row in data['working_memory']], ids)
            return finished()

        self.model.complete.side_effect = complete
        agent = self.agent(context_window=1_000_000)
        compact = agent._compact_context
        iterations = []

        def bounded_compact(*args):
            iterations.append(True)
            self.assertLess(len(iterations), 3, 'History pagination must not loop without advancing')
            return compact(*args)

        with patch.object(agent, '_compact_context', side_effect=bounded_compact):
            result = agent.run()
        self.assertEqual(result['status'], 'completed', result.get('error'))
        self.assertEqual(len(iterations), 1)
        self.assertEqual(self.model.complete.call_count, 1)
        self.assertEqual(agent.context_compactions, 0)

    def test_compaction_threshold_scales_with_selected_window(self):
        for window in (1024, 4096, 32768, 131072, 1_000_000):
            with self.subTest(window=window):
                run = self.memory.start_run('阈值检查', options())
                agent = self.agent(context_window=window)
                record = dict(id=1, screen='页面', observation='', action={}, outcome='observation', note='')
                overhead = agent._estimate_tokens(json.dumps([record], ensure_ascii=False))
                threshold = int(window * .75)
                record['observation'] = '证' * (threshold - overhead - 1)
                self.model.complete.reset_mock()
                self.model.complete.return_value = {'summary': '已确认历史记录。'}
                agent._compact_context(self.memory, run, [record])
                self.model.complete.assert_not_called()
                record['observation'] += '证'
                agent._compact_context(self.memory, run, [record])
                self.assertEqual(self.model.complete.call_count, 1)
                self.assertFalse(agent.context_pending)
                prompt = self.model.complete.call_args.args[1]
                self.assertLessEqual(agent._estimate_tokens(prompt), int(window * .6))

    def test_conversation_retains_runs_without_steps_when_another_run_starts(self):
        self.record(1)
        self.memory.finish(self.run, 'paused', '暂停')
        resumed = self.memory.start_run('进入设置', options(resume=True), self.run)
        self.memory.finish(resumed, 'paused', '压缩期间暂停')
        self.memory.start_run('进入设置', options(resume=True), resumed)
        messages = self.memory.conversation()
        self.assertTrue(any(m['run_id'] == resumed and m['kind'] == 'resume' for m in messages))
        self.assertTrue(any(m['run_id'] == resumed and m['kind'] == 'run_end' for m in messages))


if __name__ == '__main__':
    unittest.main()

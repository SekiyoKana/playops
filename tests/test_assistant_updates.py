import json
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from slg_agent.agent_memory import AgentMemory, MEMORY_CATEGORIES
from slg_agent.assistant_plugins import DEFAULT_PLUGIN_IDS, build_system_prompt, load_plugins
from slg_agent.autonomous import AutonomousAgent, LoopWatchdog, validate_timer
from slg_agent.errors import ConfigError, TaskError
from slg_agent.web import create_app
from tests.test_screen_memory import frame

ROOT = Path(__file__).resolve().parents[1]


def options(**updates):
    result = dict(package='com.test.game', game_name='游戏', minutes=20, max_actions=20,
                  max_model_calls=20, allowed_risks=['navigation'],
                  plugins=['mobile_use', 'memory', 'screen_memory', 'timer'],
                  frame_settle_attempts=0, probe_after_miss=False)
    result.update(updates)
    return result


def tap(box=None):
    return dict(screen='主城', screen_context='target_game', observation='设置按钮可见',
                action=dict(type='tap', label='打开设置', risk='navigation', confidence=.99,
                            box=box or [.1, .2, .3, .4]), knowledge=[])


def finished(**extra):
    return dict(screen='设置窗口', screen_context='target_game', done=True, reason='设置已打开', **extra)


class SelectiveMemoryTests(unittest.TestCase):
    def run_transition(self, folder, knowledge):
        device, model, stop = Mock(), Mock(), threading.Event()
        device.screenshot.side_effect = lambda: frame(True) if device.tap.called else frame()
        model.complete.side_effect = [tap(), finished(knowledge=knowledge)]
        with patch.object(stop, 'wait', return_value=False):
            result = AutonomousAgent(device, folder, '打开设置', options(), stop, model=model).run()
        self.assertEqual(result['status'], 'completed')
        return model

    def test_verified_transition_records_coordinates_without_text_proposal(self):
        with tempfile.TemporaryDirectory() as folder:
            self.run_transition(folder, [])
            with AgentMemory(folder) as memory:
                self.assertEqual(memory.candidates(), [])
                self.assertEqual(len(memory.navigation_memories()), 1)
                self.assertEqual(memory.stats()['steps'], 2)

    def test_model_selects_category_and_verified_previous_source(self):
        with tempfile.TemporaryDirectory() as folder:
            knowledge = [dict(category='operation_guide', title='设置入口', body='游戏主城点击设置后出现设置窗口', source_step=1)]
            self.run_transition(folder, knowledge)
            with AgentMemory(folder) as memory:
                candidate = memory.candidates()[0]
                self.assertEqual(candidate['category'], 'operation_guide')
                self.assertEqual(candidate['source_step'], 1)
                self.assertEqual(len(memory.navigation_memories()), 1)
                self.assertEqual(memory.retrieve('设置')[0]['category'], 'operation_guide')
                with self.assertRaises(ConfigError):
                    memory.propose('无效', '无效分类', 1, 'unknown')

    def test_invalid_categories_missing_or_future_source_are_ignored(self):
        for extra in [dict(category='unknown', source_step=1), dict(category='device'),
                      dict(category='device', source_step=2), dict(category='device', source_step=True),
                      dict(category='device', source_step=999)]:
            with self.subTest(extra=extra), tempfile.TemporaryDirectory() as folder:
                self.run_transition(folder, [dict(title='经验', body='内容', **extra)])
                with AgentMemory(folder) as memory:
                    self.assertEqual(memory.candidates(), [])

    def test_new_goal_uses_knowledge_without_replaying_old_action_logs(self):
        with tempfile.TemporaryDirectory() as folder:
            with AgentMemory(folder) as memory:
                run = memory.start_run('旧目标', {})
                step = memory.record_step(run, '旧页面', '旧流水', {}, 'observation', '', '', [])
                cid = memory.propose('设置经验', '游戏的设置入口', step, 'device')
                memory.save_context_summary(run, step, '旧目标摘要')
                memory.finish(run, 'completed', '')
            model = Mock()
            model.complete.return_value = finished()
            AutonomousAgent(Mock(screenshot=Mock(return_value=frame())), folder, '查看设置', options(),
                            threading.Event(), model=model).run()
            prompt = json.loads(model.complete.call_args.args[1])
            self.assertEqual(prompt['working_memory'], [])
            self.assertEqual(prompt['approved_knowledge'][0]['id'], cid)
            self.assertEqual(prompt['known_experiences'][0]['category'], 'device')

    def test_categories_are_persisted_and_deduplicated_within_category(self):
        with tempfile.TemporaryDirectory() as folder, AgentMemory(folder) as memory:
            run = memory.start_run('目标', {})
            step = memory.record_step(run, '页面', '已验证', {}, 'observation', '', '', [])
            ids = [memory.propose('经验', '同样的内容', step, category) for category in MEMORY_CATEGORIES]
            self.assertEqual(len(set(ids)), 5)
            self.assertEqual(memory.propose('经验', '同样的内容', step, 'device'), ids[0])

    def test_old_schema_migrates_without_losing_approved_knowledge(self):
        with tempfile.TemporaryDirectory() as folder:
            with AgentMemory(folder) as memory:
                run = memory.start_run('旧目标', {})
                step = memory.record_step(run, '页面', '内容', {}, 'observation', '', '', [])
                cid = memory.propose('设置入口', '主城设置入口', step)
            db = sqlite3.connect(Path(folder)/'agent.sqlite3')
            db.execute('ALTER TABLE candidates DROP COLUMN category')
            db.execute('ALTER TABLE documents DROP COLUMN category')
            db.commit()
            db.close()
            with AgentMemory(folder) as memory:
                self.assertEqual(memory.retrieve('设置')[0]['id'], cid)
                self.assertEqual(memory.candidates('approved')[0]['category'], 'operation_guide')
                self.assertEqual(memory.propose('设置入口', '主城设置入口', step), cid)

    def test_legacy_pending_knowledge_enters_index_and_rejected_stays_excluded(self):
        with tempfile.TemporaryDirectory() as folder:
            with AgentMemory(folder) as memory:
                run = memory.start_run('旧目标', {})
                step = memory.record_step(run, '设置', '入口可见', {}, 'observation', '', '', [])
                pending = memory.propose('设置入口', '从主城打开设置', step)
                rejected = memory.propose('错误设置路径', '旧版已驳回的路径', step)
                memory.db.execute("UPDATE candidates SET status='pending' WHERE id=?", (pending,))
                memory.db.execute("UPDATE candidates SET status='rejected' WHERE id=?", (rejected,))
                memory.db.execute('DELETE FROM documents')
                memory.db.execute('DELETE FROM knowledge_fts')
            for _ in range(2):
                with AgentMemory(folder) as memory:
                    self.assertEqual([item['id'] for item in memory.retrieve('设置')], [pending])
                    self.assertEqual(memory.stats()['documents'], 1)
                    self.assertFalse(memory.candidates('pending'))
                    self.assertIsNone(memory.propose('错误设置路径', '旧版已驳回的路径', step))


class HistoryTests(unittest.TestCase):
    def test_clear_history_keeps_knowledge_sources_and_removes_context_and_unused_evidence(self):
        with tempfile.TemporaryDirectory() as folder, AgentMemory(folder) as memory:
            run = memory.start_run('旧目标', {})
            paths = [Path(folder)/'evidence'/run/f'{n}.jpg' for n in range(4)]
            paths[0].parent.mkdir(parents=True)
            for path in paths:
                path.write_bytes(b'evidence')
            first = memory.record_step(run, '页面', '经验来源', {}, 'observation',
                                       str(paths[0].relative_to(folder)), str(paths[1].relative_to(folder)), [])
            memory.record_step(run, '页面', '普通流水', {}, 'observation',
                               str(paths[2].relative_to(folder)), str(paths[3].relative_to(folder)), [])
            cid = memory.propose('设置经验', '设置入口', first, 'device')
            memory.save_context_summary(run, first, '旧上下文')
            memory.finish(run, 'completed', '完成')
            memory.clear_history()
            self.assertEqual(memory.conversation(), [])
            self.assertEqual(memory.working_context(), [])
            self.assertEqual(memory.recall('页面'), [])
            self.assertIsNone(memory.latest_run())
            self.assertEqual(memory.stats()['steps'], 0)
            self.assertEqual(memory.stats()['runs'], 0)
            self.assertEqual(memory.retrieve('设置')[0]['id'], cid)
            self.assertEqual(memory.evidence(first, 'before'), paths[0].resolve())
            self.assertTrue(paths[1].is_file())
            self.assertFalse(paths[2].exists())
            self.assertFalse(paths[3].exists())
            self.assertIsNone(memory.latest_context_summary(run))
            new_run = memory.start_run('新目标', {})
            memory.record_step(new_run, '新页面', '新记录', {}, 'observation', '', '', [])
            self.assertEqual([m['kind'] for m in memory.conversation()], ['run', 'step'])

    def test_unresolved_operation_blocks_clear(self):
        with tempfile.TemporaryDirectory() as folder, AgentMemory(folder) as memory:
            run = memory.start_run('目标', {})
            memory.record_step(run, '页面', '未确认', {}, 'uncertain', '', '', [])
            with self.assertRaises(TaskError):
                memory.clear_history()
            self.assertEqual(memory.stats()['steps'], 1)

    def test_history_api_checks_auth_and_running_lock_and_preserves_other_agents(self):
        from filelock import FileLock
        with tempfile.TemporaryDirectory() as folder:
            app = create_app(ROOT, Path(folder))
            with TestClient(app) as client:
                headers = {'X-Playops-Token': client.get('/api/bootstrap').json()['token']}
                platform = app.state.platform
                aid = 'a'*32
                with AgentMemory(platform.agents_directory/aid) as memory:
                    memory.set_profile(dict(id=aid, game_name='游戏', account='账号'))
                    run = memory.start_run('历史', {})
                    memory.record_step(run, '页面', '记录', {}, 'observation', '', '', [])
                    memory.finish(run, 'completed', '')
                other = 'b'*32
                with AgentMemory(platform.agents_directory/other) as memory:
                    memory.start_run('其他账号', {})
                endpoint = f'/api/agents/{aid}/conversation'
                self.assertEqual(client.delete(endpoint).status_code, 403)
                with FileLock(str(platform.agents_directory/aid/'run.lock')):
                    self.assertEqual(client.delete(endpoint, headers=headers).status_code, 409)
                self.assertEqual(client.delete(endpoint, headers=headers).status_code, 200)
                self.assertEqual(client.get(endpoint).json()['messages'], [])
                self.assertIsNone(client.get(endpoint).json()['latest_device_run'])
                self.assertTrue(client.get(f'/api/agents/{other}/conversation').json()['messages'])
                detail = client.get(f'/api/agents/{aid}').json()
                self.assertEqual(detail['memory_categories'], MEMORY_CATEGORIES)


class TimerTests(unittest.TestCase):
    def test_timer_has_its_own_quota_and_waiting_does_not_skip_watchdog(self):
        with tempfile.TemporaryDirectory() as folder:
            stop, model, skills = threading.Event(), Mock(), Mock()
            skills.describe.return_value = [{'name': 'plan_tasks'}]
            skills.call.return_value = dict(tasks=[], summary='没有匹配任务')
            model.complete.side_effect = [dict(skill='plan_tasks', goal='目标'),
                                          dict(skill='plan_tasks', goal='目标')]+[
                dict(skill='timer', seconds=1, reason='加载中')]*4 + [finished()]
            with patch.object(stop, 'wait', return_value=False):
                agent = AutonomousAgent(Mock(screenshot=Mock(return_value=frame())), folder, '目标',
                    options(plugins=['plan_tasks', 'timer']), stop, model=model, skills=skills)
                result = agent.run()
            self.assertEqual(result['status'], 'completed')
            self.assertEqual(skills.call.call_count, 2)
            self.assertEqual(agent.watchdog_corrections, 1)
            self.assertIn('watchdog_correction', json.loads(model.complete.call_args_list[-1].args[1]))

    def test_validation_and_plugin_scope(self):
        self.assertIn('timer', DEFAULT_PLUGIN_IDS)
        prompt = build_system_prompt(load_plugins(['timer']), {})
        self.assertIn('"skill":"timer"', prompt)
        self.assertEqual(validate_timer(dict(seconds=30, reason='下载中'), True), (30, '下载中'))
        for seconds in (0, -1, 601, True, 1.5, '30', None):
            with self.subTest(seconds=seconds), self.assertRaises(ConfigError):
                validate_timer(dict(seconds=seconds, reason='下载'), True)
        for payload, enabled in [(dict(seconds=30, reason=''), True),
                                 (dict(seconds=30, reason='下载'), False),
                                 (dict(seconds=30, reason='下载', action={}), True),
                                 (dict(seconds=30, reason='下载', done=True), True)]:
            with self.assertRaises(ConfigError):
                validate_timer(payload, enabled)

    def test_timer_wakes_model_with_new_frame_without_device_input(self):
        with tempfile.TemporaryDirectory() as folder:
            stop, model, device, events = threading.Event(), Mock(), Mock(), []
            device.screenshot.side_effect = lambda: frame(True) if stop.wait.called else frame()
            model.complete.side_effect = [dict(skill='timer', seconds=3, reason='资源下载中'), finished()]
            with patch.object(stop, 'wait', return_value=False) as wait:
                agent = AutonomousAgent(device, folder, '等待下载', options(), stop, model=model, emit=events.append)
                result = agent.run()
            self.assertEqual(result['status'], 'completed')
            wait.assert_called_once_with(3)
            self.assertEqual(model.complete.call_count, 2)
            self.assertNotEqual(model.complete.call_args_list[0].args[2].png, model.complete.call_args_list[1].args[2].png)
            prompt = json.loads(model.complete.call_args_list[0].args[1])
            self.assertIn('timer', [s['name'] for s in prompt['skills']])
            self.assertTrue(any(event.get('timer', {}).get('seconds') == 3 for event in events if isinstance(event.get('timer'), dict)))
            device.tap.assert_not_called()
            device.swipe.assert_not_called()
            with AgentMemory(folder) as memory:
                self.assertIn('timer_elapsed', [row['outcome'] for row in memory.recent()])
                self.assertEqual(memory.stats()['candidates'], 0)

    def test_pause_cancels_timer_immediately(self):
        with tempfile.TemporaryDirectory() as folder:
            stop, entered, model = threading.Event(), threading.Event(), Mock()
            model.complete.return_value = dict(skill='timer', seconds=600, reason='资源下载中')
            result = []
            def emit(event):
                if event.get('timer'):
                    entered.set()
            agent = AutonomousAgent(Mock(screenshot=Mock(return_value=frame())), folder, '等待下载',
                                    options(), stop, model=model, emit=emit)
            thread = threading.Thread(target=lambda: result.append(agent.run()))
            thread.start()
            self.assertTrue(entered.wait(3))
            stop.set()
            thread.join(3)
            self.assertFalse(thread.is_alive())
            self.assertEqual(result[0]['status'], 'paused')
            self.assertEqual(model.complete.call_count, 1)
            with AgentMemory(folder) as memory:
                self.assertEqual(memory.recent()[0]['outcome'], 'timer_cancelled')

    def test_disabled_and_over_budget_timer_are_not_started(self):
        for opts in [options(plugins=[]), options(minutes=.1)]:
            with self.subTest(opts=opts), tempfile.TemporaryDirectory() as folder:
                stop, model = threading.Event(), Mock()
                model.complete.side_effect = [dict(skill='timer', seconds=30, reason='下载'), finished()]
                with patch.object(stop, 'wait', return_value=False) as wait:
                    result = AutonomousAgent(Mock(screenshot=Mock(return_value=frame())), folder, '目标',
                                             opts, stop, model=model).run()
                self.assertEqual(result['status'], 'completed')
                wait.assert_not_called()
                with AgentMemory(folder) as memory:
                    self.assertNotIn('waiting_timer', [row['outcome'] for row in memory.recent()])


class WatchdogTests(unittest.TestCase):
    def test_four_cycles_trigger_even_when_model_changes_action_names(self):
        watch = LoopWatchdog()
        self.assertEqual(watch.window, 4)
        results = [watch.observe(frame(), {'label': str(i)}, 'no_visible_change', str(i)) for i in range(4)]
        self.assertEqual(results, [False, False, False, True])
        watch.clear()
        results = [watch.observe(frame(bool(i % 2)), {}, 'screen_changed', str(i)) for i in range(4)]
        self.assertTrue(results[-1])

    def test_watchdog_can_recover_from_invalid_actions_before_error(self):
        bad = dict(screen='页面', action=dict(type='tap', label='无效', confidence=.1, risk='navigation', box=[.1,.1,.2,.2]))
        with tempfile.TemporaryDirectory() as folder:
            stop, model = threading.Event(), Mock()
            model.complete.side_effect = [bad]*4 + [finished()]
            with patch.object(stop, 'wait', return_value=False):
                agent = AutonomousAgent(Mock(screenshot=Mock(return_value=frame())), folder, '目标', options(), stop, model=model)
                result = agent.run()
            self.assertEqual(result['status'], 'completed')
            self.assertIsNone(result['error'])
            self.assertNotIn('watchdog_correction', json.loads(model.complete.call_args_list[3].args[1]))
            self.assertIn('watchdog_correction', json.loads(model.complete.call_args_list[4].args[1]))
            self.assertIn('watchdog 执行恢复判定', model.complete.call_args_list[4].args[0])

    def test_error_requires_four_more_unsuccessful_cycles_after_intervention(self):
        with tempfile.TemporaryDirectory() as folder:
            model, stop, device = Mock(), threading.Event(), Mock(screenshot=Mock(return_value=frame()))
            model.complete.return_value = tap()
            with patch.object(stop, 'wait', return_value=False):
                agent = AutonomousAgent(device, folder, '目标', options(), stop, model=model)
                result = agent.run()
            self.assertEqual(model.complete.call_count, 8)
            self.assertEqual(device.tap.call_count, 2)
            self.assertEqual(result['status'], 'failed')
            self.assertIn('watchdog', result['error'])
            self.assertEqual(agent.watchdog_corrections, 1)

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from slg_agent.agent_memory import AgentMemory
from slg_agent.agent_progress import TaskJournal, ProgressWatchdog, SCRIPT_PROMPT
from slg_agent.autonomous import AutonomousAgent, save_evidence
from slg_agent.errors import VisionError, TaskCancelled
from slg_agent.image_hash import dhash
from slg_agent.platform import Platform
from slg_agent.web import create_app
from tests.test_assistant_updates import options, tap, finished
from tests.test_screen_memory import frame

ROOT = Path(__file__).resolve().parents[1]


class ProgressJournalTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.memory = AgentMemory(self.folder.name)
        self.addCleanup(self.memory.close)
        self.journal = TaskJournal(self.memory)
        self.run = self.memory.start_run('打开设置', options())
        self.task = self.journal.select(self.run, '打开设置')
        self.journal.search(self.task['id'])

    def transition(self, label='打开设置', risk='navigation'):
        before, after = frame(), frame(True)
        save_evidence(before,Path(self.folder.name)/'before.jpg')
        save_evidence(after,Path(self.folder.name)/'after.jpg')
        action = dict(tap()['action'],label=label,risk=risk)
        step = self.memory.record_step(self.run,'主城','设置入口可见',action,'pending','before.jpg','',[])
        self.memory.update_step(step,'screen_changed','after.jpg','窗口已打开')
        self.memory.record_navigation(step,'主城','设置',dhash(before.png),100,200,action,.2,.3,'before.jpg','after.jpg')
        return step

    def observation(self):
        save_evidence(frame(True),Path(self.folder.name)/'observed.jpg')
        return self.memory.record_step(self.run,'设置','设置窗口标题可见',{},'observation','observed.jpg','observed.jpg',[])

    def test_completion_requires_observation_and_reports_have_real_time(self):
        first = self.transition()
        self.assertFalse(self.journal.complete(self.task['id'], first))
        second = self.observation()
        self.assertTrue(self.journal.complete(self.task['id'],second))
        snapshot = self.journal.snapshot(self.run)
        response = dict(summary='设置已打开',todos=[dict(task_id=self.task['id'],category='界面导航',progress='已进入设置',
            completed_points=[dict(text='打开设置窗口',step_ids=[first,second],completed_at=1,duration_seconds=9999),
                              dict(text='未知操作',step_ids=[99999]),dict(text='仅像素变化',step_ids=[first])])])
        self.journal.save_report(self.run,snapshot,response)
        report = self.journal.report(self.run)['report']
        point = report['todos'][0]['completed_points'][0]
        self.assertEqual(len(report['todos'][0]['completed_points']),1)
        self.assertGreater(point['completed_at'],self.task['started'])
        self.assertLess(point['duration_seconds'],10)
        self.assertEqual(self.journal.tasks(self.run)[0]['operation_count'],2)

    def test_report_rejects_foreign_sources_and_indexes_valid_knowledge(self):
        step=self.transition()
        snapshot=self.journal.snapshot(self.run)
        response=dict(experiences=[dict(category='operation_guide',title='设置入口',body='主城设置打开窗口',source_step=step),
                                   dict(category='operation_guide',title='伪造',body='无来源',source_step=999)])
        self.journal.save_report(self.run,snapshot,response)
        self.assertEqual(self.memory.stats()['documents'],1)
        self.assertEqual(self.memory.retrieve('设置')[0]['title'],'设置入口')
        self.journal.save_report(self.run,snapshot,response)
        self.assertEqual(self.memory.stats()['documents'],1)

    def test_script_uses_only_verified_actions_and_survives_history_clear(self):
        step=self.transition()
        script=self.journal.save_path(self.run,self.task['id'],'打开设置',[step])
        self.assertTrue(script)
        scripts=self.journal.find_scripts('打开设置')
        self.assertEqual(scripts[0]['steps']['actions'][0]['source_step'],step)
        self.assertFalse(self.journal.save_path(self.run,self.task['id'],'伪造',[999]))
        self.assertFalse(self.journal.save_path('foreign',self.task['id'],'伪造',[step]))
        self.assertFalse(self.journal.save_path(self.run,self.task['id'],'乱序',[step,step]))
        self.memory.delete_navigation(self.memory.navigation_memories()[0]['id'])
        self.memory.clear_history()
        self.assertEqual(self.journal.tasks(),[])
        self.assertEqual(self.journal.scripts()[0]['id'],script)
        self.assertTrue(self.memory.evidence(step,'before').is_file())
        self.journal.delete_script(script)
        self.assertEqual(self.journal.find_scripts('打开设置'),[])

    def test_reward_or_sensitive_action_never_becomes_automatic_script(self):
        for label,risk in [('领取奖励','reward'),('确认购买','navigation'),('输入密码','navigation')]:
            with self.subTest(label=label):
                step=self.transition(label,risk)
                self.assertIsNone(self.journal.save_path(self.run,self.task['id'],label,[step]))

    def test_disabled_memory_is_not_placed_in_task_context(self):
        step=self.transition()
        self.journal.save_path(self.run,self.task['id'],'打开设置',[step])
        cid=self.memory.propose('设置入口','打开设置',step)

        self.assertTrue(self.journal.search(self.task['id'])['knowledge'])
        self.assertEqual(self.journal.search(self.task['id'],enabled=False),dict(knowledge=[],scripts=[]))
        self.assertEqual(self.journal.get(self.task['id'])['lookup'],dict(knowledge=[],scripts=[]))
        self.assertEqual(self.journal.search(self.task['id'],scripts_enabled=False)['scripts'],[])

    def test_structured_fact_combines_evidence_and_deletion_filters_cache(self):
        first, second = self.observation(), self.observation()
        fact = dict(subject='城堡', relation='前置等级', value='仓库 ８ 级', scope='城堡升到 10 级')
        cid = self.memory.propose('打开设置', '前置条件', first, fact=fact)
        duplicate = self.memory.propose('不同标题', '改写正文', second,
                                       fact={**fact, 'value': '仓库 8 级'})
        conflicting = self.memory.propose('打开设置', '前置条件', second,
                                         fact={**fact, 'value': '仓库 9 级'})
        self.assertEqual(cid, duplicate)
        self.assertNotEqual(cid, conflicting)
        row = next(item for item in self.memory.candidates() if item['id'] == cid)
        self.assertEqual(row['source_step_ids'], [first, second])

        cached = self.journal.search(self.task['id'])
        self.assertEqual({item['id'] for item in cached['knowledge']}, {cid, conflicting})
        self.memory.clear_history()
        self.assertTrue(self.memory.evidence(second, 'after').is_file())
        self.memory.delete_knowledge(cid)
        self.assertIsNone(self.memory.propose('改写记忆', '新措辞', second, fact=fact))
        self.assertEqual([item['id'] for item in self.journal.current_lookup(cached)['knowledge']], [conflicting])
        self.assertNotIn('仓库 8 级', [item['value'] for item in self.memory.known_facts()])
        self.assertTrue(self.memory.evidence(second, 'after').is_file())

    def test_script_cannot_omit_intervening_device_action(self):
        first=self.transition()
        self.memory.record_step(self.run,'主城','领取奖励',dict(type='tap',risk='reward'),'screen_changed','','',[])
        last=self.transition()
        self.assertIsNone(self.journal.save_path(self.run,self.task['id'],'打开设置',[first,last]))

    def test_read_only_legacy_database_does_not_need_migration(self):
        for name in ('assistant_tasks','task_operations','experience_scripts','progress_reports'):
            self.memory.db.execute('DROP TABLE '+name)
        legacy=TaskJournal(self.memory)
        self.assertEqual(legacy.tasks(),[])
        self.assertEqual(legacy.scripts(),[])
        self.assertIsNone(legacy.report())

    def test_watchdog_uses_own_connection_and_persists_report(self):
        self.observation()
        model=Mock(complete=Mock(return_value=dict(summary='本周期已观察设置窗口')))
        emitted=[]
        watchdog=ProgressWatchdog(self.folder.name,self.run,model,emitted.append,interval=.02)
        self.addCleanup(watchdog.close)
        watchdog.start()
        deadline=time.monotonic()+2
        while not emitted and time.monotonic()<deadline:
            time.sleep(.01)
        watchdog.close()
        self.assertTrue(emitted)
        self.assertEqual(self.journal.report(self.run)['report']['summary'],'本周期已观察设置窗口')
        self.assertFalse(watchdog.thread.is_alive())

    def test_watchdog_drops_late_response_after_close(self):
        started,release=threading.Event(),threading.Event()
        def complete(*args):
            started.set();release.wait(2);return dict(summary='迟到结果')
        model=Mock(complete=complete)
        emitted=[]
        watchdog=ProgressWatchdog(self.folder.name,self.run,model,emitted.append,interval=.01)
        self.addCleanup(watchdog.close)
        watchdog.start()
        self.assertTrue(started.wait(1))
        watchdog.close()
        release.set();watchdog.thread.join(1)
        self.assertEqual(emitted,[])
        self.assertIsNone(self.journal.report(self.run))

    def ask(self, run=None):
        return self.memory.record_step(run or self.run,'输入','请选择服务器',
            dict(type='question',prompt='请选择服务器',fields=[dict(id='server',type='text',label='服务器')]),
            'waiting_input','','',[])

    def test_watchdog_waits_for_answer_then_resumes(self):
        step=self.ask()
        model=Mock(complete=Mock(return_value=dict(summary='继续总结')))
        emitted=[]
        watchdog=ProgressWatchdog(self.folder.name,self.run,model,emitted.append)
        watchdog.tick();watchdog.tick()
        model.complete.assert_not_called()
        self.assertEqual(emitted,[])
        self.assertIsNone(self.journal.report(self.run))
        self.memory.answer_question(step,dict(server='亚洲'))
        watchdog.tick()
        self.assertEqual(model.complete.call_count,1)
        self.assertEqual(self.journal.report(self.run)['report']['summary'],'继续总结')

    def test_watchdog_waits_for_active_child_but_ignores_paused_runs(self):
        old=self.memory.start_run('旧任务',options())
        self.ask(old);self.memory.finish(old,'paused','用户暂停')
        child=self.memory.start_run('子任务',dict(options(),is_subagent=True),self.run)
        self.ask(child)
        model=Mock(complete=Mock(return_value=dict(summary='继续总结')))
        watchdog=ProgressWatchdog(self.folder.name,self.run,model,lambda event:None)
        watchdog.tick();model.complete.assert_not_called()
        self.memory.finish(child,'paused','用户暂停')
        watchdog.tick();self.assertEqual(model.complete.call_count,1)

    def test_watchdog_drops_response_when_question_arrives_during_request(self):
        def complete(*args):
            self.ask()
            return dict(summary='迟到结果')
        emitted=[]
        ProgressWatchdog(self.folder.name,self.run,Mock(complete=complete),emitted.append).tick()
        self.assertEqual(emitted,[])
        self.assertIsNone(self.journal.report(self.run))

    def test_watchdog_cancels_stream_when_user_input_is_needed(self):
        step=None
        def complete(*args,on_stream,stop):
            nonlocal step
            on_stream(dict(id='progress',revision=1,status='thinking',reasoning='检查进度'))
            step=self.ask()
            on_stream(dict(id='progress',revision=2,status='responding',content='{"summary":'))
            self.assertTrue(stop.is_set())
            on_stream(dict(id='progress',revision=3,status='cancelled'))
            raise TaskCancelled('已暂停模型请求')
        emitted=[]
        model=Mock(supports_stream=True,complete=complete)
        watchdog=ProgressWatchdog(self.folder.name,self.run,model,emitted.append)
        watchdog.tick()
        self.assertEqual([e['model_stream']['status'] for e in emitted],['thinking','cancelled'])
        self.assertIsNone(self.journal.report(self.run))
        self.memory.answer_question(step,dict(server='亚洲'))
        model.complete=lambda *args,**kwargs: dict(summary='回答后恢复')
        watchdog.tick()
        self.assertEqual(self.journal.report(self.run)['report']['summary'],'回答后恢复')

    def test_watchdog_never_overlaps_requests(self):
        active=maximum=calls=0
        started=threading.Event()
        def complete(*args):
            nonlocal active,maximum,calls
            active+=1;maximum=max(maximum,active);calls+=1
            time.sleep(.03)
            active-=1
            if calls>=2:started.set()
            return dict(summary='周期总结')
        watchdog=ProgressWatchdog(self.folder.name,self.run,Mock(complete=complete),lambda e:None,interval=.01)
        self.addCleanup(watchdog.close)
        watchdog.start();self.assertTrue(started.wait(1));watchdog.close()
        self.assertEqual(maximum,1)


class ExplorationTests(unittest.TestCase):
    def run_agent(self,responses,folder=None,**updates):
        if folder is None:
            temporary=tempfile.TemporaryDirectory()
            self.addCleanup(temporary.cleanup)
            folder=temporary.name
        stop=threading.Event();model=Mock();device=Mock();events=[]
        device.screenshot.side_effect=lambda: frame(True) if device.tap.called else frame()
        iterator=iter(responses)
        def complete(*args):
            try:
                response=next(iterator)
                return response(json.loads(args[1])) if callable(response) else response
            except StopIteration:stop.set();return finished()
        model.complete.side_effect=complete
        with patch.object(stop,'wait',return_value=False):
            agent=AutonomousAgent(device,folder,'打开设置',options(**updates),stop,model=model,emit=events.append)
            result=agent.run()
        return result,model,device,events,folder

    @staticmethod
    def exploration_proposal(title='打开设置', value='设置窗口可见', **task):
        return dict(screen='主城',screen_context='target_game',observation='主城可见设置入口，窗口未打开',
                    task=dict(title=title,identity=dict(object='主城设置',predicate='open',value=value),**task))

    @staticmethod
    def exploration_result(context, status='completed', **task):
        return dict(screen='设置窗口',screen_context='target_game',observation='设置窗口标题可见',
                    task=dict(id=context['task_context']['id'],status=status,**task))

    def test_explore_done_and_segment_budget_do_not_end_run(self):
        result,model,device,events,_=self.run_agent(
            [self.exploration_proposal(),self.exploration_result,self.exploration_proposal('开启设置')],
            mode='explore',max_model_calls=1)
        self.assertEqual(result['status'],'paused')
        self.assertGreaterEqual(model.complete.call_count,4)
        self.assertTrue(any(e.get('goal_segment') for e in events))
        self.assertTrue(any(e.get('phase')=='当前事项已结束，继续自由探索' for e in events))
        device.tap.assert_not_called()

    def test_explore_navigates_launcher_before_selecting_task(self):
        swipe = dict(screen='桌面', screen_context='launcher', observation='当前页没有游戏图标',
                     action=dict(type='swipe', label='桌面翻页', risk='navigation',
                                 confidence=.99, path=[.8, .5, .2, .5]))
        icon = dict(screen='桌面', screen_context='launcher', observation='目标游戏图标可见',
                    action=dict(tap()['action'], label='打开目标游戏'))
        result, _, device, _, folder = self.run_agent(
            [swipe, icon, self.exploration_proposal(), self.exploration_result], mode='explore')
        device.swipe.assert_called_once()
        device.tap.assert_called_once()
        with AgentMemory(folder) as memory:
            self.assertFalse(any(step['outcome'] == 'decision_error' for step in memory.recent()))
            task, = TaskJournal(memory).tasks(result['id'])
            self.assertEqual(task['status'], 'completed')
            self.assertEqual([op['outcome'] for op in task['operations']], ['task_proposal', 'observation'])

    def test_explore_executes_first_reward_tap_with_task_proposal(self):
        proposal = self.exploration_proposal('领取离线收益', '离线收益弹窗已关闭')
        proposal.update(observation='离线收益弹窗显示可领取奖励，确定按钮可见',
                        action=dict(tap()['action'], label='点击确定领取离线收益', risk='reward'))
        proof = dict(status='claimed', frame=1, target='离线收益', before='可领取',
                     after='离线奖励到账', evidence='matching_receipt')
        result, _, device, _, folder = self.run_agent(
            [proposal, proof, self.exploration_result], mode='explore', allowed_risks=['navigation', 'reward'])
        device.tap.assert_called_once()
        with AgentMemory(folder) as memory:
            task, = TaskJournal(memory).tasks(result['id'])
            self.assertEqual(task['status'], 'completed')
            self.assertEqual([op['outcome'] for op in task['operations']],
                             ['task_proposal', 'reward_verified', 'observation'])

    def test_explore_uses_requested_loading_timer_before_selecting_task(self):
        loading = dict(screen_context='target_game', skill='timer', seconds=15, reason='游戏正在加载')
        _, _, device, _, folder = self.run_agent([loading], mode='explore')
        device.tap.assert_not_called()
        with AgentMemory(folder) as memory:
            waiting, = memory.recent()
            self.assertEqual(waiting['outcome'], 'timer_elapsed')
            self.assertEqual(waiting['action']['seconds'], 15)

    def test_explore_locks_objective_and_preserves_terminal_status(self):
        def wrong_task(context):
            return {**tap(), 'task':dict(id='其他任务',title='领取奖励')}
        def prerequisite(context):
            return {**tap(), 'task':dict(id=context['task_context']['id'],title='前置导航',summary='定位入口')}
        def blocked(context):
            return self.exploration_result(context, 'blocked', retry_condition='等待设置入口解锁')
        result,_,device,_,folder=self.run_agent([
            self.exploration_proposal(), wrong_task, prerequisite, blocked,
            self.exploration_proposal('进入设置'),
            self.exploration_proposal('验证设置页', '设置页状态可验证'),
            self.exploration_result,
        ],mode='explore')
        self.assertEqual(device.tap.call_count, 1)
        with AgentMemory(folder) as memory:
            tasks=TaskJournal(memory).tasks(result['id'])
            self.assertEqual([(item['title'], item['status']) for item in tasks],
                             [('打开设置','blocked'),('验证设置页','completed')])
            self.assertEqual(tasks[0]['retry_condition'], '等待设置入口解锁')
            self.assertTrue(any(op['outcome']=='decision_error' for op in tasks[0]['operations']))

    def test_explore_resumes_objective_after_fresh_observation(self):
        first,_,_,_,folder=self.run_agent([self.exploration_proposal()],mode='explore')
        def open_game(context):
            self.assertTrue(context['exploration_needs_recheck'])
            self.assertFalse(context['working_memory'])
            return dict(screen='桌面', screen_context='launcher', observation='目标游戏图标可见',
                        action=dict(tap()['action'], label='打开目标游戏'))
        def recheck(context):
            self.assertTrue(context['exploration_needs_recheck'])
            navigation, = context['working_memory']
            self.assertEqual(navigation['action']['label'], '打开目标游戏')
            self.assertNotIn('conversation_history', context)
            return dict(screen='主城',screen_context='target_game',observation='设置入口可见，窗口尚未打开',
                        task=dict(id=context['task_context']['id'], recheck=True))
        second,_,device,_,_=self.run_agent([open_game,recheck,self.exploration_result],folder=folder,mode='explore',
                                          resume=True,resume_run_id=first['id'],inherit_context=True)
        device.tap.assert_called_once()
        with AgentMemory(folder) as memory:
            journal=TaskJournal(memory)
            self.assertEqual(journal.tasks(first['id'])[0]['objective_id'],
                             journal.tasks(second['id'])[0]['objective_id'])
            self.assertEqual(len(journal.tasks()), 1)
            self.assertEqual(journal.tasks()[0]['status'], 'completed')

    def test_explore_exhausted_task_does_not_end_run(self):
        with patch('slg_agent.autonomous.EXPLORATION_TASK_DECISIONS', 1):
            result,_,device,_,folder=self.run_agent([
                self.exploration_proposal(),
                lambda context: {**tap(), 'task':dict(id=context['task_context']['id'])},
                self.exploration_result,
                self.exploration_proposal('验证设置页', '设置页状态可验证'),
                self.exploration_result,
            ],mode='explore')
        self.assertEqual(result['status'], 'paused')
        self.assertEqual(device.tap.call_count, 1)
        with AgentMemory(folder) as memory:
            tasks=TaskJournal(memory).tasks(result['id'])
            self.assertEqual([item['status'] for item in tasks], ['failed', 'completed'])

    def test_explore_reconciles_legacy_records_without_importing_completion(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        with AgentMemory(folder.name) as memory:
            run=memory.start_run('探索旧版本',options(mode='explore'))
            journal=TaskJournal(memory)
            legacy=[]
            for name in ('打开设置','进入设置'):
                task=journal.select(run,name)
                save_evidence(frame(True),Path(folder.name)/'old.jpg')
                step=memory.record_step(run,'主城','设置窗口标题可见',{},'observation','old.jpg','old.jpg',[])
                self.assertTrue(journal.complete(task['id'],step))
                legacy.append(task['id'])
            memory.finish(run,'paused','旧运行结束')
        def proposal(context):
            self.assertEqual({item['id'] for item in context['legacy_tasks']}, set(legacy))
            return self.exploration_proposal(legacy_ids=legacy)
        result,_,_,_,_=self.run_agent([proposal],folder=folder.name,mode='explore')
        with AgentMemory(folder.name) as memory:
            journal=TaskJournal(memory)
            self.assertEqual([item['status'] for item in journal.tasks(run)], ['completed','completed'])
            self.assertEqual(journal.tasks(result['id'])[0]['status'], 'paused')
            reconciled,=journal.tasks()
            self.assertEqual(set(reconciled['legacy_task_ids']), set(legacy))
            self.assertEqual(reconciled['operation_count'], 3)

    def test_task_mode_retains_completion_behavior(self):
        result,model,*_=self.run_agent([finished()],mode='task')
        self.assertEqual(result['status'],'completed')
        self.assertEqual(model.complete.call_count,1)

    def test_idle_timers_do_not_trigger_stagnation_failure(self):
        idle=dict(skill='timer',seconds=10,idle=True,reason='当前没有可执行事项，稍后检查')
        result,model,device,events,folder=self.run_agent([idle]*7,mode='explore')
        self.assertEqual(result['status'],'paused')
        with AgentMemory(folder) as memory:
            self.assertEqual(sum(s['outcome']=='timer_elapsed' for s in memory.recent(100)),7)
        self.assertFalse(any(e.get('watchdog_active') for e in events))
        device.tap.assert_not_called()

    def test_no_available_task_becomes_idle_instead_of_stopping(self):
        result,_,_,_,folder=self.run_agent([dict(stop=True,reason='暂时没有可执行任务')]*3,mode='explore')
        self.assertEqual(result['status'],'paused')
        with AgentMemory(folder) as memory:
            self.assertEqual(sum(s['outcome']=='timer_elapsed' for s in memory.recent(100)),3)

    def test_task_completion_can_be_reported_without_ending_overall_goal(self):
        result,_,device,_,folder=self.run_agent([tap(),dict(screen='设置',screen_context='target_game',observation='已打开设置',
            task=dict(title='打开设置',status='completed')),finished()])
        self.assertEqual(result['status'],'paused')  # second task was only selected, then user stop
        self.assertEqual(device.tap.call_count,1)
        with AgentMemory(folder) as memory:
            self.assertEqual(TaskJournal(memory).tasks()[0]['status'],'completed')

    def test_watchdog_runs_during_idle_and_user_stop_cancels_timer(self):
        with tempfile.TemporaryDirectory() as folder:
            stop=threading.Event();reported=threading.Event();results=[]
            main=Mock(complete=Mock(return_value=dict(skill='timer',seconds=600,idle=True,reason='等待下次检查')))
            progress=Mock(complete=Mock(return_value=dict(summary='等待下一次探索')))
            original=ProgressWatchdog
            def watchdog(*args,**kwargs):
                return original(*args,**kwargs,interval=.03)
            def emit(event):
                if event.get('progress_report_id'):reported.set()
            with patch('slg_agent.autonomous.ProgressWatchdog',side_effect=watchdog):
                agent=AutonomousAgent(Mock(screenshot=Mock(return_value=frame())),folder,'探索',options(mode='explore'),stop,
                    model=main,watchdog_models={'progress_watchdog':progress},emit=emit)
                worker=threading.Thread(target=lambda:results.append(agent.run()))
                worker.start()
                try:self.assertTrue(reported.wait(2))
                finally:stop.set();worker.join(2)
            self.assertFalse(worker.is_alive())
            self.assertEqual(results[0]['status'],'paused')
            self.assertEqual(main.complete.call_count,1)
            with AgentMemory(folder) as memory:
                self.assertTrue(any(s['outcome']=='timer_cancelled' for s in memory.recent()))

    def test_mismatched_script_result_falls_back_without_repeated_input(self):
        _,_,_,_,folder=self.run_agent([tap(),finished()])
        model=Mock()
        model.complete.side_effect=lambda system,*args: dict(usable=True,screen='主城',screen_context='target_game',observation='入口可见',confidence=.99) if system==SCRIPT_PROMPT else finished()
        device=Mock(screenshot=Mock(return_value=frame()))
        stop=threading.Event()
        with patch.object(stop,'wait',return_value=False):
            result=AutonomousAgent(device,folder,'打开设置',options(probe_after_miss=True),stop,model=model).run()
        self.assertEqual(result['status'],'completed')
        self.assertEqual(device.tap.call_count,1)
        with AgentMemory(folder) as memory:
            self.assertEqual(TaskJournal(memory).scripts()[0]['failures'],1)

    def test_rejected_script_verification_respects_single_call_budget(self):
        _,_,_,_,folder=self.run_agent([tap(),finished()])
        model=Mock(complete=Mock(return_value=dict(usable=False)))
        device=Mock(screenshot=Mock(return_value=frame()))
        result=AutonomousAgent(device,folder,'打开设置',options(max_model_calls=1,goal_mode=False),threading.Event(),model=model).run()
        self.assertEqual(result['status'],'stopped')
        self.assertEqual(model.complete.call_count,1)
        device.tap.assert_not_called()

    def test_script_deleted_during_verification_is_not_executed(self):
        _,_,_,_,folder=self.run_agent([tap(),finished()])
        def complete(system,*args):
            if system==SCRIPT_PROMPT:
                with AgentMemory(folder) as memory:
                    journal=TaskJournal(memory);journal.delete_script(journal.scripts()[0]['id'])
                return dict(usable=True,screen='主城',screen_context='target_game',confidence=.99)
            return finished()
        device=Mock(screenshot=Mock(return_value=frame()))
        result=AutonomousAgent(device,folder,'打开设置',options(),threading.Event(),model=Mock(complete=complete)).run()
        self.assertEqual(result['status'],'completed')
        device.tap.assert_not_called()

    def test_new_task_can_execute_first_action_in_same_decision(self):
        task=dict(title='查看设置入口',category='导航',summary='准备打开')
        decision={**tap(),'task':task}
        result,model,device,_,folder=self.run_agent([decision],max_model_calls=1)
        self.assertEqual(result['status'],'stopped')
        self.assertEqual(model.complete.call_count,1)
        device.tap.assert_called_once()
        with AgentMemory(folder) as memory:
            new,=TaskJournal(memory).tasks(result['id'])
            self.assertEqual(new['title'],task['title'])
            first,=new['operations']
            self.assertEqual(first['observation'],decision['observation'])
            self.assertEqual(first['outcome'],'screen_changed')
            self.assertLessEqual(new['searched'],first['ts'])

    def test_new_task_can_request_lookup_before_deciding_action(self):
        task=dict(title='查看设置入口',category='导航',summary='准备打开')
        first={**tap(),'task':task}
        proposal={key: value for key,value in first.items() if key!='action'}
        result,model,device,_,folder=self.run_agent([proposal,first,finished(task=task)])
        self.assertEqual(device.tap.call_count,1)
        self.assertEqual(result['status'],'completed')
        second=json.loads(model.complete.call_args_list[1].args[1])
        self.assertEqual(second['task_context']['title'],'查看设置入口')
        self.assertIn('lookup',second['task_context'])
        with AgentMemory(folder) as memory:
            tasks=TaskJournal(memory).tasks(result['id'])
            new=next(t for t in tasks if t['title']=='查看设置入口')
            self.assertLessEqual(new['searched'],new['operations'][0]['ts'])

    def test_script_replay_checks_screen_and_uses_recorded_action(self):
        result,_,_,_,folder=self.run_agent([tap(),finished()])
        model=Mock()
        def complete(system,*args):
            if system==SCRIPT_PROMPT:return dict(usable=True,screen='主城',screen_context='target_game',observation='设置入口可见',confidence=.99)
            return finished()
        model.complete.side_effect=complete
        device=Mock();device.screenshot.side_effect=lambda: frame(True) if device.tap.called else frame()
        stop=threading.Event()
        with patch.object(stop,'wait',return_value=False):
            result=AutonomousAgent(device,folder,'打开设置',options(),stop,model=model).run()
        self.assertEqual(result['status'],'completed')
        self.assertEqual(device.tap.call_count,1)
        self.assertEqual(model.complete.call_args_list[0].args[0],SCRIPT_PROMPT)
        with AgentMemory(folder) as memory:
            script=TaskJournal(memory).scripts()[0]
            self.assertEqual(script['uses'],1)
            self.assertEqual(script['successes'],1)

    def test_loop_watchdog_has_independent_model(self):
        folder=tempfile.TemporaryDirectory();self.addCleanup(folder.cleanup)
        main=Mock(complete=Mock(return_value=dict(stop=True,reason='未找到下一步')))
        watchdog=Mock(complete=Mock(return_value=finished()))
        stop=threading.Event()
        with patch.object(stop,'wait',return_value=False):
            result=AutonomousAgent(Mock(screenshot=Mock(return_value=frame())),folder.name,'目标',options(goal_mode=True),stop,
                                   model=main,watchdog_models={'loop_watchdog':watchdog}).run()
        self.assertEqual(result['status'],'completed')
        self.assertEqual(main.complete.call_count,1)
        self.assertEqual(watchdog.complete.call_count,1)

    def test_navigation_capture_tasks_excluded_from_default_journal(self):
        with tempfile.TemporaryDirectory() as folder:
            with AgentMemory(folder) as memory:
                journal = TaskJournal(memory)
                user_run = memory.start_run('领取奖励', options())
                capture_run = memory.start_run('采集导航：每日任务', options(navigation_capture=True))
                journal.select(user_run, '打开每日奖励', '奖励', '主城进入')
                journal.select(capture_run, '返回主城准备', '导航准备', '回到主城')
                memory.record_step(capture_run, '主城', '回到主城', {'type': 'back'}, 'screen_changed', '', '', [])
                journal.select(capture_run, '每日任务', '导航路线', '点击入口')
                self.assertEqual([t['title'] for t in journal.tasks()], ['打开每日奖励'])
                self.assertEqual(len(journal.tasks(include_capture=True)), 3)
                self.assertEqual(len(journal.tasks(capture_run)), 2)
                self.assertEqual(memory.latest_run(device_only=True)['id'], user_run)
                self.assertEqual(memory.navigation_count(), 0)


class RoleModelTests(unittest.TestCase):
    def test_role_defaults_use_separate_clients_and_public_config_has_no_keys(self):
        with tempfile.TemporaryDirectory() as folder:
            platform=Platform(ROOT,Path(folder))
            self.addCleanup(platform.close)
            platform.set_agent_model('https://example.invalid/v1','main','main-secret')
            main=platform.agent_model_client()
            progress=platform.agent_model_client('progress_watchdog')
            self.assertIsNot(main,progress)
            self.assertEqual(main.model,progress.model)
            platform.set_agent_watchdog_model('progress_watchdog',False,'https://other.invalid/v1','summary','summary-secret')
            self.assertEqual(platform.agent_model_client('progress_watchdog').model,'summary')
            self.assertEqual(platform.agent_model_client('loop_watchdog').model,'main')
            public=json.dumps(platform.agent_model_public())
            self.assertNotIn('main-secret',public);self.assertNotIn('summary-secret',public)
            platform.set_agent_watchdog_model('progress_watchdog',False,'https://new.invalid/v1','new','')
            self.assertEqual(platform.agent_model_client('progress_watchdog').api_key,'')
            platform.set_agent_watchdog_model('progress_watchdog',True)
            self.assertEqual(platform.agent_model_client('progress_watchdog').model,'main')

    def test_api_validates_mode_role_and_csrf(self):
        with tempfile.TemporaryDirectory() as folder:
            app=create_app(ROOT,Path(folder))
            with TestClient(app) as client:
                headers={'X-Playops-Token':client.get('/api/bootstrap').json()['token']}
                self.assertEqual(client.put('/api/agent-model/progress_watchdog',json={'inherit':True}).status_code,403)
                self.assertEqual(client.put('/api/agent-model/progress_watchdog',json={'inherit':True},headers=headers).status_code,200)
                self.assertEqual(client.put('/api/agent-model/unknown',json={'inherit':True},headers=headers).status_code,400)
                self.assertEqual(client.post('/api/sessions/demo/agent/start',json={'mode':'invalid'},headers=headers).status_code,422)
                with patch.object(app.state.platform,'start_agent',return_value=Mock(public=Mock(return_value={}))) as start:
                    client.post('/api/sessions/demo/agent/start',json={'resume':True},headers=headers)
                    self.assertNotIn('mode',start.call_args.args[1])
                    client.post('/api/sessions/demo/agent/start',json={'mode':'explore'},headers=headers)
                    self.assertEqual(start.call_args.args[1]['mode'],'explore')


if __name__=='__main__':
    unittest.main()

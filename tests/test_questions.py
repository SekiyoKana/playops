import json
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from slg_agent.agent_memory import AgentMemory, agent_identity
from slg_agent.autonomous import AutonomousAgent, infer_question_from_wait
from slg_agent.device import DemoDevice
from slg_agent.errors import ConfigError, TaskError
from slg_agent.questions import answer_summary, normalize_question, validate_answers
from slg_agent.web import create_app

ROOT = Path(__file__).resolve().parents[1]


def settings():
    return dict(package='org.playops.test', minutes=1, max_actions=5, max_model_calls=5,
                allowed_risks=['navigation'], resume=True, dry_run=False)


def question():
    return dict(prompt='继续前需要确认服务器', fields=[
        dict(id='server', type='select', label='服务器', options=[
            dict(value='asia', label='亚洲'), dict(value='eu', label='欧洲')]),
        dict(id='note', type='text', label='备注', required=False),
    ])


def ask_raw():
    return dict(skill='ask_user', prompt=question()['prompt'], fields=question()['fields'], reason='需要用户选择')


class QuestionValidationTests(unittest.TestCase):
    def test_normalize_options_and_defaults(self):
        parsed = normalize_question(question())
        self.assertEqual(parsed['prompt'], '继续前需要确认服务器')
        self.assertEqual(parsed['fields'][0]['options'][1], {'value': 'eu', 'label': '欧洲'})
        self.assertTrue(parsed['fields'][0]['required'])
        self.assertFalse(parsed['fields'][1]['required'])
        single = normalize_question(dict(prompt='确认继续', fields=[dict(id='ok', type='checkbox', label='我确认')]))
        self.assertFalse(single['fields'][0]['required'])
        self.assertEqual(single['fields'][0]['options'], [])

    def test_forgives_model_shape_mistakes_instead_of_stopping(self):
        aliased = normalize_question(dict(goal='你的年龄？', fields=[dict(label='年龄')]))
        self.assertEqual(aliased['prompt'], '你的年龄？')
        self.assertEqual(aliased['fields'][0]['type'], 'text')
        self.assertEqual(aliased['fields'][0]['label'], '年龄')
        empty = normalize_question(dict(prompt='', fields=[]))
        self.assertEqual(empty['prompt'], '需要你确认：你的回答')
        self.assertEqual(empty['fields'][0]['type'], 'text')
        self.assertTrue(empty['fields'][0]['required'])
        no_prompt = normalize_question(dict(fields=[dict(id='server', type='select', label='服务器',
                                                          options=['asia', 'eu'])]))
        self.assertIn('服务器', no_prompt['prompt'])
        malformed = normalize_question(dict(prompt='x', fields=[
            dict(id='a', type='file', label='文件'),
            dict(id='a', type='select', label='选择', options=['only']),
            dict(id='b', type='checkbox', label='确认', options=['one'])]))
        self.assertEqual([field['type'] for field in malformed['fields']], ['text', 'select', 'checkbox'])
        self.assertEqual(malformed['fields'][1]['options'], [{'value': 'only', 'label': 'only'}])
        self.assertEqual(len({field['id'] for field in malformed['fields']}), 3)
        with self.assertRaises(ConfigError):
            normalize_question(dict(prompt='请输入密码', fields=[dict(id='p', type='text', label='密码')]))

    def test_answer_validation_and_summary(self):
        parsed = normalize_question(question())
        answers = validate_answers(parsed, {'server': 'eu', 'note': '晚上执行'})
        self.assertEqual(answers, {'server': 'eu', 'note': '晚上执行'})
        self.assertIn('欧洲', answer_summary(parsed, answers))
        with self.assertRaises(ConfigError):
            validate_answers(parsed, {})
        with self.assertRaises(ConfigError):
            validate_answers(parsed, {'server': 'mars'})
        with self.assertRaises(ConfigError):
            validate_answers(parsed, {'server': 'asia', 'note': 'x' * 200})


class WaitIntentTests(unittest.TestCase):
    def test_wait_for_user_is_turned_into_a_question(self):
        raw = dict(screen='年龄验证弹窗',
                   observation='屏幕显示年龄输入弹窗，需要用户提供真实年龄',
                   reason='调用 ask_user 技能向用户询问年龄后再继续',
                   action=dict(type='wait', risk='navigation', confidence=.9,
                               label='等待用户提供年龄', duration_ms=1000))
        guessed = infer_question_from_wait(raw)
        self.assertEqual(guessed['prompt'], '你的年龄是？')
        self.assertEqual(guessed['fields'][0]['id'], 'age')
        self.assertEqual(guessed['fields'][0]['type'], 'text')

    def test_explicit_stop_for_user_input_becomes_a_question(self):
        guessed = infer_question_from_wait({'stop': True, 'screen': '年龄验证弹窗',
                                            'reason': '注册流程需要用户提供真实年龄，请用户告知后继续'})
        self.assertEqual(guessed['prompt'], '你的年龄是？')
        identity = infer_question_from_wait({'stop': True, 'reason': '需要用户实名认证'})
        self.assertEqual([field['id'] for field in identity['fields']],
                         ['real_name', 'identity_number', 'allow_identity_input'])

    def test_normal_waits_are_not_converted(self):
        for raw in [dict(reason='等待画面加载', action=dict(type='wait', label='等待加载', duration_ms=1000)),
                    dict(reason='等待用户协议弹窗关闭', action=dict(type='wait', label='等待用户协议', duration_ms=1000)),
                    dict(reason='需要用户提供年龄', action=dict(type='tap', label='点击', risk='navigation',
                                                               confidence=.9, box=[.1, .1, .2, .2]))]:
            self.assertIsNone(infer_question_from_wait(raw))


class QuestionLoopTests(unittest.TestCase):
    def test_repeated_invalid_forms_stop_after_watchdog_recovery(self):
        with tempfile.TemporaryDirectory() as folder:
            model = Mock()
            model.complete.return_value = dict(skill='ask_user', prompt='请输入密码', fields=[dict(id='password', label='密码')])
            opts = settings()
            opts['max_model_calls'] = 12
            agent = AutonomousAgent(DemoDevice(), folder, '登录', opts, threading.Event(), model=model)
            with patch.object(agent.stop, 'wait', return_value=False):
                result = agent.run()
            self.assertEqual(result['status'], 'failed', result)
            self.assertIn('watchdog', result['reason'])
            self.assertEqual(model.complete.call_count, 8)
            with AgentMemory(folder) as memory:
                self.assertFalse(any(step['outcome'] == 'waiting_input' for step in memory.recent()))

    def test_unsupported_input_capability_does_not_retry_form(self):
        with tempfile.TemporaryDirectory() as folder:
            model = Mock()
            model.complete.return_value = dict(skill='ask_user', prompt='请输入当前游戏短信验证码',
                                              fields=[dict(id='sms_code', label='短信验证码')])
            opts = settings()
            opts['device_capabilities'] = ['tap']
            result = AutonomousAgent(DemoDevice(), folder, '登录', opts, threading.Event(), model=model).run()
            self.assertEqual(result['status'], 'stopped', result)
            self.assertIn('客户端不支持直接输入', result['reason'])
            self.assertEqual(model.complete.call_count, 1)

    def test_invalid_form_retries_then_waits_for_answer(self):
        with tempfile.TemporaryDirectory() as folder:
            model = Mock()
            invalid = dict(skill='ask_user', prompt='请输入密码', fields=[dict(id='password', label='密码')])
            model.complete.side_effect = [invalid, ask_raw(), dict(done=True)]
            agent = AutonomousAgent(DemoDevice(), folder, '登录', settings(), threading.Event(), model=model)
            def answer(memory, step):
                result = memory.answer_question(step, {'server': 'asia'})
                return result['answers'], 0, False
            with patch.object(agent, '_await_answer', side_effect=answer) as asked, patch.object(agent.stop, 'wait', return_value=False):
                result = agent.run()
            self.assertEqual(result['status'], 'completed', result)
            self.assertEqual(model.complete.call_count, 3)
            self.assertEqual(asked.call_count, 1)
            with AgentMemory(folder) as memory:
                errors = [step for step in memory.recent() if step['outcome'] == 'decision_error']
                self.assertEqual(len(errors), 1)
                self.assertEqual(errors[0]['action'], dict(type='question_validation', field_count=1))
                self.assertIn('real_name', errors[0]['note'])
                self.assertIn('sms_code', errors[0]['note'])
            prompt = json.loads(model.complete.call_args_list[1].args[1])
            self.assertTrue(any(step['outcome'] == 'decision_error' for step in prompt['working_memory']))

    def test_agent_waits_then_continues_with_the_answer(self):
        with tempfile.TemporaryDirectory() as folder:
            model = Mock()
            model.complete.side_effect = [ask_raw(), dict(screen='主城', observation='已选择服务器', stop=True, reason='完成')]
            stop = threading.Event()
            device = Mock(wraps=DemoDevice())
            worker = threading.Thread(target=lambda: AutonomousAgent(
                device, folder, '确认服务器后继续', settings(), stop, model=model).run())
            worker.start()
            try:
                steps = []
                for _ in range(150):
                    try:
                        with AgentMemory(folder, initialize=False) as memory:
                            steps = [step for step in memory.recent(6) if step['action'].get('type') == 'question']
                    except sqlite3.OperationalError:
                        steps = []
                    if steps:
                        break
                    time.sleep(.05)
                self.assertTrue(steps, 'assistant never asked the user')
                # Cross at least one wait-loop poll without answering.
                time.sleep(.5)
                self.assertTrue(worker.is_alive())
                self.assertEqual(model.complete.call_count, 1)
                device.tap.assert_not_called()
                device.swipe.assert_not_called()
                device.back.assert_not_called()
                with AgentMemory(folder, initialize=False) as memory:
                    self.assertEqual(memory.question(steps[0]['id'])['outcome'], 'waiting_input')
                    memory.answer_question(steps[0]['id'], {'server': 'asia'})
                worker.join(6)
            finally:
                stop.set()
                worker.join(2)
            self.assertFalse(worker.is_alive())
            with AgentMemory(folder, initialize=False) as memory:
                row = memory.question(steps[0]['id'])
                self.assertEqual(row['outcome'], 'answered')
                self.assertEqual(row['action']['answer'], {'server': 'asia'})
                run = memory.latest_run(device_only=True)
                self.assertEqual(run['status'], 'stopped')
            prompt = json.loads(model.complete.call_args_list[1].args[1])
            answered = [step for step in prompt['working_memory'] if step['action'].get('type') == 'question']
            self.assertEqual(answered[0]['action']['answer'], {'server': 'asia'})
            self.assertIn('ask_user', [skill['name'] for skill in prompt['skills']])

    def test_wait_for_user_creates_a_form_and_continues_after_answer(self):
        with tempfile.TemporaryDirectory() as folder:
            model = Mock()
            model.complete.side_effect = [
                dict(screen='年龄验证弹窗', observation='屏幕显示年龄输入弹窗，需要用户提供真实年龄',
                     reason='调用 ask_user 技能向用户询问年龄后再继续',
                     action=dict(type='wait', risk='navigation', confidence=.9,
                                 label='等待用户提供年龄', duration_ms=1000)),
                dict(screen='年龄验证弹窗', observation='已获得年龄', stop=True, reason='完成')]
            device = DemoDevice()
            worker = threading.Thread(target=lambda: AutonomousAgent(
                device, folder, '填写年龄', settings(), threading.Event(), model=model).run())
            worker.start()
            step = None
            for _ in range(150):
                try:
                    with AgentMemory(folder, initialize=False) as memory:
                        rows = [item for item in memory.recent(6) if item['action'].get('type') == 'question']
                except sqlite3.OperationalError:
                    rows = []
                if rows:
                    step = rows[0]
                    break
                time.sleep(.05)
            self.assertIsNotNone(step, 'wait-for-user was not converted into a question')
            self.assertEqual(step['action']['prompt'], '你的年龄是？')
            self.assertEqual(device.actions, [])
            with AgentMemory(folder, initialize=False) as memory:
                memory.answer_question(step['id'], {'age': '30'})
            worker.join(6)
            self.assertFalse(worker.is_alive())
            with AgentMemory(folder, initialize=False) as memory:
                self.assertEqual(memory.question(step['id'])['action']['answer'], {'age': '30'})

    def test_stop_during_wait_keeps_question_answerable(self):
        with tempfile.TemporaryDirectory() as folder:
            stop = threading.Event()
            model = Mock()
            model.complete.side_effect = [ask_raw(), dict(screen='主城', stop=True, reason='完成')]
            result = []
            worker = threading.Thread(target=lambda: result.append(AutonomousAgent(
                DemoDevice(), folder, '确认服务器', settings(), stop, model=model).run()))
            worker.start()
            step = None
            for _ in range(150):
                try:
                    with AgentMemory(folder, initialize=False) as memory:
                        rows = [item for item in memory.recent(6) if item['action'].get('type') == 'question']
                except sqlite3.OperationalError:
                    rows = []
                if rows:
                    step = rows[0]
                    break
                time.sleep(.05)
            self.assertIsNotNone(step)
            stop.set()
            worker.join(4)
            with AgentMemory(folder, initialize=False) as memory:
                row = memory.question(step['id'])
                self.assertEqual(row['outcome'], 'waiting_input')
                memory.answer_question(step['id'], {'server': 'eu'})
            self.assertFalse(worker.is_alive())


class QuestionAPITests(unittest.TestCase):
    def test_answer_endpoint_validates_and_records(self):
        with tempfile.TemporaryDirectory() as folder:
            app = create_app(ROOT, Path(folder))
            platform = app.state.platform
            aid = agent_identity('demo', 'demo-workbench', 'demo.slg')
            directory = platform.agents_directory / aid
            directory.mkdir(parents=True, exist_ok=True)
            with AgentMemory(directory) as memory:
                memory.set_profile(dict(id=aid, account='demo-workbench', package='demo.slg', platform='demo',
                                        session_id='demo', name='IRONHAVEN · 演示', game_name='IRONHAVEN 演示'))
                run = memory.start_run('确认服务器', {})
                step = memory.record_step(run, '需要你的输入', question()['prompt'],
                                          dict(type='question', label='等待你的输入', **question()),
                                          'waiting_input', '', '', [], '')
                memory.finish(run, 'stopped', '等待用户输入')
            with TestClient(app) as client:
                headers = {'X-Playops-Token': client.get('/api/bootstrap').json()['token']}
                r = client.post(f'/api/agents/{aid}/questions/{step}/answer', headers=headers,
                                json={'answers': {'server': 'asia'}})
                self.assertEqual(r.status_code, 200, r.text)
                self.assertEqual(r.json()['answers'], {'server': 'asia'})
                self.assertFalse(r.json()['active'])
                self.assertEqual(client.post(f'/api/agents/{aid}/questions/{step}/answer', headers=headers,
                                             json={'answers': {'server': 'eu'}}).status_code, 409)
                with AgentMemory(directory) as memory:
                    row = memory.question(step)
                    self.assertEqual(row['outcome'], 'answered')
                    self.assertEqual(row['action']['answer'], {'server': 'asia'})
                with AgentMemory(directory) as memory:
                    second_run = memory.start_run('另一个问题', {})
                    second = memory.record_step(second_run, '需要你的输入', question()['prompt'],
                                                dict(type='question', label='等待你的输入', **question()),
                                                'waiting_input', '', '', [], '')
                self.assertEqual(client.post(f'/api/agents/{aid}/questions/{second}/answer', headers=headers,
                                             json={'answers': {'server': 'mars'}}).status_code, 400)
                self.assertEqual(client.post(f'/api/agents/{aid}/questions/99999/answer', headers=headers,
                                             json={'answers': {}}).status_code, 400)

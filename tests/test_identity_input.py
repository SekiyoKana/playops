"""Real-name form regression tests. All identity values here are synthetic."""
import base64
import io
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient
from PIL import Image

from slg_agent.agent_memory import AgentMemory, agent_identity
from slg_agent.assistant_plugins import build_system_prompt, load_plugins
from slg_agent.autonomous import AutonomousAgent, infer_question_from_wait
from slg_agent.device import ADBDevice
from slg_agent.device_link import LanDevice
from slg_agent.emulator import AndroidEmulatorDevice
from slg_agent.errors import ConfigError, DeviceError, UnsupportedAction
from slg_agent.identity_input import (IDENTITY_CONSENT, IDENTITY_NOTICE, identity_question,
                                     normalize_identity, private_value, private_values)
from slg_agent.questions import normalize_question, validate_answers
from slg_agent.text_input import input_reference
from slg_agent.web import create_app
from tests.test_assistant_updates import options
from tests.test_screen_memory import frame

ROOT = Path(__file__).resolve().parents[1]
NAME = '测试用户'
NUMBER = '00000000000000000X'  # Deliberately invalid identity; format test only.
ANSWERS = dict(real_name=NAME, identity_number=NUMBER, allow_identity_input=True)
PLUGINS = ['mobile_use', 'user_select', 'memory']
NODES = [dict(text='请输入姓名', class_name='android.widget.EditText', resource_id='game:id/real_name',
              bounds=[10, 40, 90, 60], box=[.1, .2, .9, .3], editable=True, focused=True),
         dict(text='请输入身份证号', class_name='android.widget.EditText', resource_id='game:id/identity_number',
              bounds=[10, 80, 90, 100], box=[.1, .4, .9, .5], editable=True),
         dict(text='确认', class_name='android.widget.Button', bounds=[10, 120, 90, 140],
              box=[.1, .6, .9, .7], editable=False)]


def seed(memory, run=None):
    run = run or memory.start_run('完成当前游戏登录', options(plugins=PLUGINS))
    question = normalize_question(identity_question())
    step = memory.record_step(run, '实名认证', question['prompt'], dict(type='question', **question),
                              'waiting_input', '', '', [])
    result = memory.answer_question(step, ANSWERS)
    return run, step, result


def identity_stop():
    return dict(screen='实名认证', screen_context='target_game', stop=True,
                observation='实名页面要求姓名和身份证号', reason='需要用户提供实名认证信息')


def enter(kind, source=1):
    return dict(screen='实名认证', screen_context='target_game', observation='对应输入框已聚焦',
                action=dict(type='input_text', label='填写用户已授权的实名字段', risk='navigation',
                            confidence=1, source_step=source, field_id=kind))


def submit():
    return dict(screen='实名认证', screen_context='target_game', observation='两项实名字段已填写',
                action=dict(type='tap', label='点击确认按钮', risk='navigation', confidence=1,
                            box=[.1, .6, .9, .7]))


class IdentityValidationTests(unittest.TestCase):
    def test_form_is_canonical_and_requires_explicit_consent(self):
        question = normalize_question(dict(prompt='继续认证', fields=[dict(id='real_name', type='text', label='姓名')]))
        self.assertIn(IDENTITY_NOTICE, question['prompt'])
        self.assertEqual([f['id'] for f in question['fields']], ['real_name', 'identity_number', 'allow_identity_input'])
        self.assertEqual(question['fields'][2]['label'], IDENTITY_CONSENT)
        self.assertEqual(validate_answers(question, ANSWERS), ANSWERS)
        for consent in (None, False, 'true', 'false', 1):
            with self.subTest(consent=consent), self.assertRaises(ConfigError):
                validate_answers(question, dict(ANSWERS, allow_identity_input=consent))

    def test_identity_format_checks_and_x_normalization(self):
        self.assertEqual(normalize_identity('real_name', ' 测试用户 '), NAME)
        self.assertEqual(normalize_identity('identity_number', NUMBER.lower()), NUMBER)
        for kind, value in [('real_name', '张'), ('real_name', '<script>'), ('real_name', '测试\n用户'),
                            ('identity_number', '0'*17), ('identity_number', 'A'*18), ('identity_number', 123)]:
            with self.subTest(kind=kind, value=value), self.assertRaises(ConfigError):
                normalize_identity(kind, value)

    def test_identity_aliases_and_labels_produce_explicit_consent_form(self):
        cases = [
            [dict(id='name', label='姓名'), dict(id='id_card', label='身份证号码')],
            [dict(id='full_name', type='input', label='姓名'), dict(id='id_number', type='number', label='证件号')],
            [dict(id='real_name', label='姓名'), dict(id='identity_number', label='身份证号')],
            [dict(id='realName', type='string'), dict(id='idCardNumber', type='tel')],
            [dict(id='answer', label='身份证号')],
            [dict(id='answer', label='real name')],
            [dict(id='answer', label='national id')],
            [],
        ]
        for fields in cases:
            with self.subTest(fields=fields):
                question = normalize_question(dict(prompt='当前游戏需要实名认证', fields=fields))
                self.assertEqual([field['id'] for field in question['fields']],
                                 ['real_name', 'identity_number', 'allow_identity_input'])
                self.assertEqual(question['fields'][2]['label'], IDENTITY_CONSENT)
                self.assertTrue(question['fields'][2]['required'])
                with self.assertRaises(ConfigError):
                    validate_answers(question, dict(real_name=NAME, identity_number=NUMBER))

    def test_ordinary_name_does_not_request_identity(self):
        question = normalize_question(dict(prompt='输入角色名字', fields=[dict(id='name', label='名字')]))
        self.assertEqual([field['id'] for field in question['fields']], ['name'])
        self.assertNotIn(IDENTITY_NOTICE, question['prompt'])

    def test_completed_sms_step_in_prompt_does_not_block_identity_form(self):
        question = normalize_question(dict(prompt='短信验证码已填写，当前游戏需要实名认证',
            fields=[dict(id='full_name', label='真实姓名'), dict(id='id_number', label='身份证号')]))
        self.assertEqual([field['id'] for field in question['fields']],
                         ['real_name', 'identity_number', 'allow_identity_input'])

    def test_identity_cannot_disguise_other_sensitive_requests(self):
        for label in ('密码', '支付', '人脸', '银行卡', 'password'):
            raw = identity_question()
            raw['fields'][0]['label'] = label
            with self.subTest(label=label), self.assertRaises(ConfigError):
                normalize_question(raw)
        raw = identity_question()
        raw['fields'] += [dict(id='note', type='text', label='备注'), dict(id='secret', type='text', label='密码')]
        with self.assertRaises(ConfigError):
            normalize_question(raw)
        for extra in (dict(id='sms_code', label='短信验证码'), dict(id='otp', label='验证码'),
                      dict(id='password', label='其他'), dict(id='name', type='password', label='姓名'),
                      dict(id='name', type='file', label='姓名')):
            raw = dict(prompt='当前游戏需要实名认证', fields=[dict(id='id_card', label='身份证号'), extra])
            with self.subTest(extra=extra), self.assertRaises(ConfigError):
                normalize_question(raw)

    def test_wait_or_stop_creates_form_but_success_and_face_verification_do_not(self):
        for raw in (identity_stop(), dict(screen='实名认证', action=dict(type='wait', label='等待用户提供姓名'))):
            self.assertEqual(infer_question_from_wait(raw)['fields'][0]['id'], 'real_name')
        for text in ('实名认证已完成', '已通过实名认证', '实名认证等待审核', '实名认证需要人脸识别', '实名认证支付验证'):
            self.assertIsNone(infer_question_from_wait(dict(stop=True, screen=text)))
        self.assertIsNone(infer_question_from_wait(dict(identity_stop(), done=True)))

    def test_prompts_explain_identity_form_and_reference_input(self):
        prompt = build_system_prompt(load_plugins(PLUGINS), options(plugins=PLUGINS))
        self.assertIn('allow_identity_input', prompt)
        self.assertIn('identity_number', prompt)
        self.assertNotIn('禁止询问密码、支付或实名信息', prompt)
        self.assertNotIn('遇到支付或实名验证时停止', prompt)


class IdentityMemoryTests(unittest.TestCase):
    def test_original_values_are_not_persisted_or_returned(self):
        with tempfile.TemporaryDirectory() as folder, AgentMemory(folder) as memory:
            run, step, result = seed(memory)
            self.assertEqual(result['answers'], dict(real_name='[已提供]', identity_number='[已提供]', allow_identity_input=True))
            exposed = json.dumps([result, memory.question(step), memory.goal_context(run), memory.working_context(),
                                  memory.conversation(), memory.user_answer_context(run)], ensure_ascii=False)
            dump = '\n'.join(memory.db.iterdump())
            for value in (NAME, NUMBER):
                self.assertNotIn(value, exposed)
                self.assertNotIn(value, dump)
            reference, value, allowed = input_reference(memory, run, dict(source_step=step, field_id='real_name'))
            self.assertEqual(value, NAME)
            self.assertTrue(allowed)
            self.assertEqual(reference['input_kind'], 'real_name')
            with self.assertRaises(ConfigError):
                other = memory.start_run('另一个目标', options())
                input_reference(memory, other, dict(source_step=step, field_id='real_name'))

    def test_expiration_and_restart_require_new_form(self):
        with tempfile.TemporaryDirectory() as folder, AgentMemory(folder) as memory:
            run, step, _ = seed(memory)
            with patch('slg_agent.identity_input.time.time', return_value=time.time()+601):
                with self.assertRaises(ConfigError):
                    private_value(memory.directory, step, 'real_name')
            self.assertEqual(private_values(memory.directory), [])
            _, step, _ = seed(memory, run)
            with patch.dict('slg_agent.identity_input._VALUES', {}, clear=True):
                with self.assertRaises(ConfigError):
                    input_reference(memory, run, dict(source_step=step, field_id='real_name'))

    def test_completed_fields_cannot_be_replayed_and_both_fields_authorize_submission(self):
        with tempfile.TemporaryDirectory() as folder, AgentMemory(folder) as memory:
            run, step, _ = seed(memory)
            agent = AutonomousAgent(Mock(), folder, '登录', options(plugins=PLUGINS), threading.Event(), model=Mock())
            agent.memory, agent.run_id = memory, run
            self.assertFalse(agent._identity_authorized())
            for kind in ('real_name', 'identity_number'):
                memory.record_step(run, '实名认证', '', dict(type='input_text', input_kind=kind,
                    source_step=step, field_id=kind), 'text_entered', '', '', [])
            self.assertTrue(agent._identity_authorized())
            with self.assertRaises(ConfigError):
                input_reference(memory, run, dict(source_step=step, field_id='real_name'))
            with patch.dict('slg_agent.identity_input._VALUES', {}, clear=True):
                self.assertFalse(agent._identity_authorized())

    def test_answer_api_and_conversation_only_return_redacted_values(self):
        with tempfile.TemporaryDirectory() as folder:
            aid = agent_identity('demo', 'identity-test', 'demo.slg')
            directory = Path(folder)/'agents'/aid
            with AgentMemory(directory) as memory:
                memory.set_profile(dict(id=aid, account='identity-test', package='demo.slg', platform='demo',
                                        session_id='demo', name='测试', game_name='测试'))
                run = memory.start_run('登录', {})
                q = normalize_question(identity_question())
                step = memory.record_step(run, '实名认证', q['prompt'], dict(type='question', **q), 'waiting_input', '', '', [])
            with TestClient(create_app(ROOT, Path(folder))) as client:
                headers = {'X-Playops-Token': client.get('/api/bootstrap').json()['token']}
                response = client.post(f'/api/agents/{aid}/questions/{step}/answer', headers=headers, json={'answers': ANSWERS})
                self.assertEqual(response.status_code, 200)
                conversation = client.get(f'/api/agents/{aid}/conversation')
                self.assertEqual(conversation.status_code, 200)
                for value in (NAME, NUMBER):
                    self.assertNotIn(value, json.dumps([response.json(), conversation.json()], ensure_ascii=False))


class IdentityDriverTests(unittest.TestCase):
    def test_adb_utf8_broadcast_uses_fixed_endpoint_and_explicit_kind(self):
        for kind, value in [('real_name', NAME), ('identity_number', NUMBER)]:
            device = object.__new__(ADBDevice)
            device._run = Mock(return_value=b'Broadcast completed: result=0, data="PLAYOPS_INPUT_OK"')
            device.input_text(value, input_kind=kind)
            args = device._run.call_args.args
            self.assertIn('com.playops.link/.TextInputReceiver', args)
            self.assertIn(kind, args)
            self.assertEqual(base64.b64decode(args[-1]).decode('utf-8'), value)
            self.assertNotIn(value, args)

    def test_unknown_results_stay_uncertain_without_replay(self):
        for result in (b'Broadcast completed: result=0, data="PLAYOPS_INPUT_UNCERTAIN"', b'timeout'):
            device = object.__new__(ADBDevice)
            device._run = Mock(return_value=result)
            with self.assertRaises(DeviceError) as caught:
                device.input_text(NAME, input_kind='real_name')
            self.assertNotIsInstance(caught.exception, UnsupportedAction)
            self.assertEqual(device._run.call_count, 1)
        for result in (b'Broadcast completed: result=0', b'PLAYOPS_INPUT_NOT_APPLIED', b'PLAYOPS_INPUT_UNAVAILABLE'):
            device._run = Mock(return_value=result)
            with self.assertRaises(UnsupportedAction):
                device.input_text(NAME, input_kind='real_name')

    def test_errors_never_echo_identity(self):
        device = object.__new__(ADBDevice)
        device._run = Mock(side_effect=DeviceError(NAME+NUMBER))
        with self.assertRaises(DeviceError) as caught:
            device.input_text(NAME, input_kind='real_name')
        self.assertTrue(caught.exception.__suppress_context__)
        self.assertNotIn(NAME, str(caught.exception))

    def test_emulator_and_lan_forward_identity_kind_and_require_capability(self):
        emulator = object.__new__(AndroidEmulatorDevice)
        target = Mock()
        emulator._device = Mock(return_value=target)
        emulator.input_text(NAME, input_kind='real_name')
        target.paste_text.assert_called_once_with(NAME, emulator._input_clipboard, input_kind='real_name')
        linked = Mock(record=dict(capabilities=['input_text', 'identity_input']))
        LanDevice(linked).input_text(NUMBER, input_kind='identity_number')
        linked.request.assert_called_once_with('input_text', timeout=10, text=NUMBER, input_kind='identity_number')
        linked.record['capabilities'] = ['input_text']
        with self.assertRaises(UnsupportedAction):
            LanDevice(linked).input_text(NAME, input_kind='real_name')

    def test_identity_cannot_use_default_digit_input_or_password_kind(self):
        device = object.__new__(ADBDevice)
        device._run = Mock()
        for value, kind in [(NAME, None), (NUMBER, None), ('secret', 'password')]:
            with self.assertRaises(UnsupportedAction):
                device.input_text(value, input_kind=kind)
        device._run.assert_not_called()


class IdentityLoopTests(unittest.TestCase):
    def make_agent(self, folder, decisions):
        stop, model = threading.Event(), Mock()
        model.complete.side_effect = decisions
        device = Mock(screenshot=Mock(return_value=frame(True)), accessibility_nodes=Mock(return_value=NODES))
        agent = AutonomousAgent(device, folder, '完成当前游戏登录', options(plugins=PLUGINS), stop, model=model)
        def answer(memory, step):
            q = memory.question(step)['action']
            values = ANSWERS if any(f['id'] == 'real_name' for f in q['fields']) else {'choice': '继续'}
            result = memory.answer_question(step, values)
            return result['answers'], 0, False
        return agent, device, model, answer

    def test_login_transition_stop_opens_form_and_continues_through_submission(self):
        with tempfile.TemporaryDirectory() as folder:
            focus_name = dict(screen='实名认证', screen_context='target_game', observation='姓名框可见',
                action=dict(type='tap', label='聚焦姓名输入框', risk='navigation', confidence=1, box=NODES[0]['box']))
            focus_number = dict(screen='实名认证', screen_context='target_game', observation='身份证号框可见',
                action=dict(type='tap', label='聚焦身份证号输入框', risk='navigation', confidence=1, box=NODES[1]['box']))
            agent, device, model, answer = self.make_agent(folder, [identity_stop(), focus_name,
                enter('real_name'), focus_number, enter('identity_number'), submit(),
                dict(screen='游戏主界面', done=True, reason='进入游戏')])
            with patch.object(agent, '_await_answer', side_effect=answer), patch.object(agent.stop, 'wait', return_value=False):
                result = agent.run()
            self.assertEqual(result['status'], 'completed', result)
            self.assertEqual(device.input_text.call_count, 2)
            self.assertEqual(device.tap.call_count, 3)
            self.assertEqual(device.input_text.call_args_list[0].args, (NAME,))
            self.assertEqual(device.input_text.call_args_list[0].kwargs, {'input_kind': 'real_name'})
            self.assertEqual(device.input_text.call_args_list[1].kwargs, {'input_kind': 'identity_number'})
            for call in model.complete.call_args_list:
                for value in (NAME, NUMBER):
                    self.assertNotIn(value, call.args[1])
            with AgentMemory(folder) as memory:
                self.assertEqual(memory.unresolved(), [])
                self.assertEqual(sum(s['outcome'] == 'text_entered' for s in memory.recent(30)), 2)

    def test_identity_form_is_available_after_three_ordinary_questions(self):
        ordinary = dict(skill='ask_user', prompt='请选择', fields=[dict(id='choice', type='text', label='选择')])
        with tempfile.TemporaryDirectory() as folder:
            agent, _, _, answer = self.make_agent(folder, [ordinary]*3+[identity_stop(), dict(done=True, reason='观察结束')])
            with patch.object(agent, '_await_answer', side_effect=answer) as asked, patch.object(agent.stop, 'wait', return_value=False):
                result = agent.run()
            self.assertEqual(result['status'], 'completed')
            self.assertEqual(asked.call_count, 4)

    def test_aliased_identity_form_is_available_after_three_ordinary_questions(self):
        ordinary = dict(skill='ask_user', prompt='请选择', fields=[dict(id='choice', type='text', label='选择')])
        aliased = dict(skill='ask_user', prompt='当前游戏需要实名认证',
                       fields=[dict(id='name', label='姓名'), dict(id='id_card', type='number', label='身份证号')])
        with tempfile.TemporaryDirectory() as folder:
            agent, _, _, answer = self.make_agent(folder, [ordinary]*3+[aliased, dict(done=True)])
            with patch.object(agent, '_await_answer', side_effect=answer) as asked, patch.object(agent.stop, 'wait', return_value=False):
                result = agent.run()
            self.assertEqual(result['status'], 'completed', result)
            self.assertEqual(asked.call_count, 4)

    def test_repeat_stop_after_answer_does_not_create_another_form(self):
        with tempfile.TemporaryDirectory() as folder:
            agent, _, _, answer = self.make_agent(folder, [identity_stop(), identity_stop(),
                identity_question(), enter('real_name'), enter('identity_number'), submit(), dict(done=True)])
            with patch.object(agent, '_await_answer', side_effect=answer) as asked, patch.object(agent.stop, 'wait', return_value=False):
                result = agent.run()
            self.assertEqual(result['status'], 'completed', result)
            self.assertEqual(asked.call_count, 1)

    def test_submit_requires_both_verified_fields_and_does_not_block_focus(self):
        raw = dict(screen='实名认证', observation='输入界面')
        for label in ('确认', '提交', '实名认证按钮', '确定', 'confirm'):
            self.assertTrue(AutonomousAgent._identity_submission(raw, dict(type='tap', label=label)))
        for label in ('姓名输入框', '聚焦身份证号输入框', '勾选实名协议'):
            self.assertFalse(AutonomousAgent._identity_submission(raw, dict(type='tap', label=label)))
        with tempfile.TemporaryDirectory() as folder:
            agent, device, _, _ = self.make_agent(folder, [submit(), dict(done=True)])
            with patch.object(agent.stop, 'wait', return_value=False):
                agent.run()
            device.tap.assert_not_called()

    def test_expired_input_reopens_form(self):
        with tempfile.TemporaryDirectory() as folder, AgentMemory(folder) as memory:
            run, step, _ = seed(memory)
            agent, _, _, _ = self.make_agent(folder, [])
            agent.memory, agent.run_id = memory, run
            with patch.dict('slg_agent.identity_input._VALUES', {}, clear=True):
                prepared = agent._prepare_user_input(enter('real_name', step))
            self.assertEqual(prepared['skill'], 'ask_user')
            self.assertEqual(prepared['fields'][0]['id'], 'real_name')

    def test_screenshots_and_candidates_hide_identity_and_keep_masks_on_empty_nodes(self):
        with tempfile.TemporaryDirectory() as folder:
            agent, device, _, _ = self.make_agent(folder, [])
            agent.identity_mask_required = True
            first = agent._screenshot()
            with Image.open(io.BytesIO(first.png)) as image:
                self.assertEqual(image.getpixel((20, 50)), (23, 32, 25))
            device.accessibility_nodes.return_value = []
            fallback = agent._screenshot()
            self.assertEqual(first.png, fallback.png)
            device.accessibility_nodes.side_effect = DeviceError('node read failed')
            self.assertEqual(first.png, agent._screenshot().png)
            agent.identity_mask_boxes = []
            with self.assertRaises(DeviceError):
                agent._screenshot(attempts=1)
            device.accessibility_nodes.side_effect = None
            device.accessibility_nodes.return_value = [dict(NODES[0], text=NAME), dict(NODES[1], text=NUMBER)]
            regions = agent._candidate_regions(frame())
            self.assertNotIn(NAME, json.dumps(regions, ensure_ascii=False))
            self.assertNotIn(NUMBER, json.dumps(regions, ensure_ascii=False))
            self.assertEqual(regions[0]['resource_id'], NODES[0]['resource_id'])


if __name__ == '__main__':
    unittest.main()

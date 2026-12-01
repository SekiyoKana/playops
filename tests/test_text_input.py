import json
import queue
import tempfile
import threading
import unittest
import xml.etree.ElementTree as ET
from types import SimpleNamespace
from unittest.mock import Mock, patch

from slg_agent.agent_memory import AgentMemory
from slg_agent.autonomous import AutonomousAgent, validate_decision
from slg_agent.device import ADBDevice, DemoDevice
from slg_agent.device_link import LanDevice, LinkedDevice, DeviceLinkServer
from slg_agent.emulator import AndroidEmulatorDevice
from slg_agent.errors import ConfigError, DeviceError, UnsupportedAction
from slg_agent.platform import SynchronizedDevice
from slg_agent.questions import normalize_question, validate_answers
from slg_agent.text_input import (normalize_phone, phone_reference, input_reference,
                                  sms_code_question, SMS_CODE_NOTICE)
from tests.test_assistant_updates import options, finished
from tests.test_screen_memory import frame

PHONE='00000000000'


def phone_question():
    return normalize_question(dict(prompt='请提供当前游戏要填写的手机号',fields=[dict(id='phone',type='text',label='手机号',required=True)]))


def seed_phone(memory, consent=True):
    run=memory.start_run('填写手机号',options(goal_mode=True))
    question=phone_question()
    if not consent:
        question['fields']=[dict(id='phone',type='text',label='手机号',required=True)]
    action=dict(type='question',**question,answer=dict(phone=PHONE))
    if consent:action['answer']['allow_device_input']=True
    step=memory.record_step(run,'需要输入',question['prompt'],action,'answered','','',[],f'手机号：{PHONE}')
    return run,step


class PhoneReferenceTests(unittest.TestCase):
    def test_phone_answer_requires_explicit_permission(self):
        question=phone_question()
        self.assertEqual(question['fields'][0]['input_kind'],'phone')
        self.assertEqual(question['fields'][-1]['id'],'allow_device_input')
        with self.assertRaises(ConfigError):validate_answers(question,{'phone':PHONE,'allow_device_input':False})
        for consent in ('true','false',1):
            with self.assertRaises(ConfigError):validate_answers(question,{'phone':PHONE,'allow_device_input':consent})
        with self.assertRaises(ConfigError):validate_answers(question,{'phone':'not-a-number','allow_device_input':True})
        self.assertEqual(normalize_phone('+00 (000) 000-000'),'+00000000000')
        for value in ('123;reboot','12345\n','+12abc345','12','1'*16):
            with self.subTest(value=value),self.assertRaises(ConfigError):normalize_phone(value)

    def test_context_redacts_value_but_reference_can_resolve_it(self):
        with tempfile.TemporaryDirectory() as folder,AgentMemory(folder) as memory:
            run,step=seed_phone(memory)
            ref,value,allowed=phone_reference(memory,run,dict(source_step=step,field_id='phone'))
            self.assertEqual(value,PHONE);self.assertTrue(allowed)
            self.assertNotIn(PHONE,json.dumps(memory.working_context()))
            self.assertNotIn(PHONE,json.dumps(memory.goal_context(run)))
            other=memory.start_run('另一个目标',options())
            with self.assertRaises(ConfigError):phone_reference(memory,other,ref)

    def test_literal_text_is_not_accepted_from_model(self):
        action=dict(type='input_text',risk='navigation',label='填写手机号',confidence=1,
                    source_step=1,field_id='phone')
        self.assertEqual(validate_decision({'action':action},['navigation'])['field_id'],'phone')
        with self.assertRaises(ConfigError):validate_decision({'action':dict(action,text=PHONE)},['navigation'])

    def test_keyboard_key_cannot_snap_to_login_button(self):
        action=dict(type='tap',label="点击数字键盘上的'1'键",box=[.1,.5,.8,.6])
        with self.assertRaises(ConfigError):
            AutonomousAgent.snap_tap_region(action,[dict(source='accessibility',clickable=True,label='进入游戏',box=[.1,.5,.8,.6])])


class InputDeviceTests(unittest.TestCase):
    def adb(self, initial='', password=False, focused=True, fail=False):
        device=object.__new__(ADBDevice)
        state={'text':initial}
        def run(*args):
            if args[:3]==('shell','uiautomator','dump'):
                return ('UI hierchary dumped to: '+args[3]).encode()
            if args[:3]==('shell','cat','/sdcard/playops-input.xml'):
                return ('<hierarchy><node class="android.widget.EditText" focused="%s" password="%s" text="%s"/></hierarchy>'%
                        (str(focused).lower(),str(password).lower(),state['text'])).encode()
            if args[:3]==('shell','input','text'):
                if fail:raise DeviceError('failed '+PHONE)
                state['text']=args[3]
            return b'ok'
        device._run=Mock(side_effect=run)
        return device

    def test_adb_replaces_existing_digits_and_checks_result(self):
        device=self.adb('12')
        device.input_text(PHONE)
        device._run.assert_any_call('shell','input','keyevent','123')
        device._run.assert_any_call('shell','input','keyevent','67','67')
        device._run.assert_any_call('shell','input','text',PHONE)
        before=device._run.call_count
        device.input_text(PHONE)
        self.assertEqual(device._run.call_count-before,2)

    def test_unfocused_and_password_fields_are_not_modified(self):
        for kwargs in ({'password':True},{'focused':False}):
            device=self.adb(**kwargs)
            with self.assertRaises(UnsupportedAction):device.input_text(PHONE)
            self.assertFalse(any(call.args[:2]==('shell','input') for call in device._run.call_args_list))

    def test_formatted_phone_already_present_is_not_entered_again(self):
        device=self.adb('000\u00a00000 0000')
        device.input_text(PHONE)
        self.assertFalse(any(call.args[:2]==('shell','input') for call in device._run.call_args_list))

    def test_failed_dump_never_reads_old_xml_and_retries_without_input_replay(self):
        device=self.adb()
        original=device._run.side_effect
        dumps=[]
        def run(*args):
            if args[:3]==('shell','uiautomator','dump'):
                dumps.append(args)
                if len(dumps) in (1,3):
                    return b'ERROR: could not get idle state.'
            return original(*args)
        device._run.side_effect=run
        with patch('slg_agent.device.time.sleep'):
            device.input_text(PHONE)
        self.assertEqual(len(dumps),4)
        self.assertEqual(sum(call.args[:2]==('shell','cat') for call in device._run.call_args_list),2)
        self.assertEqual(sum(call.args[:3]==('shell','input','text') for call in device._run.call_args_list),1)

    def test_readback_retries_parse_errors_and_delayed_text_without_retyping(self):
        device=self.adb()
        original=device._run.side_effect
        reads=[]
        def run(*args):
            if args[:2]==('shell','cat'):
                reads.append(args)
                if len(reads)==2:return b'<invalid'
                if len(reads)==3:return b'<hierarchy><node class="android.widget.EditText" focused="true" text=""/></hierarchy>'
            return original(*args)
        device._run.side_effect=run
        with patch('slg_agent.device.time.sleep'):
            device.input_text(PHONE)
        self.assertEqual(len(reads),4)
        self.assertEqual(sum(call.args[:3]==('shell','input','text') for call in device._run.call_args_list),1)

    def test_lost_input_response_is_verified_without_replaying_the_command(self):
        device=self.adb()
        original=device._run.side_effect
        def run(*args):
            result=original(*args)
            if args[:3]==('shell','input','text'):
                raise DeviceError('transport response lost '+PHONE)
            return result
        device._run.side_effect=run
        device.input_text(PHONE)
        self.assertEqual(sum(call.args[:3]==('shell','input','text') for call in device._run.call_args_list),1)

    def test_readback_tracks_original_field_when_focus_and_bounds_change(self):
        device=self.adb()
        original=device._run.side_effect
        state={'sent':False}
        def run(*args):
            if args[:3]==('shell','input','text'):
                state['sent']=True
            if args[:2]==('shell','cat'):
                value=PHONE if state['sent'] else ''
                focused='false' if state['sent'] else 'true'
                y='100' if state['sent'] else '200'
                return (f'<hierarchy><node package="game" resource-id="game:id/phone" class="android.widget.EditText" focused="{focused}" bounds="[0,0][100,{y}]" text="{value}"/>'
                        '<node package="game" resource-id="game:id/code" class="android.widget.EditText" focused="true" text=""/></hierarchy>').encode()
            return original(*args)
        device._run.side_effect=run
        device.input_text(PHONE)
        self.assertEqual(sum(call.args[:3]==('shell','input','text') for call in device._run.call_args_list),1)

    def test_wrong_field_matching_value_does_not_confirm_the_input(self):
        before=ET.fromstring('<hierarchy><node resource-id="game:id/phone" class="android.widget.EditText" focused="true" text=""/></hierarchy>')
        after=ET.fromstring(f'<hierarchy><node resource-id="game:id/phone" class="android.widget.EditText" focused="false" text=""/>'
                           f'<node resource-id="game:id/code" class="android.widget.EditText" focused="true" text="{PHONE}"/></hierarchy>')
        node=ADBDevice._updated_input(after,next(before.iter('node')))
        self.assertEqual(node.get('text'),'')

    def test_exhausted_readback_retries_remain_uncertain_and_never_retype(self):
        device=self.adb(fail=True)
        with patch('slg_agent.device.time.sleep'),self.assertRaises(DeviceError) as caught:
            device.input_text(PHONE)
        self.assertIn('输入框回读不匹配',str(caught.exception))
        self.assertNotIn(PHONE,str(caught.exception))
        self.assertEqual(sum(call.args[:3]==('shell','input','text') for call in device._run.call_args_list),1)

    def test_native_input_errors_do_not_echo_phone(self):
        device=self.adb(fail=True)
        with self.assertRaises(DeviceError) as caught:device.input_text(PHONE)
        self.assertNotIn(PHONE,str(caught.exception))
        self.assertTrue(caught.exception.__suppress_context__)

    def test_emulator_and_lan_forward_input_and_trace_omits_value(self):
        emulator=object.__new__(AndroidEmulatorDevice)
        target=Mock();emulator._device=Mock(return_value=target)
        emulator.input_text(PHONE);target.paste_text.assert_called_once_with(PHONE, emulator._input_clipboard, input_kind=None)
        linked=Mock(record={'capabilities':['input_text']})
        LanDevice(linked).input_text(PHONE)
        linked.request.assert_called_once_with('input_text',timeout=10,text=PHONE)
        linked.record['capabilities']=[]
        with self.assertRaises(UnsupportedAction):LanDevice(linked).input_text(PHONE)
        wrapped=SynchronizedDevice(Mock(identity='test'))
        wrapped.input_text(PHONE)
        self.assertNotIn(PHONE,json.dumps(wrapped.latest_input))
        self.assertEqual(wrapped.latest_input['length'],len(PHONE))

    def test_auth_refreshes_new_client_capability_without_repairing(self):
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            server=DeviceLinkServer(Path(folder)/'links.json',port=0)
            record=dict(id='phone-123',token='test-token',capabilities=['home'],versionCode=5)
            linked=LinkedDevice(server,record);server.devices[linked.id]=linked
            connection=Mock()
            server._auth(connection,dict(token='test-token',device=dict(id=linked.id,versionCode=6,versionName='1.3.1',capabilities=['home','input_text'])))
            self.assertIn('input_text',linked.record['capabilities'])
            self.assertEqual(linked.record['versionCode'],6)
            server.close()


class PhoneLoopTests(unittest.TestCase):
    def keyboard(self):
        return dict(screen='注册/登录界面',screen_context='target_game',observation='手机号输入框已聚焦，数字键盘已打开',
                    action=dict(type='tap',label="点击数字键盘的'1'键输入手机号",risk='navigation',confidence=1,box=[.1,.5,.9,.6]))

    def test_phone_answer_is_entered_once_without_keyboard_taps(self):
        with tempfile.TemporaryDirectory() as folder:
            stop,model,device=threading.Event(),Mock(),Mock(screenshot=Mock(return_value=frame()))
            model.complete.side_effect=[dict(skill='ask_user',**phone_question()),self.keyboard(),
                                        dict(screen='注册/登录',done=True,reason='手机号已填写')]
            agent=AutonomousAgent(device,folder,'填写手机号',options(goal_mode=True,plugins=['mobile_use','user_select','memory']),stop,model=model)
            def answer(memory,step):
                result=memory.answer_question(step,dict(phone=PHONE,allow_device_input=True))
                return result['answers'],0,False
            with patch.object(agent,'_await_answer',side_effect=answer),patch.object(stop,'wait',return_value=False):result=agent.run()
            self.assertEqual(result['status'],'completed')
            self.assertEqual(model.complete.call_count,3)
            device.input_text.assert_called_once_with(PHONE);device.tap.assert_not_called()
            self.assertNotIn(PHONE,model.complete.call_args_list[1].args[1])
            with AgentMemory(folder) as memory:
                self.assertEqual(memory.unresolved(),[])
                typed=next(step for step in memory.recent() if step['action'].get('type')=='input_text')
                self.assertNotIn(PHONE,json.dumps(typed['action']))

    def test_legacy_answer_can_be_reused_after_confirmation(self):
        with tempfile.TemporaryDirectory() as folder:
            with AgentMemory(folder) as memory:
                run,step=seed_phone(memory,consent=False);memory.finish(run,'paused','等待处理')
            stop,model,device=threading.Event(),Mock(),Mock(screenshot=Mock(return_value=frame()))
            model.complete.side_effect=[self.keyboard(),self.keyboard(),
                                        dict(screen='注册/登录',done=True,reason='手机号已填写')]
            agent=AutonomousAgent(device,folder,'填写手机号',options(goal_mode=True,resume=True,plugins=['mobile_use','user_select','memory']),stop,model=model)
            def answer(memory,question):
                self.assertNotIn(PHONE,memory.question(question)['action']['prompt'])
                result=memory.answer_question(question,dict(allow_device_input=True))
                return result['answers'],0,False
            with patch.object(agent,'_await_answer',side_effect=answer),patch.object(stop,'wait',return_value=False):result=agent.run()
            self.assertEqual(result['status'],'completed')
            self.assertEqual(model.complete.call_count,3)
            device.input_text.assert_called_once_with(PHONE);device.tap.assert_not_called()

    def test_sms_request_and_code_field_are_allowed(self):
        raw = dict(screen='注册/登录界面', observation='手机号已填写')
        for label in ('获取', '获取验证码', '发送短信', '发送验证码', '点击验证码输入框', 'send code', 'get code'):
            with self.subTest(label=label):
                self.assertFalse(AutonomousAgent._phone_submission(raw, dict(type='tap', label=label)))
        self.assertFalse(AutonomousAgent._phone_submission(raw,
                        dict(type='tap', label='点击获取验证码', snap_label='获取')))

    def test_login_submit_is_still_blocked(self):
        raw = dict(screen='注册/登录界面', observation='手机号已填写')
        for label in ('进入游戏', '登录按钮', '注册按钮', 'sign in', 'log in'):
            with self.subTest(label=label):
                self.assertTrue(AutonomousAgent._phone_submission(raw, dict(type='tap', label=label)))
        self.assertTrue(AutonomousAgent._phone_submission(raw,
                        dict(type='tap', label='输入手机号', snap_label='进入游戏')))

    def test_sms_request_reaches_device_after_candidate_snapping(self):
        with tempfile.TemporaryDirectory() as folder:
            stop, model, device = threading.Event(), Mock(), Mock()
            device.screenshot.side_effect = lambda: frame(True) if device.tap.called else frame()
            box = [.62, .46, .85, .50]
            model.complete.side_effect = [dict(screen='注册/登录', screen_context='target_game',
                observation='手机号已填写，获取按钮可见',
                action=dict(type='tap', label='点击获取验证码', risk='navigation', confidence=.98, box=box)),
                dict(screen='注册/登录', stop=True, screen_context='blocked', reason='验证码已发送，请在设备中填写')]
            events = []
            agent = AutonomousAgent(device, folder, '点击获取验证码',
                options(goal_mode=True, plugins=['mobile_use']), stop, model=model, emit=events.append)
            regions = [dict(source='accessibility', clickable=True, label='请输入手机号注册/登录',
                            box=[.3, .38, .8, .43], bounds=[30, 76, 80, 86], confidence=1.0),
                       dict(source='accessibility', clickable=True, label='请输入短信验证码',
                            box=[.3, .46, .6, .50], bounds=[30, 92, 60, 100], confidence=1.0),
                       dict(source='accessibility', clickable=True, label='获取',
                            box=box, bounds=[62, 92, 85, 100], confidence=1.0)]
            with patch.object(agent, '_candidate_regions', return_value=regions), patch.object(stop, 'wait', return_value=False):
                result = agent.run()
            device.tap.assert_called_once_with(round(.735*99), round(.48*199))
            device.input_text.assert_not_called()
            self.assertEqual(events[-1]['actions'], 1)
            self.assertEqual(events[-1]['model_calls'], 2)
            self.assertEqual(result['status'], 'stopped')
            with AgentMemory(folder) as memory:
                steps = memory.recent()
                self.assertFalse(any(step['outcome'] == 'decision_error' for step in steps))
                clicked = next(step for step in steps if step['action'].get('type') == 'tap')
                self.assertEqual(clicked['action']['snapped'], 'R3')


class SmsCodeTests(unittest.TestCase):
    def test_phone_and_sms_login_keep_running_while_waiting_for_answers(self):
        with tempfile.TemporaryDirectory() as folder:
            stop, model, device = threading.Event(), Mock(), Mock()
            device.screenshot.side_effect = lambda: frame(device.tap.call_count % 2 == 1)
            questions, sources, events, results = queue.Queue(), {}, [], []
            calls = []
            def tap(label, box):
                return dict(screen='注册/登录', screen_context='target_game',
                    observation='当前游戏手机号登录窗口',
                    action=dict(type='tap', label=label, risk='navigation', confidence=.98, box=box))
            def complete(system, prompt, image):
                calls.append(prompt)
                index = len(calls)
                if index == 1:
                    return dict(skill='ask_user', prompt='请选择当前游戏登录方式', fields=[
                        dict(id='login_method', type='select', label='登录方式', options=['phone', 'wechat'])])
                if index == 2:
                    return dict(skill='ask_user', **phone_question())
                if index == 3:
                    return tap('点击手机号输入框', [.3, .38, .8, .43])
                if index == 4:
                    return dict(screen='注册/登录', screen_context='target_game',
                        action=dict(type='input_text', label='填写手机号', risk='navigation', confidence=1,
                                    source_step=sources['phone'], field_id='phone'))
                if index == 5:
                    return tap('获取验证码', [.62, .46, .85, .50])
                if index == 6:
                    return sms_code_question()
                if index == 7:
                    return tap('点击短信验证码输入框', [.3, .46, .6, .50])
                if index == 8:
                    return dict(screen='注册/登录', screen_context='target_game',
                        action=dict(type='input_text', label='填写短信验证码', risk='navigation', confidence=1,
                                    source_step=sources['sms_code'], field_id='sms_code'))
                if index == 9:
                    return tap('进入游戏', [.3, .53, .85, .59])
                return dict(screen='主城', screen_context='target_game', done=True, reason='已登录游戏')
            model.complete.side_effect = complete
            def emit(event):
                events.append(event)
                if event.get('question'):
                    questions.put(event['question'])
            agent = AutonomousAgent(device, folder, '使用手机号登录当前游戏',
                options(goal_mode=True, plugins=['mobile_use', 'user_select']), stop, model=model, emit=emit)
            regions = [dict(source='accessibility', clickable=True, label=label, box=box,
                            bounds=[round(box[0]*100), round(box[1]*200), round(box[2]*100), round(box[3]*200)], confidence=1)
                       for label, box in [('请输入手机号注册/登录', [.3, .38, .8, .43]),
                                          ('请输入短信验证码', [.3, .46, .6, .50]),
                                          ('获取', [.62, .46, .85, .50]), ('进入游戏', [.3, .53, .85, .59])]]
            worker = threading.Thread(target=lambda: results.append(agent.run()), daemon=True)
            with patch.object(agent, '_candidate_regions', return_value=regions):
                worker.start()
                try:
                    for field, answer in [('login_method', {'login_method': 'phone'}),
                                          ('phone', {'phone': PHONE, 'allow_device_input': True}),
                                          ('sms_code', {'sms_code': '042681'})]:
                        try:
                            question = questions.get(timeout=6)
                        except queue.Empty:
                            self.fail('登录循环未继续到下一项用户输入：'+field)
                        sources[field] = question['step_id']
                        with AgentMemory(folder, initialize=False) as memory:
                            self.assertEqual(memory.latest_run()['status'], 'running')
                            self.assertEqual(memory.question(question['step_id'])['outcome'], 'waiting_input')
                            self.assertEqual(question['fields'][0]['id'], field)
                            memory.answer_question(question['step_id'], answer)
                    worker.join(timeout=10)
                    self.assertFalse(worker.is_alive())
                finally:
                    stop.set()
                    worker.join(timeout=3)
            self.assertEqual(results[0]['status'], 'completed', results)
            self.assertEqual([call.args[0] for call in device.input_text.call_args_list], [PHONE, '042681'])
            self.assertEqual(device.tap.call_count, 4)
            self.assertEqual(len(calls), 10)
            self.assertFalse(any(event.get('status') == 'paused' for event in events))
            with AgentMemory(folder, initialize=False) as memory:
                self.assertEqual(memory.stats()['runs'], 1)
                state = memory.goal_state(results[0]['id'])
                self.assertEqual(state['status'], 'completed')
                self.assertEqual(state['progress']['phone_input']['status'], 'entered')
                self.assertEqual(state['progress']['sms_input']['status'], 'entered')

    def seed_code(self, memory):
        run = memory.start_run('登录当前游戏', options(goal_mode=True))
        question = normalize_question(sms_code_question())
        step = memory.record_step(run, '需要你的输入', question['prompt'],
            dict(type='question', **question), 'waiting_input', '', '', [], '')
        memory.answer_question(step, {'sms_code': '042681'})
        return run, dict(source_step=step, field_id='sms_code')

    def test_form_accepts_only_numeric_code_and_explains_automatic_entry(self):
        question = normalize_question(sms_code_question())
        self.assertIn(SMS_CODE_NOTICE, question['prompt'])
        self.assertEqual(question['fields'][0]['input_kind'], 'sms_code')
        self.assertEqual(len(question['fields']), 1)
        for value in ('0000', '042681', '12345678'):
            self.assertEqual(validate_answers(question, {'sms_code': value}), {'sms_code': value})
        for value in ('123', '123456789', '123;reboot', '１２３４', 'code', 42681):
            with self.subTest(value=value), self.assertRaises(ConfigError):
                validate_answers(question, {'sms_code': value})
        for forbidden in ('密码', '支付', '身份证'):
            with self.subTest(forbidden=forbidden), self.assertRaises(ConfigError):
                normalize_question(dict(prompt='请输入'+forbidden, fields=sms_code_question()['fields']))
        with self.assertRaises(ConfigError):
            normalize_question(dict(prompt='请输入信息', fields=[dict(id='sms_code', type='text', label='密码')]))

    def test_sms_aliases_use_validated_reference_and_redaction(self):
        for identifier, label, kind in (
                ('smsCode', '手机收到的验证码', 'number'), ('verify_code', '验证码', None),
                ('code', '收到的验证码', 'tel'), ('verificationCode', '短信校验码', 'input'),
                ('login_code', '短信动态码', None)):
            with self.subTest(identifier=identifier), tempfile.TemporaryDirectory() as folder, AgentMemory(folder) as memory:
                raw = dict(prompt='请输入当前游戏的短信验证码',
                           fields=[dict(id=identifier, label=label, type=kind)])
                question = normalize_question(raw)
                field = question['fields'][0]
                self.assertEqual(field['input_kind'], 'sms_code')
                self.assertEqual(field['type'], 'text')
                self.assertEqual(field['max_length'], 8)
                self.assertIn(SMS_CODE_NOTICE, question['prompt'])
                run = memory.start_run('登录', options())
                step = memory.record_step(run, '短信登录', question['prompt'], dict(type='question', **question),
                                          'waiting_input', '', '', [])
                memory.answer_question(step, {field['id']: '042681'})
                reference, value, allowed = input_reference(memory, run, dict(source_step=step, field_id=field['id']))
                self.assertEqual((reference['input_kind'], value, allowed), ('sms_code', '042681', True))
                self.assertNotIn(value, json.dumps(memory.working_context()))
                self.assertNotIn(value, json.dumps(memory.conversation()))

    def test_reference_is_scoped_expires_and_cannot_be_replayed(self):
        with tempfile.TemporaryDirectory() as folder, AgentMemory(folder) as memory:
            run, action = self.seed_code(memory)
            ref, value, allowed = input_reference(memory, run, action)
            self.assertEqual(value, '042681')
            self.assertTrue(allowed)
            self.assertEqual(ref['input_kind'], 'sms_code')
            self.assertNotIn(value, json.dumps(memory.working_context()))
            self.assertNotIn(value, json.dumps(memory.goal_context(run)))
            self.assertNotIn(value, json.dumps(memory.conversation()))
            other = memory.start_run('另一个目标', options())
            with self.assertRaises(ConfigError):
                input_reference(memory, other, action)
            answered = memory.question(action['source_step'])['action']['answered']
            with patch('slg_agent.text_input.time.time', return_value=answered+601), self.assertRaises(ConfigError):
                input_reference(memory, run, action)
            memory.record_step(run, '注册/登录', '已填写验证码', dict(type='input_text', **ref),
                               'text_entered', '', '', [], '')
            with self.assertRaises(ConfigError):
                input_reference(memory, run, action)

    def test_four_digit_code_reaches_adb_and_lan_without_password_input(self):
        device = InputDeviceTests().adb()
        device.input_text('0042')
        device._run.assert_any_call('shell', 'input', 'text', '0042')
        linked = Mock(record={'capabilities': ['input_text']})
        LanDevice(linked).input_text('0042')
        linked.request.assert_called_once_with('input_text', timeout=10, text='0042')

    def test_keyboard_code_entry_uses_reference_and_expired_answer_is_requested_again(self):
        with tempfile.TemporaryDirectory() as folder, AgentMemory(folder) as memory:
            run, reference = self.seed_code(memory)
            agent = AutonomousAgent(Mock(), folder, '登录当前游戏',
                options(plugins=['mobile_use', 'user_select']), threading.Event(), model=Mock())
            agent.memory, agent.run_id = memory, run
            raw = dict(screen='注册/登录', observation='短信验证码输入框已聚焦',
                action=dict(type='tap', label='点击数字键盘填写短信验证码', box=[.1, .7, .3, .8]))
            prepared = agent._prepare_user_input(raw)
            self.assertEqual(prepared['action']['type'], 'input_text')
            self.assertEqual(prepared['action']['input_kind'], 'sms_code')
            self.assertEqual(prepared['action']['source_step'], reference['source_step'])
            answered = memory.question(reference['source_step'])['action']['answered']
            with patch('slg_agent.text_input.time.time', return_value=answered+601):
                renewed = agent._prepare_user_input(raw)
            self.assertEqual(renewed['skill'], 'ask_user')
            self.assertEqual(renewed['fields'][0]['id'], 'sms_code')

    def test_sms_request_answer_entry_and_login_complete_in_one_run(self):
        for fallback in (False, True):
            with self.subTest(fallback=fallback), tempfile.TemporaryDirectory() as folder:
                stop, model, device = threading.Event(), Mock(), Mock()
                device.screenshot.side_effect = lambda: frame(device.tap.called)
                source = {}
                calls = []
                def tap(label, box):
                    return dict(screen='注册/登录', screen_context='target_game', observation='手机号已填写',
                        action=dict(type='tap', label=label, risk='navigation', confidence=.98, box=box))
                def complete(system, prompt, image):
                    calls.append(prompt)
                    if len(calls) == 1:
                        return tap('获取验证码', [.62, .46, .85, .50])
                    if len(calls) == 2:
                        if fallback:
                            return dict(screen='注册/登录', screen_context='blocked', stop=True,
                                observation='短信验证码已发送，获取按钮进入倒计时',
                                reason='Verification code is sensitive information; please enter the received SMS code on the device.')
                        return sms_code_question()
                    if len(calls) == 3:
                        return tap('点击短信验证码输入框', [.3, .46, .6, .50])
                    if len(calls) == 4:
                        return dict(screen='注册/登录', screen_context='target_game',
                            action=dict(type='input_text', risk='navigation', confidence=1,
                                label='填写短信验证码', source_step=source['step'], field_id='sms_code'))
                    if len(calls) == 5:
                        return tap('进入游戏', [.3, .53, .85, .59])
                    return dict(screen='主城', screen_context='target_game', done=True, reason='已登录游戏')
                model.complete.side_effect = complete
                agent = AutonomousAgent(device, folder, '登录当前游戏',
                    options(goal_mode=True, plugins=['mobile_use', 'user_select']), stop, model=model)
                regions = [dict(source='accessibility', clickable=True, label=label, box=box,
                                bounds=[round(box[0]*100), round(box[1]*200), round(box[2]*100), round(box[3]*200)], confidence=1)
                           for label, box in [('短信验证码', [.3, .46, .6, .50]), ('获取', [.62, .46, .85, .50]),
                                              ('进入游戏', [.3, .53, .85, .59])]]
                def answer(memory, step):
                    source['step'] = step
                    self.assertIn(SMS_CODE_NOTICE, memory.question(step)['action']['prompt'])
                    result = memory.answer_question(step, {'sms_code': '042681'})
                    self.assertNotIn('042681', result['summary'])
                    return result['answers'], 0, False
                with patch.object(agent, '_candidate_regions', return_value=regions), \
                        patch.object(agent, '_await_answer', side_effect=answer), patch.object(stop, 'wait', return_value=False):
                    result = agent.run()
                self.assertEqual(result['status'], 'completed', result)
                device.input_text.assert_called_once_with('042681')
                self.assertEqual(device.tap.call_count, 3)
                self.assertEqual(len(calls), 6)
                self.assertTrue(all('042681' not in prompt for prompt in calls))
                with AgentMemory(folder) as memory:
                    self.assertFalse(any(step['outcome'] == 'decision_error' for step in memory.recent()))

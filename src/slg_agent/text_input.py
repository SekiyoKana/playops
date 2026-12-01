"""Device input references user-provided phone numbers and SMS login codes."""
from __future__ import annotations

import copy
import re
import time

from .errors import ConfigError
from .identity_input import (IDENTITY_NOTICE, IDENTITY_CONSENT, identity_kind,
                             private_value)

PHONE_CONSENT = '允许将此号码填写到当前游戏输入框，并用于后续已配置视觉模型的界面截图'
SMS_CODE_NOTICE = '提交后将自动填写到当前游戏的短信验证码输入框。'
SMS_CODE_MAX_AGE = 600


def phone_field(field):
    if not isinstance(field, dict) or field.get('type') != 'text':
        return False
    key = str(field.get('id', '')).lower()
    label = str(field.get('label', '')).lower()
    return (key in {'phone', 'phone_number', 'phonenumber', 'mobile', 'mobile_number', 'telephone'}
            or any(word in label for word in ('手机号', '手机号码', '电话号码', 'phone number', 'mobile number')))


def normalize_phone(value):
    if not isinstance(value, str) or not re.fullmatch(r'[+0-9() -]{5,64}', value):
        raise ConfigError('手机号格式无效')
    value = re.sub(r'[() -]', '', value)
    if not re.fullmatch(r'\+?[0-9]{5,15}', value):
        raise ConfigError('手机号必须包含 5 到 15 位数字，可带国际区号')
    return value


def sms_code_field(field):
    if not isinstance(field, dict) or field.get('type') != 'text':
        return False
    key = str(field.get('id', '')).lower()
    label = str(field.get('label', '')).lower()
    return (key in {'sms_code', 'verification_code', 'sms_otp', 'otp'}
            or any(word in label for word in ('短信验证码', '短信校验码', '手机验证码', 'sms code', 'sms verification code'))
            or label in {'验证码', 'verification code', 'otp'})


def device_input_field(field):
    return phone_field(field) or sms_code_field(field) or bool(identity_kind(field))


def normalize_sms_code(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9]{4,8}', value.strip()):
        raise ConfigError('短信验证码必须为 4 到 8 位数字')
    return value.strip()


def sms_code_question():
    return dict(skill='ask_user', prompt='请输入当前游戏收到的短信验证码。'+SMS_CODE_NOTICE,
                fields=[dict(id='sms_code', type='text', label='短信验证码', required=True, max_length=8)])


def _input_source(memory, run, action):
    if not isinstance(action, dict):
        raise ConfigError('文本输入引用格式无效')
    step, field_id = action.get('source_step'), action.get('field_id')
    if type(step) is not int or step <= 0 or not isinstance(field_id, str):
        raise ConfigError('文本输入必须引用用户回答的步骤和字段')
    source = memory.question(step)
    if not source or source['outcome'] != 'answered' or memory.root_run(source['run_id']) != memory.root_run(run):
        raise ConfigError('只能使用当前目标中用户已回答的输入值')
    question = source['action']
    if question.get('type') != 'question':
        raise ConfigError('文本输入来源必须是用户回答')
    field = next((field for field in question.get('fields', []) if field.get('id') == field_id), None)
    return {'source_step': step, 'field_id': field_id}, question, field


def phone_reference(memory, run, action):
    reference, question, field = _input_source(memory, run, action)
    if not phone_field(field):
        raise ConfigError('当前输入来源不是用户提供的手机号')
    value = normalize_phone((question.get('answer') or {}).get(reference['field_id']))
    consent = any(item.get('id') == 'allow_device_input' and item.get('label') == PHONE_CONSENT
                  for item in question.get('fields', []))
    allowed = consent and (question.get('answer') or {}).get('allow_device_input') is True
    if not allowed:
        for previous in memory.goal_context(run, limit=200, include_subtasks=True):
            candidate = previous['action']
            if (previous['outcome'] == 'answered' and candidate.get('input_authorization') == reference
                    and (candidate.get('answer') or {}).get('allow_device_input') is True):
                allowed = True
                break
    return reference, value, allowed


def input_reference(memory, run, action, allow_used=False):
    reference, question, field = _input_source(memory, run, action)
    if phone_field(field):
        return phone_reference(memory, run, action)
    kind = identity_kind(field)
    if kind:
        consent = any(item.get('id') == 'allow_identity_input' and item.get('label') == IDENTITY_CONSENT
                      for item in question.get('fields', []))
        if (not consent or (question.get('answer') or {}).get('allow_identity_input') is not True
                or IDENTITY_NOTICE not in question.get('prompt', '')):
            raise ConfigError('用户尚未授权当前游戏的实名信息填写与提交')
        if not allow_used and any(previous['outcome'] == 'text_entered'
                and previous['action'].get('source_step') == reference['source_step']
                and previous['action'].get('field_id') == reference['field_id']
                for previous in memory.goal_context(run, 200, include_subtasks=True)):
            raise ConfigError('此实名字段已填写，请观察当前结果')
        return {**reference, 'input_kind': kind}, private_value(memory.directory, reference['source_step'], kind), True
    if not sms_code_field(field) or field.get('input_kind') != 'sms_code' or SMS_CODE_NOTICE not in question.get('prompt', ''):
        raise ConfigError('文本输入仅支持用户提供的手机号或当前游戏短信验证码')
    value = normalize_sms_code((question.get('answer') or {}).get(reference['field_id']))
    answered = question.get('answered')
    if not isinstance(answered, (int, float)) or not 0 <= time.time()-answered <= SMS_CODE_MAX_AGE:
        raise ConfigError('短信验证码回答已过期，请重新获取并提供验证码')
    if not allow_used:
        for previous in memory.goal_context(run, limit=200, include_subtasks=True):
            used = previous['action']
            if (previous['outcome'] == 'text_entered' and used.get('type') == 'input_text'
                    and used.get('source_step') == reference['source_step'] and used.get('field_id') == reference['field_id']):
                raise ConfigError('此短信验证码已填写，请观察登录结果或重新获取验证码')
    return {**reference, 'input_kind': 'sms_code'}, value, True


def phone_consent_question(reference, value):
    return dict(skill='ask_user', _input_authorization=reference,
        prompt=f'允许将之前提供的手机号（尾号 {value[-4:]}）填写到当前游戏已聚焦的输入框吗？',
        fields=[dict(id='allow_device_input', type='checkbox', label=PHONE_CONSENT, required=True)],
        reason='授权用于填写手机号；后续可请求短信验证码，由用户提供后填写到当前游戏')


def redact_question(item, sms_only=False):
    result = copy.deepcopy(item)
    action = result.get('action')
    if not isinstance(action, dict) or action.get('type') != 'question':
        return result
    for field in action.get('fields', []):
        if not device_input_field(field) or sms_only and not (sms_code_field(field) or identity_kind(field)):
            continue
        answer = action.get('answer') or {}
        value = answer.get(field.get('id'))
        if isinstance(value, str) and value:
            answer[field['id']] = '[用户已提供，输入时引用此步骤和字段]'
            for key in ('note', 'observation'):
                if isinstance(result.get(key), str):
                    label = '[实名信息已提供]' if identity_kind(field) else '[短信验证码已提供]' if sms_code_field(field) else '[手机号已提供]'
                    result[key] = result[key].replace(value, label)
    return result

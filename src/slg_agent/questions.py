"""User-input forms the game assistant can place inside its conversation.

The assistant uses this skill instead of stopping whenever a non-sensitive
value or confirmation is required (age gate, server choice, preferences).
Question/answer payloads are validated here so both the waiting agent loop and
the HTTP answer endpoint apply the same rules.
"""
from __future__ import annotations

import re

from .errors import ConfigError
from .text_input import (PHONE_CONSENT, SMS_CODE_NOTICE, phone_field, normalize_phone,
                         sms_code_field, normalize_sms_code)
from .identity_input import (IDENTITY_NOTICE, IDENTITY_CONSENT, identity_kind,
                             identity_question, normalize_identity)

ASK_USER = 'ask_user'
FIELD_TYPES = {'text', 'select', 'checkbox'}
MAX_FIELDS = 4
FORBIDDEN_TERMS = (
    '密码', '支付', '充值', '银行卡', '信用卡', '人脸', '绑卡',
    'password', 'passcode', 'cvv', 'bank card',
)
VERIFICATION_TERMS = ('验证码', 'verification code', 'one-time', 'otp')
IDENTITY_TERMS = ('实名', '身份证', 'real name', 'real-name', 'identity number', 'national id', 'id card')


def _field_key(value):
    return re.sub(r'[^a-z0-9]', '', value.lower()) if isinstance(value, str) else ''


def _identity_field(field, context):
    """Recognize model aliases only while building a canonical consent form."""
    if not isinstance(field, dict):
        return None
    key = _field_key(field.get('id'))
    label = _text(field.get('label'), 120).lower()
    if key == 'allowidentityinput':
        return 'allow_identity_input' if field.get('type') in (None, '', 'checkbox') else None
    if field.get('type') not in (None, '', 'text', 'string', 'input', 'number', 'tel'):
        return None
    if key in {'realname', 'truename', 'legalname'} or any(
            term in label for term in ('真实姓名', '实名姓名', 'real name', 'legal name')):
        return 'real_name'
    if key in {'identitynumber', 'idcard', 'idcardnumber', 'nationalid', 'nationalidnumber'} or any(
            term in label for term in ('身份证', 'identity number', 'national id', 'id card')):
        return 'identity_number'
    if context:
        if key in {'name', 'fullname'} or label in {'姓名', '名字', 'name', 'full name'}:
            return 'real_name'
        if key == 'idnumber' or label in {'证件号码', '证件号', 'id number'}:
            return 'identity_number'
    return None


def _sms_field(field, prompt):
    key = _field_key(field.get('id'))
    label = _text(field.get('label'), 120).lower()
    context = (prompt+' '+label).lower()
    if any(term in context for term in ('图形验证码', '图片验证码', '邮箱验证码', '邮件验证码', 'captcha', 'email code')):
        return False
    return (sms_code_field(dict(field, type='text'))
            or key in {'smscode', 'smsverificationcode', 'verificationcode', 'verifycode', 'smsotp', 'otp'}
            or key in {'code', 'authcode', 'verification'} and any(term in context for term in VERIFICATION_TERMS)
            or any(term in label for term in ('短信动态码', '手机校验码', '收到的验证码')))

ASK_USER_SKILL = {
    'name': ASK_USER,
    'description': '需要用户提供信息、选择或确认时弹出表单并等待回答。短信验证码使用 sms_code；当前游戏实名认证使用 real_name、identity_number，并要求 allow_identity_input 授权。禁止询问密码和支付信息。',
    'argument': 'prompt，fields[] 每项含 id/type(text|select|checkbox)/label/placeholder/options/required',
    'example': {
        'skill': ASK_USER,
        'prompt': '继续之前需要你确认两项信息',
        'fields': [
            {'id': 'age', 'type': 'text', 'label': '你的年龄', 'placeholder': '输入数字'},
            {'id': 'server', 'type': 'select', 'label': '服务器', 'options': [{'value': 'asia', 'label': '亚洲'}]},
            {'id': 'confirm', 'type': 'checkbox', 'label': '我确认以上信息'},
        ],
    },
}


def _text(value, limit):
    return value.strip()[:limit] if isinstance(value, str) else ''


def _options(value):
    if not isinstance(value, list) or not 1 <= len(value) <= 8:
        raise ConfigError('选择项需要 1 到 8 个选项')
    options, seen = [], set()
    for item in value:
        if isinstance(item, str):
            identifier, label = item.strip(), item.strip()
        elif isinstance(item, dict):
            identifier = item.get('value')
            label = item.get('label', identifier)
        else:
            raise ConfigError('选择项格式无效')
        if not isinstance(identifier, str) or not identifier.strip() or len(identifier) > 80:
            raise ConfigError('选择项的值无效')
        if not isinstance(label, str) or not label.strip() or len(label) > 80:
            raise ConfigError('选择项的名称无效')
        identifier, label = identifier.strip(), label.strip()
        if identifier in seen:
            raise ConfigError('选择项的值重复')
        seen.add(identifier)
        options.append({'value': identifier, 'label': label})
    return options


def normalize_question(raw):
    if not isinstance(raw, dict):
        raise ConfigError('提问格式无效')
    # Models occasionally use goal/question/message instead of prompt; accept them.
    prompt = (_text(raw.get('prompt'), 500) or _text(raw.get('goal'), 500)
              or _text(raw.get('question'), 500) or _text(raw.get('message'), 500))
    fields = raw.get('fields')
    if not isinstance(fields, list):
        fields = []
    original_text = ' '.join(str(field.get(key, '')) for field in fields if isinstance(field, dict)
                             for key in ('id', 'type', 'label', 'placeholder')).lower()
    identity_context = any(term in (prompt+' '+original_text).lower() for term in IDENTITY_TERMS)
    identity_fields = [_identity_field(field, identity_context) for field in fields]
    has_identity = any(kind in {'real_name', 'identity_number'} for kind in identity_fields)
    if not fields and any(term in prompt.lower() for term in IDENTITY_TERMS):
        has_identity = True
    if has_identity:
        if any(term in (prompt+' '+original_text).lower() for term in FORBIDDEN_TERMS):
            raise ConfigError('实名表单不能包含密码、支付或人脸验证信息')
        if (any(kind is None for kind in identity_fields)
                or any(_sms_field(field, prompt) for field in fields if isinstance(field, dict))):
            raise ConfigError('实名表单只能包含姓名、身份证号和本次填写授权')
        canonical = identity_question()
        return dict(prompt=canonical['prompt'], fields=[
            dict(field, input_kind=field['id'], placeholder='') if field['type'] == 'text' else
            dict(field, options=[]) for field in canonical['fields']])
    # Classify before truncation so an omitted field cannot bypass validation.
    if any(term in (prompt+' '+original_text).lower() for term in FORBIDDEN_TERMS):
        raise ConfigError('提问不能包含密码、支付或人脸验证信息')
    fields = fields[:MAX_FIELDS]
    if not fields:
        fields = [{'type': 'text', 'label': '你的回答'}]
    normalized, seen = [], set()
    for index, field in enumerate(fields):
        if not isinstance(field, dict):
            continue
        kind = field.get('type') or 'text'
        if not isinstance(kind, str) or kind not in FIELD_TYPES:
            kind = 'text'
        identifier = field.get('id') or f'field_{index + 1}'
        if not isinstance(identifier, str) or not re.fullmatch(r'[a-zA-Z][a-zA-Z0-9_]{0,31}', identifier):
            identifier = f'field_{index + 1}'
        base, suffix = identifier, 2
        while identifier in seen:
            identifier = f'{base}_{suffix}'
            suffix += 1
        seen.add(identifier)
        label = _text(field.get('label'), 120) or (f'第 {index + 1} 项' if len(fields) > 1 else '你的回答')
        item = {'id': identifier, 'type': kind, 'label': label}
        if kind == 'text' and _sms_field(field, prompt):
            item['input_kind'] = 'sms_code'
        if kind == 'select':
            try:
                item['options'] = _options(field.get('options'))
            except ConfigError:
                # A malformed select degrades to text instead of stopping the run.
                item['type'] = 'text'
                item['placeholder'] = ''
                item['max_length'] = 120
                item['required'] = field.get('required', True) is not False
            else:
                item['required'] = field.get('required', True) is not False
        elif kind == 'text':
            item['placeholder'] = _text(field.get('placeholder'), 100)
            limit = field.get('max_length', 120)
            item['max_length'] = limit if type(limit) is int and 1 <= limit <= 200 else 120
            item['required'] = field.get('required', True) is not False
        else:
            options = field.get('options')
            if options:
                try:
                    item['options'] = _options(options)
                except ConfigError:
                    item['type'] = 'checkbox'
                    item['options'] = []
                item['required'] = field.get('required', True) is not False if item['options'] else field.get('required', False) is True
            else:
                item['options'] = []
                item['required'] = field.get('required', False) is True
        normalized.append(item)
    if not normalized:
        normalized = [{'id': 'answer', 'type': 'text', 'label': '你的回答', 'placeholder': '',
                       'max_length': 120, 'required': True}]
    if any(phone_field(field) for field in normalized):
        normalized = [field for field in normalized if field['id'] != 'allow_device_input'][:MAX_FIELDS-1]
        for field in normalized:
            if phone_field(field):
                field['input_kind'] = 'phone'
                field['label'] = '手机号'
                field['max_length'] = min(field.get('max_length',64),64)
        normalized.append(dict(id='allow_device_input', type='checkbox', label=PHONE_CONSENT,
                               options=[], required=True))
    has_sms_code = any(field.get('input_kind') == 'sms_code' or sms_code_field(field) for field in normalized)
    for field in normalized:
        if field.get('input_kind') == 'sms_code' or sms_code_field(field):
            field.update(input_kind='sms_code', label='短信验证码', max_length=8, required=True)
    if not prompt:
        prompt = '需要你确认：' + '、'.join(item['label'] for item in normalized)
    prompt = prompt[:500]
    if has_sms_code and SMS_CODE_NOTICE not in prompt:
        prompt = prompt[:500-len(SMS_CODE_NOTICE)-1]+' '+SMS_CODE_NOTICE
    haystack = ' '.join([prompt] + [field['label'] for field in normalized] +
                        [field.get('placeholder', '') for field in normalized]).lower()
    if (any(term in haystack+' '+original_text for term in FORBIDDEN_TERMS)
            or any(term in haystack+' '+original_text for term in IDENTITY_TERMS)
            or not has_sms_code and any(term in haystack for term in VERIFICATION_TERMS)):
        raise ConfigError('提问字段无法识别，请使用实名专用表单或 sms_code 短信验证码字段')
    return {'prompt': prompt, 'fields': normalized}


def validate_answers(question, answers):
    if not isinstance(answers, dict):
        raise ConfigError('回答格式无效')
    clean = {}
    for field in question['fields']:
        raw = answers.get(field['id'])
        if field['type'] == 'text':
            value = str(raw).strip() if raw is not None else ''
            if len(value) > field.get('max_length', 120):
                raise ConfigError(f'“{field["label"]}”超过长度限制')
            if value and phone_field(field):
                value = normalize_phone(value)
            elif value and identity_kind(field):
                value = normalize_identity(identity_kind(field), raw)
            elif value and sms_code_field(field):
                value = normalize_sms_code(raw)
        elif field['type'] == 'select':
            value = str(raw) if raw is not None else ''
            if value and value not in {option['value'] for option in field['options']}:
                raise ConfigError(f'“{field["label"]}”的选项无效')
        elif field['options']:
            values = raw if isinstance(raw, list) else ([] if raw in (None, '') else [raw])
            allowed = {option['value'] for option in field['options']}
            if any(str(item) not in allowed for item in values):
                raise ConfigError(f'“{field["label"]}”的选项无效')
            value = list(dict.fromkeys(str(item) for item in values))
        else:
            strict = ((field['id'] == 'allow_device_input' and field['label'] == PHONE_CONSENT)
                      or (field['id'] == 'allow_identity_input' and field['label'] == IDENTITY_CONSENT))
            value = raw is True if strict else bool(raw)
        if field['required']:
            if field['type'] == 'checkbox':
                filled = bool(value) if not field['options'] else bool(value)
            else:
                filled = value != ''
            if not filled:
                raise ConfigError(f'请填写“{field["label"]}”')
        if value not in ('', [], False):
            clean[field['id']] = value
    if not clean:
        raise ConfigError('请至少填写一项')
    return clean


def answer_summary(question, answers):
    fields = {field['id']: field for field in question['fields']}
    parts = []
    for identifier, value in answers.items():
        field = fields.get(identifier)
        if not field:
            continue
        if field['type'] == 'checkbox' and field['options']:
            labels = {option['value']: option['label'] for option in field['options']}
            shown = '、'.join(labels.get(item, item) for item in value)
        elif field['type'] == 'checkbox':
            shown = '是' if value else '否'
        elif field['type'] == 'select':
            labels = {option['value']: option['label'] for option in field['options']}
            shown = labels.get(value, value)
        elif sms_code_field(field) or identity_kind(field):
            shown = '已提供'
        else:
            shown = str(value)
        parts.append(f'{field["label"]}：{shown}')
    return '用户回答 · ' + '；'.join(parts)

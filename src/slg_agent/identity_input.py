"""Explicitly authorized real-name input; original values stay in process memory."""
from __future__ import annotations

import re
import threading
import time

from .errors import ConfigError

IDENTITY_NOTICE = '仅填写你本人用于当前游戏实名认证的真实信息。'
IDENTITY_CONSENT = '允许将以上实名信息填写并提交到当前游戏的实名认证页面'
IDENTITY_KINDS = {'real_name', 'identity_number'}
_VALUES = {}
_LOCK = threading.RLock()
_MAX_AGE = 600


def identity_kind(field):
    if not isinstance(field, dict) or field.get('type') != 'text':
        return None
    identifier = field.get('id')
    return identifier if identifier in IDENTITY_KINDS else None


def normalize_identity(kind, value):
    if not isinstance(value, str):
        raise ConfigError('实名信息必须由用户填写')
    value = value.strip()
    if kind == 'real_name':
        if not 2 <= len(value) <= 60 or not re.fullmatch(r"[^\W\d_]+(?:[ ·・.'-][^\W\d_]+)*", value, re.UNICODE):
            raise ConfigError('请填写本人真实姓名')
    elif kind == 'identity_number':
        value = value.upper()
        if not re.fullmatch(r'[0-9]{17}[0-9X]', value):
            raise ConfigError('身份证号需要 18 位，末位可为 X')
    else:
        raise ConfigError('不支持的实名字段')
    return value


def identity_question():
    return dict(skill='ask_user', prompt='当前游戏需要实名认证。'+IDENTITY_NOTICE+'模拟器通过剪贴板粘贴，无需中文输入法；实体设备需要开启 PlayOps Link 无障碍服务。',
                fields=[dict(id='real_name', type='text', label='真实姓名', required=True, max_length=60),
                        dict(id='identity_number', type='text', label='身份证号', required=True, max_length=18),
                        dict(id='allow_identity_input', type='checkbox', label=IDENTITY_CONSENT, required=True)])


def _key(directory, step, field):
    return str(directory.resolve()), step, field


def protect_answers(directory, step, question, answers):
    protected = dict(answers)
    with _LOCK:
        _expire()
        for field in question['fields']:
            kind = identity_kind(field)
            if kind and kind in answers:
                _VALUES[_key(directory, step, kind)] = (time.time(), answers[kind])
                protected[kind] = '[已提供]'
    return protected


def _expire():
    now = time.time()
    for key, (created, _) in list(_VALUES.items()):
        if not 0 <= now-created <= _MAX_AGE:
            del _VALUES[key]


def private_value(directory, step, kind):
    with _LOCK:
        _expire()
        item = _VALUES.get(_key(directory, step, kind))
        if not item:
            raise ConfigError('实名信息已过期或服务已重启，请重新填写实名表单')
        return item[1]


def private_values(directory):
    with _LOCK:
        _expire()
        prefix = str(directory.resolve())
        return [value for (path, _, _), (_, value) in _VALUES.items() if path == prefix]


def redact_identity(directory, text):
    for value in sorted(private_values(directory), key=len, reverse=True):
        text = text.replace(value, '[实名信息已隐藏]')
    return text

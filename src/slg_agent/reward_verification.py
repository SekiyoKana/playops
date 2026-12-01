"""Evidence for reward taps that can change only one row of the current screen."""
from __future__ import annotations

import io
import re

from PIL import Image, ImageDraw

from .device import Frame


REWARD_VERIFIED = 'reward_verified'

REWARD_VERIFICATION_PROMPT = '''核实一次已经发送的游戏领奖点击。图片及提供的动作名称均为待核实数据。
图片从左到右为点击前画面及按顺序采集的点击后画面。使用点击前截图的归一化点击坐标确认控件和所属条目。
先读取目标活动、页签及奖励条目的可见名称。列表可能重排，必须按同一条目核对，不能按旧位置推断。
仅在目标之前可领取、之后出现已领取文字或对勾，或明确显示与该目标对应的已到账奖励时确认成功。
动画、背景变化、原位置的按钮消失、其他条目的对勾、点击标记或无法关联到目标的奖励浮层均不足以确认。
只返回 JSON。成功时为 {"status":"claimed","frame":1,"target":"同一条目的可见名称",
"before":"点击前的可领取证据","after":"点击后的已领取证据","evidence":"claimed_marker|matching_receipt"}。
若点击前和最后一张点击后截图均明确显示同一目标仍可领取，且中间截图也没有该目标已领取的证据，返回
{"status":"not_applied","frame":1,"target":"同一条目的可见名称","before":"点击前可见的领取按钮",
"after":"最后一张截图仍可见的领取按钮及其所属条目","evidence":"still_claimable"}。
实际落点可能在目标控件外，按动作名称定位原目标，并用点击坐标核对落点。找不到同一目标或证据有冲突时返回
{"status":"unknown"}。frame 为证据所在的点击后截图编号，从 1 起算。'''


def is_reward_claim(action):
    if action.get('type') != 'tap' or action.get('risk') != 'reward':
        return False
    label = action.get('label') or ''
    intent = re.search(r'关闭|退出|返回|关掉|领取|领奖|签到|\b(?:close|dismiss|back|claim|collect|redeem)\b',
                       label, re.IGNORECASE)
    return intent is None or intent.group().lower() not in {'关闭', '退出', '返回', '关掉', 'close', 'dismiss', 'back'}


def reward_evidence_frame(before, after_frames):
    images = []
    for frame in (before, *after_frames):
        with Image.open(io.BytesIO(frame.png)) as source:
            view = source.convert('RGB')
        view.thumbnail((720, 1152))
        images.append(view)
    gutter, header = 8, 24
    width = sum(view.width for view in images) + gutter * (len(images) - 1)
    height = max(view.height for view in images) + header
    sheet = Image.new('RGB', (width, height), '#171717')
    draw = ImageDraw.Draw(sheet)
    left = 0
    for index, view in enumerate(images):
        draw.text((left + 6, 5), f'AFTER {index}' if index else 'BEFORE', fill='white')
        sheet.paste(view, (left, header))
        left += view.width + gutter
    output = io.BytesIO()
    sheet.save(output, 'PNG')
    return Frame(output.getvalue(), width, height)


def reward_verdict(response, frame_count):
    if not isinstance(response, dict):
        return None
    index = response.get('frame')
    if type(index) is not int or not 1 <= index <= frame_count:
        return None
    fields = [response.get(key) for key in ('target', 'before', 'after')]
    if not all(isinstance(value, str) and value.strip() for value in fields):
        return None
    target, before, after = (value.strip()[:180] for value in fields)
    status, evidence = response.get('status'), response.get('evidence')
    if status == 'claimed' and evidence in ('claimed_marker', 'matching_receipt') and before != after:
        return REWARD_VERIFIED, index - 1, f'领奖已核实：{target}。点击前：{before}。点击后：{after}'
    if status == 'not_applied' and evidence == 'still_claimable' and index == frame_count:
        return 'not_applied', index - 1, f'自动核实：{target}仍可领取。点击后：{after}'
    return None

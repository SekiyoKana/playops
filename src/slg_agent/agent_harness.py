"""State outside the decision model for detecting unproductive waiting."""
from __future__ import annotations

import math


INSPECTION_PROMPT = '''你只检查当前截图，不执行操作，不沿用历史动作。
区分交互弹窗、真正的加载过程、需要用户处理的前置条件。弹窗存在按钮时，不能因背景动画或加载条变化就认定应继续等待。
逐字读取阻塞提示及可见按钮，不推测隐藏控件。明确要求先在其他设备创建角色、登录或处理授权时，kind=blocked。
TAP、START、END、红色十字、R1 等为调试标记，不属于游戏控件。
只输出一个 JSON：{"kind":"interactive_dialog|loading|blocked|unknown","message":"可见提示原文","buttons":[{"label":"按钮原文","box":[0.1,0.2,0.3,0.4]}],"progress":null}。
box 使用当前完整截图的 0 到 1 归一化坐标。仅在没有交互弹窗且可读到明确下载百分比时，progress 可为 0 到 100 的数字；旋转动画、画面变化不能作为进度数字。'''


class WaitingGuard:
    def __init__(self):
        self.wait_rounds = 0
        self.inspected_at = 0
        self.inspection = None
        self.made_progress = False

    @staticmethod
    def waiting(raw):
        if raw.get('done') or raw.get('stop'):
            return False
        action = raw.get('action')
        return raw.get('skill') == 'timer' or (isinstance(action, dict) and action.get('type') == 'wait')

    @property
    def inspect_due(self):
        return self.wait_rounds >= 2 and self.wait_rounds-self.inspected_at >= 2

    def inspect(self, raw):
        raw = raw if isinstance(raw, dict) else {}
        kind = raw.get('kind')
        if not isinstance(kind, str) or kind not in {'interactive_dialog', 'loading', 'blocked', 'unknown'}:
            kind = 'unknown'
        message = raw.get('message') if isinstance(raw.get('message'), str) else ''
        buttons = []
        for item in (raw.get('buttons') if isinstance(raw.get('buttons'), list) else [])[:8]:
            if not isinstance(item, dict) or not isinstance(item.get('label'), str):
                continue
            box = item.get('box')
            if (not isinstance(box, list) or len(box) != 4 or any(type(n) not in (int, float)
                    or not math.isfinite(n) or not 0 <= n <= 1 for n in box)
                    or box[0] >= box[2] or box[1] >= box[3]):
                continue
            buttons.append({'label': item['label'].strip()[:120], 'box': list(box)})
        progress = raw.get('progress')
        if type(progress) not in (int, float) or not math.isfinite(progress) or not 0 <= progress <= 100:
            progress = None
        previous = self.inspection or {}
        self.made_progress = False
        if (kind == 'loading' and not buttons and progress is not None and previous.get('kind') == 'loading'
                and type(previous.get('progress')) in (int, float) and progress > previous['progress']):
            self.wait_rounds = 0
            self.made_progress = True
        self.inspected_at = self.wait_rounds
        self.inspection = dict(kind=kind, message=message[:1200], buttons=buttons, progress=progress)
        return self.inspection

    def reject_wait(self, raw):
        if not self.waiting(raw):
            return None
        self.wait_rounds += 1
        inspection = self.inspection or {}
        if inspection.get('kind') in {'interactive_dialog', 'blocked'}:
            return '当前有交互提示或前置条件，不能通过重复等待确认完成；请检查可见控件或请求用户处理'
        if self.wait_rounds >= 4:
            return '连续等待未提供可验证的进度，已阻止继续 wait/timer；需重新检查弹窗、按钮及前置条件'
        return None

    def observe_action(self, action, outcome):
        if action and action.get('type') != 'wait' and outcome == 'screen_changed':
            self.wait_rounds = self.inspected_at = 0
            self.inspection = None

    def context(self):
        if not self.wait_rounds:
            return None
        return dict(wait_rounds=self.wait_rounds, inspection=self.inspection,
                    instruction='不要将背景动画视为目标推进。先检查提示框原文和按钮；存在前置条件时请求用户处理。')

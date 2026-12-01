"""Device-free skills exposed to the game assistant.

Skills are selected by the assistant itself (or invoked from its composer).
They never send device input: their only side effect is the conversation
record the assistant keeps for the current game and account.
"""
from __future__ import annotations

from .errors import ConfigError
from .runner import select_tasks

PLAN_TASKS = 'plan_tasks'


class GameAssistantSkills:
    def __init__(self, adapter, model_factory):
        self.adapter = adapter
        self.model_factory = model_factory

    def describe(self):
        if not self.adapter or not getattr(self.adapter, 'tasks', None):
            return []
        return [{
            'name': PLAN_TASKS,
            'description': '从当前设备已配置的任务目录中挑选匹配目标的任务。只做选择，不执行设备操作。',
            'argument': 'goal: 规划目标',
        }]

    def call(self, name, goal):
        if name != PLAN_TASKS:
            raise ConfigError('未知的游戏助手技能')
        goal = str(goal or '').strip()
        if not goal:
            raise ConfigError('请提供任务规划目标')
        goal = goal[:2000]
        adapter = self.adapter
        if not adapter or not adapter.tasks:
            raise ConfigError('当前设备没有可规划的任务目录，请先生成并启用游戏适配器')
        model = self._model()
        chosen = model.plan(adapter, goal)
        ordered = select_tasks(adapter, chosen) if chosen else []
        tasks = [dict(id=task.id, description=task.description, schedule=task.schedule,
                      interval_seconds=task.interval_seconds, steps=len(task.steps))
                 for task in ordered]
        if tasks:
            summary = '建议执行 %d 项任务：%s' % (len(tasks), '、'.join(task['id'] for task in tasks))
        else:
            summary = '当前任务目录没有匹配此目标的任务'
        return {'skill': PLAN_TASKS, 'goal': goal, 'tasks': tasks, 'summary': summary}

    def _model(self):
        if self.model_factory is None:
            raise ConfigError('配置模型后可以让游戏助手规划任务')
        try:
            return self.model_factory()
        except ConfigError as exc:
            raise ConfigError('配置模型后可以让游戏助手规划任务') from exc

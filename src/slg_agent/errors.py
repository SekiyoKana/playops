import re


def is_unknown_command(message, action):
    """Match an explicit command rejection, excluding timeout/disconnection reports."""
    if not isinstance(message, str) or not isinstance(action, str):
        return False
    return re.fullmatch(r'(?:未知命令|unknown command)\s*[:：]\s*[\"\']?'
                        + re.escape(action) + r'[\"\']?\s*[。.]?', message.strip(), re.IGNORECASE) is not None


class AgentError(Exception):
    """A failure that can be reported without a Python traceback."""


class ConfigError(AgentError):
    pass


class DeviceError(AgentError):
    pass


class UnsupportedAction(DeviceError):
    """The device definitely did not run this action (no uncertain side effect)."""


class VisionError(AgentError):
    pass


class TaskError(AgentError):
    pass


class AttentionRequired(TaskError):
    """An action may already have happened; automatic replay is inappropriate."""


class TaskCancelled(TaskError):
    """Cooperative user stop before further input."""


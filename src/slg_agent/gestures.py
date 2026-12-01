"""Validated swipe kinematics shared by the model and device transports."""
import math

from .errors import ConfigError


def swipe_acceleration(value=0):
    if type(value) not in (int, float) or not math.isfinite(value) or not -1 <= value <= 1:
        raise ConfigError('swipe acceleration 必须为 -1 到 1 的有限数值')
    return float(value)


def swipe_progress(t, acceleration=0):
    """Normalized constant acceleration: velocity=(1-a)+2*a*t."""
    return t + acceleration*t*(t-1)

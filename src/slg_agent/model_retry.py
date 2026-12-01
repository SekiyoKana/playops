"""Bounded, cancellable retries for model requests; never replays device input."""
from .errors import TaskCancelled, VisionError

MAX_MODEL_RETRIES = 5
# Exploration is allowed to spend more time recovering from transient API
# failures; task mode still fails fast and stays at the default above.
EXPLORE_MODEL_RETRIES = 10


def retry_model_request(call, stop, emit, *args, max_retries=MAX_MODEL_RETRIES, **kwargs):
    limit = max_retries if type(max_retries) is int and max_retries >= 0 else MAX_MODEL_RETRIES
    for attempt in range(limit + 1):
        if stop.is_set():
            raise TaskCancelled('已暂停模型请求')
        try:
            result = call(*args, **kwargs)
        except (VisionError, TimeoutError, ConnectionError) as exc:
            if stop.is_set():
                raise TaskCancelled('已暂停模型请求') from exc
            detail = (str(exc)[:300] if isinstance(exc, VisionError) else
                      '模型 API 请求超时' if isinstance(exc, TimeoutError) else '模型 API 连接失败')
            if attempt == limit:
                if not limit:
                    raise VisionError(detail) from exc
                raise VisionError(f'模型 API 请求失败，重试 {limit} 次后仍未成功：{detail}') from exc
            delay = min(2 ** attempt, 16)
            emit(dict(phase=f'保持托管，模型 API 正在重试 {attempt+1}/{limit}',
                      api_retry=attempt+1, api_retry_max=limit, api_retry_delay=delay,
                      api_retry_error=detail))
            if stop.wait(delay):
                raise TaskCancelled('已暂停模型请求重试') from exc
        else:
            if attempt:
                emit(dict(phase='模型 API 请求已恢复，继续目标', api_retry=0, api_retry_delay=0,
                          api_retry_error=''))
            return result


class RetryingModelClient:
    retry_managed = True

    def __init__(self, model, stop, emit, max_retries=MAX_MODEL_RETRIES, *, stream_role='main'):
        self.model, self.stop, self.emit = model, stop, emit
        self.max_retries = max_retries
        self.stream_role = stream_role

    def complete(self, *args, **kwargs):
        if getattr(self.model, 'supports_stream', False) is True:
            kwargs.setdefault('on_stream', lambda event: self.emit(dict(model_stream=dict(event, role=self.stream_role))))
            kwargs.setdefault('stop', self.stop)
        return retry_model_request(lambda: self.model.complete(*args, **kwargs),
                                   self.stop, self.emit, max_retries=self.max_retries)

    def __getattr__(self, name):
        return getattr(self.model, name)

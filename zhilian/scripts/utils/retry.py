"""有限次数重试与随机等待。"""
from functools import wraps
import random
import time


def with_retry(fn=None, *, retries=1, base_delay=1.0, jitter=0.3):
    if retries < 0 or base_delay < 0 or jitter < 0:
        raise ValueError('重试参数不得为负数')
    def decorate(func):
        @wraps(func)
        def wrapped(*args, **kwargs):
            for attempt in range(retries + 1):
                try:
                    return func(*args, **kwargs)
                except Exception:
                    if attempt == retries:
                        raise
                    time.sleep(base_delay * 2 ** attempt + random.uniform(0, jitter))
        return wrapped
    return decorate(fn) if fn is not None else decorate


def jitter_sleep(lo, hi):
    if lo < 0 or hi < lo:
        raise ValueError('等待范围无效')
    time.sleep(random.uniform(lo, hi))

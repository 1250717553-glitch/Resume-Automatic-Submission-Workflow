"""爬虫通用工具，仅依赖标准库。"""
from datetime import datetime
from functools import wraps
import logging
import random
import re
import time


def now_ts():
    return datetime.now().astimezone().isoformat(timespec='seconds')


def jitter_sleep(lo=3, hi=5):
    time.sleep(random.uniform(lo, hi))


def sanitize_filename(value, max_length=80):
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', '_', str(value or '')).strip(' .')
    name = name[:max_length].rstrip(' .') or 'unnamed'
    if re.fullmatch(r'(?i:CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\..*)?', name):
        name = '_' + name
    return name


def get_logger(name='zhilian'):
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter('%(levelname)s %(message)s'))
        logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    return logger


def retry(times, delay):
    """失败后最多重试 times 次；调用方只用于可重试的操作。"""
    def decorate(fn):
        @wraps(fn)
        def wrapped(*args, **kwargs):
            for attempt in range(times + 1):
                try:
                    return fn(*args, **kwargs)
                except Exception:
                    if attempt == times:
                        raise
                    time.sleep(delay)
        return wrapped
    return decorate


def cookie_names(cookies):
    if isinstance(cookies, dict):
        return set(cookies)
    if isinstance(cookies, str):
        return {part.split('=', 1)[0].strip() for part in cookies.split(';')}
    return {item.get('name', '') if isinstance(item, dict) else getattr(item, 'name', str(item))
            for item in (cookies or [])}


def looks_like_captcha(status_code, body_text, cookies):
    """EdgeOne 小响应挑战页硬停；普通 403 或正文提及验证码不误报。"""
    text = str(body_text or '')
    from zhilian.selectors import LOGIN
    names = cookie_names(cookies)
    marker = any(word.lower() in text.lower() for word in (
        'Security Verification', 'TEOCaptchaWidget', '正在验证连接安全性'))
    return len(text.encode('utf-8')) < 5 * 1024 and (
        marker or bool(names.intersection(LOGIN['cookie_captcha'])))

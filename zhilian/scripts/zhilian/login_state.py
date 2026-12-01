"""统一的登录/安全验证判定：验证码优先，其次登录标记，最后返回 unknown。

`unknown` 不得被当作已登录：真实投递入口遇到 unknown 时只允许进入计划态。
"""
from __future__ import annotations

from zhilian import selectors
from zhilian.utils import cookie_names, looks_like_captcha


def _locator(candidate: str) -> str:
    """把 selectors 里的 `css:`/`xpath:` 前缀转成 DrissionPage 认得的定位符。"""
    kind, expr = selectors.split_selector(candidate)
    if kind == 'text':
        return f'text={expr}'
    return f'{kind}:{expr}'


def _has(page, group) -> bool:
    for candidate in group:
        try:
            element = page.ele(_locator(candidate), timeout=0.2)
            states = getattr(element, 'states', None)
            if element and (states is None or states.is_displayed):
                return True
        except Exception:
            continue
    return False


def detect_login_state(page, cookies=None) -> str:
    """返回 captcha / need_login / logged_in / unknown。"""
    url = str(getattr(page, 'url', '') or '').lower()
    jar = cookies if cookies is not None else getattr(page, 'cookies', None)
    try:
        names = cookie_names(jar(all_domains=False) if callable(jar) else jar)
    except (AttributeError, TypeError, OSError):
        names = set()
    if (any(part in url for part in selectors.LOGIN['url_captcha'])
            or looks_like_captcha(200, getattr(page, 'html', ''), names)
            or _has(page, selectors.DELIVERY.get('captcha_flag', ()))
            or _has(page, selectors.LOGIN['el_captcha'])):
        return 'captcha'
    if _has(page, selectors.LOGIN['el_logged_in']):
        return 'logged_in'
    if any(part in url for part in selectors.LOGIN['url_login']) or _has(page, selectors.LOGIN['el_login_button']):
        return 'need_login'
    auth_names = (set(selectors.LOGIN['cookie_logged_in']) | {'ATK', 'zp_at'}) - {'x-zp-client-id', 'login'}
    if names.intersection(auth_names):
        return 'logged_in'
    return 'unknown'

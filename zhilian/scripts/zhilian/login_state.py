"""统一的登录/安全验证判定：验证码优先，其次登录标记，最后返回 unknown。

`unknown` 不得被当作已登录：真实投递入口遇到 unknown 时只允许进入计划态。
"""
from __future__ import annotations

from zhilian import selectors


def _locator(candidate: str) -> str:
    """把 selectors 里的 `css:`/`xpath:` 前缀转成 DrissionPage 认得的定位符。"""
    kind, expr = selectors.split_selector(candidate)
    if kind == 'text':
        return f'text={expr}'
    return f'{kind}:{expr}'


def _has(page, group) -> bool:
    for candidate in group:
        try:
            if page.ele(_locator(candidate), timeout=0.2):
                return True
        except Exception:
            continue
    return False


def detect_login_state(page, cookies=None) -> str:
    """返回 captcha / need_login / logged_in / unknown。"""
    if _has(page, selectors.DELIVERY.get('captcha_flag', ())) or _has(page, selectors.LOGIN.get('el_captcha', ())):
        return 'captcha'
    url = str(getattr(page, 'url', '') or '')
    if _has(page, selectors.LOGIN.get('el_logged_in', ())):
        return 'logged_in'
    if _has(page, selectors.LOGIN.get('el_login_button', ())) or '/login' in url:
        return 'need_login'
    jar = cookies if cookies is not None else getattr(page, 'cookies', None)
    try:
        names = {str(c.get('name', '')) for c in (jar(all_domains=False) if callable(jar) else jar) or []}
    except Exception:
        names = set()
    if any('ATK' == name or 'x-zp-client-id' == name or 'zp_at' in name.lower() for name in names):
        return 'logged_in'
    return 'unknown'

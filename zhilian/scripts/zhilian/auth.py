"""扫码登录与共享登录状态检测。cookie / 选择器仍待真实登录态确认。"""
import argparse
from pathlib import Path
import sys
import time

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from paths import RUNS_DIR
from zhilian.selectors import LOGIN, split_selector
from zhilian.utils import cookie_names, looks_like_captcha


def has_element(page, group):
    for selector in group:
        kind, expr = split_selector(selector)
        locator = selector if kind in ('css', 'xpath') else 'text:' + expr
        try:
            if page.ele(locator, timeout=0.1):
                return True
        except Exception:
            continue
    return False


def page_cookies(page):
    try:
        return page.cookies(all_domains=True)
    except TypeError:
        return page.cookies()


def check_login_status(page):
    """返回 captcha / need_login / logged_in / unknown，风控优先。"""
    url = str(page.url or '').lower()
    cookies = page_cookies(page)
    if (looks_like_captcha(200, page.html, cookies)
            or any(part in url for part in LOGIN['url_captcha'])
            or has_element(page, LOGIN['el_captcha'])):
        return 'captcha'
    # 待实测确认：扫码完成后可能仍停在登录域，优先读取正向登录证据。
    if (cookie_names(cookies).intersection(LOGIN['cookie_logged_in'])
            or any(part in url for part in LOGIN['url_logged_in'])
            or has_element(page, LOGIN['el_logged_in'])):
        return 'logged_in'
    if any(part in url for part in LOGIN['url_login']) or has_element(page, LOGIN['el_login_button']):
        return 'need_login'
    return 'unknown'


def open_browser(user_data_dir, *, headless=True):
    try:
        from DrissionPage import ChromiumOptions, ChromiumPage
        options = ChromiumOptions().set_user_data_path(str(Path(user_data_dir).resolve()))
        options.headless(headless)
        return ChromiumPage(options)
    except Exception as exc:
        raise RuntimeError('浏览器启动失败，请确认已安装 Chrome/Edge，且持久化用户目录未被其他浏览器占用。') from exc


def ensure_login(user_data_dir: str, *, headless=False, timeout=300) -> bool:
    page = open_browser(user_data_dir, headless=headless)
    try:
        page.get('https://login.zhaopin.com/')
        print('请扫码登录')
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            status = check_login_status(page)
            if status == 'logged_in':
                print('登录成功，正在保存浏览器登录态。')
                return True
            if status == 'captcha':
                print('检测到安全验证，请在浏览器中人工处理；程序不会自动重试验证。')
                return False
            time.sleep(min(2, max(0, deadline - time.monotonic())))
        print('[LOGIN_NEEDED] 登录等待超时。')
        return False
    finally:
        page.quit()


def main(argv=None):
    parser = argparse.ArgumentParser(description='智联招聘扫码登录，持久化浏览器登录态')
    parser.add_argument('--headless', action='store_true')
    parser.add_argument('--user-data-dir', default=str(Path(RUNS_DIR) / 'chrome_user_data'))
    parser.add_argument('--timeout', type=float, default=300)
    args = parser.parse_args(argv)
    try:
        return 0 if ensure_login(args.user_data_dir, headless=args.headless, timeout=args.timeout) else 1
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())

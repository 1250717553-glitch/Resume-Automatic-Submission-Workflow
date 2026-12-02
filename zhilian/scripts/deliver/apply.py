"""智联投递入口：默认只打印计划，显式 --yes 才加载浏览器。"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import random
import re
import sys
import time
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from paths import (qualified_jobs_path, profile_path, resume_text_path, materials_dir,
                   deliver_dir, apply_log_path, crawl_params_path, RUNS_DIR)
from deliver import apply_guard
from zhilian import selectors
from zhilian.parsers import extract_job_id, safe_job_link
from zhilian.login_state import detect_login_state
from utils.log import write_json
from utils.run_log import RunLog
from deliver.material_index import (file_digest, image_matches, material_digest, marker_digest,
                                    marker_matches, resolve_material)

MAX_APPLICATIONS = 50
INTERVAL_SECONDS = (3, 5)


def _job_folders(run_dir, index, job=None):
    root = Path(deliver_dir(run_dir))
    folders = sorted(p for p in root.iterdir() if p.is_dir() and p.name.startswith(f'#{index}-')) if root.exists() else []
    if job is not None:
        # 有身份标记就只认标记匹配的目录；无标记（旧数据）保留兼容，不静默串到别的岗位。
        marked = [p for p in folders if (p / 'job_id.txt').is_file()]
        if marked:
            folders = [p for p in marked if marker_matches(p, job)]
    return folders


def _greeting(run_dir, index, job=None, *, require_identity=False):
    path = (resolve_material(run_dir, job, 'greeting', index=index, require_identity=require_identity)
            if job is not None else None)
    if require_identity and path is None:
        return ''
    for folder in _job_folders(run_dir, index, job):
        if job is not None and (require_identity or path or (folder / 'job_id.txt').exists()):
            if not marker_matches(folder, job) or marker_digest(folder) != material_digest(run_dir, job, index=index):
                continue
        md = folder / '岗位信息+招呼语.md'
        if md.is_file():
            text = md.read_text(encoding='utf-8')
            match = re.search(r'^##\s*招呼语[^\n]*\n(.*?)(?=^##\s|\Z)', text, re.M | re.S)
            if match and match.group(1).strip() not in ('', '（未生成）'):
                return match.group(1).strip()
    if job is not None:
        return path.read_text(encoding='utf-8').strip() if path else ''
    root = Path(materials_dir(run_dir))
    matches = sorted(p for p in root.iterdir() if p.name.startswith(f'greeting_{index}_') and p.suffix == '.txt') if root.exists() else []
    if len(matches) > 1:
        raise ValueError(f'#{index} 存在重复招呼语材料')
    return matches[0].read_text(encoding='utf-8').strip() if matches else ''


def _job_links(job: dict) -> list[str]:
    """一岗多链接：主 link + links[] 去重保序；批量岗位按每条链接各出一行。"""
    raw = [job.get('link')]
    extra = job.get('links')
    if isinstance(extra, list):
        raw.extend(extra)
    expected_id = extract_job_id(str(job.get('job_id') or ''))
    seen, links = set(), []
    for value in raw:
        link = safe_job_link(str(value or '').strip())
        if expected_id and extract_job_id(link) != expected_id:
            continue
        if link and link not in seen:
            seen.add(link)
            links.append(link)
    return links


def _plan_job(run_dir, job, index, person, want_image, shared_image, shared_greeting, require_identity):
    rows = []
    greeting = (str(shared_greeting).strip() if shared_greeting is not None
                else _greeting(run_dir, index, job, require_identity=require_identity))
    digest = material_digest(run_dir, job, index=index)
    links = _job_links(job)
    skip_base, reasons_base = False, []
    if not links:
        skip_base = True
        reasons_base.append('无 link 或链接不是智联岗位详情页')
    if not greeting:
        skip_base = True
        reasons_base.append('缺招呼语，请生成材料或指定 --greeting')
    image = ''
    if want_image:
        candidates = ([Path(shared_image).expanduser().resolve()] if shared_image
                      else [p for folder in _job_folders(run_dir, index, job) for p in sorted(folder.glob('*.png'))])
        if not shared_image and person:
            candidates.sort(key=lambda p: not p.name.startswith(str(person) + '-'))
        image = next((str(p.resolve()) for p in candidates if p.is_file() and p.stat().st_size), '')
        if require_identity and image:
            from PIL import Image
            if not shared_image:
                source = resolve_material(run_dir, job, 'resume', index=index, require_identity=True)
                if not image_matches(Path(image), job, source):
                    raise ValueError(f'#{index} 图片缺少有效的岗位或简历绑定；请重新渲染或用 --image 指定已核对图片')
            with Image.open(image, formats=['PNG', 'JPEG']) as attachment:
                attachment.verify()
        if not image:
            reasons_base.append('未找到简历图，将不带图片投递（不跳过）')
    for link in links or ['']:
        skip, reasons = skip_base, list(reasons_base)
        duplicate = False
        if link:
            duplicate, reason = apply_guard.should_skip(link, job.get('company') or '', job.get('title') or '')
            if duplicate:
                skip = True
                reasons.append(reason)
        rows.append({'index': index, 'company': str(job.get('company') or ''),
                     'title': str(job.get('title') or ''), 'link': link, 'greeting': greeting,
                     'image': image, 'skip': skip, 'history_only': duplicate and not skip_base, 'skip_reason': '；'.join(reasons),
                     'salary': str(job.get('salary') or ''), 'score': job.get('score'),
                     'digest': digest, 'shared_greeting': shared_greeting is not None,
                     'attachment_status': 'not_sent' if image else 'not_requested',
                     'image_digest': file_digest(Path(image)) if image else ''})
    return rows


def build_plan(run_dir, jobs, indexes, person, want_image, shared_image=None, shared_greeting=None,
               sort_by: str = 'index', *, require_identity=False, material_errors=None) -> list[dict]:
    if sort_by not in ('index', 'score'):
        raise ValueError('sort_by 只能是 index 或 score')
    if any(not 1 <= index <= len(jobs) for index in indexes):
        raise ValueError('岗位序号超出范围')
    plan = []
    ordered = sorted(indexes, key=lambda i: -int(jobs[i - 1].get('score') or 0) if sort_by == 'score' else i)
    for index in ordered:
        job = jobs[index - 1]
        try:
            rows = _plan_job(run_dir, job, index, person, want_image, shared_image, shared_greeting, require_identity)
        except (ValueError, OSError, SyntaxError) as exc:
            if material_errors is None:
                raise
            material_errors[index] = str(exc)
        else:
            plan.extend(rows)
    return plan


def _group(name):
    aliases = {'send_button': 'chat_send', 'captcha_flag': 'el_captcha'}
    delivery = getattr(selectors, 'DELIVERY', {})
    return delivery.get(name) or delivery.get(aliases.get(name, '')) or selectors.DETAIL.get(name) or selectors.LOGIN.get(name) or selectors.LOGIN.get(aliases.get(name, '')) or selectors.DETAIL.get(aliases.get(name, '')) or ()


def print_plan(plan, *, show_selectors=True):
    print('序号 | 公司 | 岗位 | 岗位链接 | 薪资 | 分数 | 招呼语前15字 | 图片 | 状态/跳过原因')
    for item in plan:
        preview = ' '.join(item['greeting'].split())[:15]
        print(f'#{item["index"]} | {item["company"]} | {item["title"]} | {item["link"]} | {item["salary"] or "面议"} | '
              f'{item["score"] if item["score"] is not None else "-"} | {preview} | {item["image"] or "无"} | '
              f'{"跳过" if item["skip"] else "待投"} {item["skip_reason"]}')
    if not show_selectors:
        return
    print('拟执行元素（来自 zhilian.selectors）：')
    for name in ('apply_button', 'online_resume', 'submit_button', 'chat_continue', 'chat_button', 'chat_input', 'send_button', 'applied_flag', 'sent_message', 'captcha_flag'):
        print(f'  {name}: {_group(name) or "未配置，不能执行该步"}')
    print('路径 A：回读投递成功后可继续沟通；A 无入口时才检查路径 B。图片仅供人工核对。')


def _locator(value):
    kind, expression = selectors.split_selector(value)
    return f'{kind}:{expression}' if kind != 'text' else 'text=' + expression


def _find(page, name, timeout=0.3):
    delivery_names = set(getattr(selectors, 'DELIVERY', {}) or {})
    for candidate in _group(name):
        # 作用域只在 login/detail/delivery 三组内；没有弹窗上下文时禁止全页 role 盲选。
        if name in delivery_names and "[role=" in candidate:
            continue
        element = page.ele(_locator(candidate), timeout=timeout)
        if element:
            # 隐藏的模板和残留节点不能用于点击或成功回读。
            states = getattr(element, 'states', None)
            if states is not None and not states.is_displayed:
                continue
            if name == 'apply_button' and not any(label in element.text for label in ('立即申请', '立即投递')):
                continue
            return element, candidate
    return None, ''


def _click(page, name):
    element, candidate = _find(page, name)
    if not element:
        return False
    _captcha(page)
    print(f'将点击 selectors.{name}: {candidate}；文字={getattr(element, "text", "")[:80]}')
    clicked = element.click()
    if name != 'chat_continue':
        _captcha(page)
    return clicked is not False


class CaptchaStop(RuntimeError):
    application_verified = False


class FollowUpBlocked(CaptchaStop):
    application_verified = True


def _captcha(page):
    element, _ = _find(page, 'captcha_flag', timeout=0.1)
    if not element:
        return
    print('请人工处理验证码后回车继续')
    if not sys.stdin.isatty():
        raise CaptchaStop('非交互环境无法等待验证码处理，已停止投递')
    input()
    if _find(page, 'captcha_flag', timeout=0.1)[0]:
        raise CaptchaStop('验证码仍存在，已停止投递')


def _applied(page):
    return bool(_find(page, 'applied_flag', timeout=1)[0])


def _application_confirmed(page):
    return bool(_find(page, 'success_toast', timeout=0.3)[0]) or _applied(page)


def _message_count(page, greeting):
    # 仅检查消息气泡，不在全页 HTML 查输入框的草稿，避免误报发送成功。
    expected = ' '.join(greeting.split())
    found = 0
    for candidate in _group('sent_message'):
        try:
            bubbles = page.eles(_locator(candidate), timeout=0.3)
        except Exception:
            continue
        count = sum(1 for bubble in bubbles if ' '.join(str(bubble.text).split()) == expected)
        found = max(found, count)
    return found


def _open_path(page) -> str:
    """判定本轮唯一入口：A=立即申请，B=聊一聊；都不满足则 planned。"""
    if _find(page, 'apply_button')[0]:
        return 'A'
    if _find(page, 'chat_button')[0] or _find(page, 'chat_input')[0]:
        return 'B'
    return ''


def _wait_applied(page, seconds=6.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        _captcha(page)
        if _application_confirmed(page):
            return True
        time.sleep(0.4)
    return False


def _is_im_page(page):
    url = urlsplit(str(page.url or ''))
    return url.scheme == 'https' and url.netloc.lower() == 'i.zhaopin.com' and url.path.rstrip('/') == '/im'


def _chat_login_state(page):
    state = detect_login_state(page)
    if state == 'captcha':
        _captcha(page)
        state = detect_login_state(page)
    if state in ('captcha', 'need_login'):
        raise CaptchaStop(f'智联沟通遇到安全验证或登录失效：{state}')
    return state


def _wait_for_im(page, prior_tabs):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        candidates = []
        for tab_id in page.browser.tab_ids:
            if tab_id != page.tab_id and tab_id in prior_tabs:
                continue
            target = page if tab_id == page.tab_id else page.get_tab(tab_id)
            url = urlsplit(str(target.url or ''))
            host = url.hostname or ''
            if url.scheme != 'https' or (host != 'zhaopin.com' and not host.endswith('.zhaopin.com')):
                continue
            _chat_login_state(target)
            if _is_im_page(target):
                candidates.append(target)
        if len(candidates) > 1:
            return None, None
        if candidates:
            target = candidates[0]
            editor = target.ele('css:.im-sender__input', timeout=1)
            if editor and editor.states.is_displayed:
                return target, editor
        time.sleep(0.5)
    return None, None


def _send_greeting(page, item):
    """只在本次「继续沟通」打开的智联会话中发送。"""
    greeting = (item.get('greeting') or '').strip()
    if not greeting:
        return False, '无招呼语'
    prior_tabs = set(page.browser.tab_ids)
    if not _click(page, 'chat_continue'):
        _chat_login_state(page)
        return False, '没有「继续沟通」入口'
    target, editor = _wait_for_im(page, prior_tabs)
    if not editor:
        return False, '无法确认本次打开的智联聊天窗口'
    if _chat_login_state(target) != 'logged_in':
        raise CaptchaStop('无法确认聊天窗口的登录状态')
    if _message_count(target, greeting) > 0:
        return True, '已读到相同招呼语，无需重发'
    if not _is_im_page(target):
        return False, '聊天页面已变化'
    editor.input(greeting, clear=True)
    if not _is_im_page(target) or not _click(target, 'send_button'):
        return False, '聊天页面变化或未找到发送按钮'
    for _ in range(8):
        time.sleep(0.6)
        _chat_login_state(target)
        if _is_im_page(target) and _message_count(target, greeting):
            return True, '定制招呼语已发送并回读'
    return False, '已点击发送但未回读到气泡'


def _open_checked_job(page, link):
    if not safe_job_link(link) or page.get(link) is False:
        raise ValueError('无法打开已确认的智联岗位链接')
    state = detect_login_state(page)
    if state != 'logged_in':
        raise CaptchaStop(f'无法确认岗位页的登录状态：{state}')
    actual = safe_job_link(str(page.url or ''))
    if not actual or Path(actual).stem.casefold() != Path(link).stem.casefold():
        raise ValueError('岗位页导航结果与计划中的岗位不一致')


def _deliver_one(page, item, job):
    _open_checked_job(page, item['link'])
    _captcha(page)
    if _applied(page):
        return _follow_up(page, item, '页面原已投递，已核实并补记台账')
    path = _open_path(page)
    if not path:
        return 'planned', 'A/B 均无可见入口，未点击任何按钮'
    if path == 'A':
        try:
            if not _click(page, 'apply_button'):
                return 'unverified', 'A 按钮点击前消失，未执行任何申请'
            time.sleep(1.2)
            _captcha(page)
            if _application_confirmed(page):
                return _follow_up(page, item, 'A 路径投递已由页面确认；无需再次提交')
            online = page.ele('css:.a-attachment-select__item--online', timeout=1.5)
            if not online or not online.states.is_displayed:
                return 'unverified', '未找到在线简历选项，没有点击确认投递'
            if 'is-active' not in (online.attr('class') or '').split():
                online.click()
                time.sleep(0.3)
            _captcha(page)
            selected = page.ele('css:.a-attachment-select__item--online.is-active', timeout=1.5)
            if not selected or not selected.states.is_displayed:
                return 'unverified', '未确认已选中在线简历，没有点击确认投递'
            clicked = _click(page, 'submit_button')
            if not _wait_applied(page, 8 if clicked else 3):
                return 'unverified', '未回读到 A 路径的投递成功提示，需人工核对'
        except CaptchaStop:
            raise
        except Exception as exc:
            return 'unverified', f'A 路径执行异常：{exc}；需核对是否实际送达'
        time.sleep(1.5)  # 等成功弹窗动画结束再点「继续沟通」。
        return _follow_up(page, item, 'A 路径投递成功（在线简历）')
    # B 路径：必须先能定位输入框或聊一聊按钮，否则不点击。
    try:
        acted = False
        editor, _ = _find(page, 'chat_input')
        if not editor:
            acted = _click(page, 'chat_button')
            editor, _ = _find(page, 'chat_input', timeout=1)
        if not editor:
            return ('unverified' if acted else 'planned'), 'B 入口不可用，未找到输入框'
        before = _message_count(page, item['greeting'])
        editor.input(item['greeting'], clear=True)
        acted = True
        sent_clicked = _click(page, 'send_button')
        acted = sent_clicked or acted
        if sent_clicked:
            for _ in range(3):
                _captcha(page)
                if _message_count(page, item['greeting']) > before:
                    return 'sent', 'verified：B 路径新消息气泡回读通过'
                time.sleep(0.5)
        return ('unverified' if acted else 'failed'), ('已点击发送但无气泡回读，需人工核对' if acted else '未找到发送按钮')
    except CaptchaStop:
        raise
    except Exception as exc:
        return 'unverified', f'B 路径执行异常：{exc}；需核对是否实际送达'


def _follow_up(page, item, application_note):
    try:
        sent, note = _send_greeting(page, item)
    except CaptchaStop as exc:
        raise FollowUpBlocked(f'{application_note}；{exc}') from exc
    except Exception as exc:
        sent, note = False, f'沟通过程中断，需核对招呼语是否送达：{exc}'
    return ('sent' if sent else 'applied'), f'{application_note}；{note}'


def _parse_indexes(spec, total):
    if not spec:
        return list(range(1, total + 1))
    result = set()
    for part in spec.split(','):
        if not re.fullmatch(r'\d+(?:-\d+)?', part.strip()):
            raise ValueError('--only 格式应为 1,3-5')
        ends = [int(x) for x in part.strip().split('-')]
        lo, hi = ends[0], ends[-1]
        if lo < 1 or hi > total or hi < lo:
            raise ValueError('--only 序号超出范围或倒序')
        result.update(range(lo, hi + 1))
    return sorted(result)


def _execute(plan, jobs, run_dir, headless, *, candidate_digest):
    # 惰性导入严格放在 --yes 分支；帮助和演练不会加载 DrissionPage。
    from zhilian.auth import open_browser
    # 与抓取阶段复用同一个浏览器用户目录。
    user_data_dir = Path(RUNS_DIR) / 'chrome_user_data'
    params_path = Path(crawl_params_path(run_dir))
    if params_path.exists():
        params = json.loads(params_path.read_text(encoding='utf-8'))
        if not isinstance(params, dict):
            raise ValueError('crawl_params.json 必须是对象')
        if params.get('user_data_dir'):
            if not isinstance(params['user_data_dir'], str):
                raise ValueError('crawl_params.json 的 user_data_dir 必须是路径字符串')
            user_data_dir = Path(params['user_data_dir'])
    page = open_browser(user_data_dir, headless=headless)
    results = []
    halted = False
    try:
        if page.get('https://www.zhaopin.com/') is False:
            state = 'unknown'
        else:
            time.sleep(2)  # 等首页渲染登录标记。
            state = detect_login_state(page)
        if state != 'logged_in':
            reason = f'无法确认智联登录状态：{state}'
            write_json(apply_log_path(run_dir), [{**item, 'status': 'blocked', 'note': reason} for item in plan])
            print(f'汇总：blocked={len(plan)}（{reason}）')
            return 4
        for item in plan:
            if item['skip']:
                results.append({**item, 'status': 'skipped', 'note': item['skip_reason']})
                continue
            if halted:
                results.append({**item, 'status': 'skipped', 'note': '验证码导致整批停止'})
                continue
            job = jobs[item['index'] - 1]
            try:
                changed = (file_digest(Path(qualified_jobs_path(run_dir))) != candidate_digest
                           or (not item['shared_greeting'] and
                               _greeting(run_dir, item['index'], job, require_identity=True) != item['greeting'])
                           or (item['image'] and file_digest(Path(item['image'])) != item['image_digest'])
                           or material_digest(run_dir, job, index=item['index']) != item['digest'])
            except (OSError, ValueError, RuntimeError):
                changed = True
            if changed:
                results.append({**item, 'status': 'blocked', 'note': '本轮岗位或材料发生变化，请重新演练核对'})
                continue
            entry_id = apply_guard.record_pending(item['link'], item['company'], item['title'], item['greeting'])
            if entry_id is None:
                results.append({**item, 'status': 'skipped', 'note': '台账已有同岗位记录或其他进程已登记'})
                continue
            try:
                status, note = _deliver_one(page, item, job)
            except CaptchaStop as exc:
                status, note, halted = ('applied' if exc.application_verified else 'blocked'), str(exc), True
            except Exception as exc:
                status, note = 'failed', f'打开详情失败：{exc}'
            apply_guard.record_result(entry_id, item['link'], item['company'], item['title'],
                                      item['greeting'], status=status, note=note)
            results.append({**item, 'status': status, 'note': note})
            print(f'#{item["index"]} {status}: {note}')
            write_json(apply_log_path(run_dir), results)
            if not halted:
                time.sleep(random.uniform(*INTERVAL_SECONDS))
    finally:
        page.quit()
    write_json(apply_log_path(run_dir), results)
    success = sum(r['status'] in ('applied', 'sent') for r in results)
    skipped = sum(r['status'] == 'skipped' for r in results)
    planned = sum(r['status'] == 'planned' for r in results)
    blocked = sum(r['status'] == 'blocked' for r in results)
    unverified = sum(r['status'] == 'unverified' for r in results)
    failed = sum(r['status'] == 'failed' for r in results)
    print(f'汇总：成功 verified={success} / 跳过={skipped} / 计划未动 planned={planned} / '
          f'受阻 blocked={blocked} / 失败={failed} / 未确认 unverified={unverified}')
    if halted or blocked:
        return 4
    follow_up_required = any(r['status'] == 'applied' or (r['image'] and r['status'] == 'sent') for r in results)
    return 3 if failed or unverified or follow_up_required else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='智联投递：不带 --yes 只打印计划')
    parser.add_argument('run_dir')
    mode = parser.add_mutually_exclusive_group()
    parser.set_defaults(action='preview')
    mode.add_argument('--yes', dest='action', action='store_const', const='delivery', help='显式确认执行真实投递')
    mode.add_argument('--check', dest='action', action='store_const', const='preflight',
                      help='使用实际投递的材料校验逐岗检查，打印结果并退出')
    choose = parser.add_mutually_exclusive_group()
    choose.add_argument('--only', help='序号，如 1,3-5')
    choose.add_argument('--company', help='公司名，支持逗号分隔及子串匹配')
    parser.add_argument('--image', help='所有岗位共享图片')
    parser.add_argument('--greeting', help='所有岗位共享招呼语')
    parser.add_argument('--no-image', action='store_true')
    parser.add_argument('--headless', action='store_true')
    parser.add_argument('--sort', choices=('index', 'score'), default='index',
                        help='计划顺序：默认按序号，score=按匹配分从高到低')
    args = parser.parse_args(argv)
    root = Path(args.run_dir).resolve()
    if not root.is_dir():
        print('投递失败：运行目录不存在', file=sys.stderr)
        return 1
    log = RunLog(root, 'apply')
    return log.run(log.step, args.action, _apply, args, root)


def _apply(args, root) -> int:
    if args.image:
        shared = Path(args.image).expanduser()
        if not shared.is_file() or shared.stat().st_size <= 0:
            print(f'--image 不是可用图片或大小为 0：{shared}', file=sys.stderr)
            return 2
    try:
        candidates = Path(qualified_jobs_path(root)).read_bytes()
        candidate_digest = hashlib.sha256(candidates).hexdigest()
        jobs = json.loads(candidates.decode('utf-8'))
        if not isinstance(jobs, list) or any(not isinstance(job, dict) for job in jobs):
            raise ValueError('qualified_jobs.json 必须是岗位对象列表')
        indexes = _parse_indexes(args.only, len(jobs))
        if args.company:
            selected = set()
            for term in args.company.split(','):
                hits = {i for i in indexes if term.strip() and term.strip().casefold() in str(jobs[i - 1].get('company') or '').casefold()}
                if not hits:
                    raise ValueError(f'公司没有匹配岗位：{term}')
                selected.update(hits)
            indexes = sorted(selected)
        profile_file = Path(profile_path(root))
        profile = json.loads(profile_file.read_text(encoding='utf-8')) if profile_file.exists() else {}
        if not isinstance(profile, dict):
            raise ValueError('profile.json 必须是简历对象')
        checking = args.action == 'preflight'
        material_errors = {} if checking else None
        plan = build_plan(root, jobs, indexes, profile.get('name', ''), not args.no_image, args.image, args.greeting,
                          sort_by=args.sort, require_identity=args.action != 'preview', material_errors=material_errors)
        resume = Path(resume_text_path(root))
        evidence = resume.read_text(encoding='utf-8') if resume.exists() else ''
        facts = json.dumps(profile, ensure_ascii=False)
        for item in plan:
            if item['skip']:
                continue
            job = jobs[item['index'] - 1]
            ok, errors, warnings = apply_guard.validate_greeting(item['greeting'], evidence, facts,
                                                               job.get('detail_jd', ''), job=job)
            if not ok:
                suggestion = apply_guard.fix_greeting(item['greeting'])
                item['skip'] = True
                item['skip_reason'] += ('；' if item['skip_reason'] else '') + '招呼语校验失败：' + '；'.join(errors)
                print(f'#{item["index"]} 清理建议（需人工确认后保存）：{suggestion}')
            for warning in warnings:
                print(f'#{item["index"]} 提醒：{warning}')
        print_plan(plan, show_selectors=not checking)
        if args.action == 'preview':
            print('演练完成：未执行任何投递操作。')
            return 0
        ready = sum(not item['skip'] for item in plan)
        if ready > MAX_APPLICATIONS:
            raise ValueError(f'单次投递上限 {MAX_APPLICATIONS}，请用 --only 或 --company 缩小范围')
        if checking:
            for index, reason in material_errors.items():
                print(f'#{index} {jobs[index - 1].get("title", "")} 材料检查失败：{reason}')
            history = sum(item['history_only'] for item in plan)
            blocked = len(plan) - ready - history
            print(f'本地预检：可执行 {ready} 条，台账跳过 {history} 条，其他阻塞 {blocked} 条，'
                  f'材料错误 {len(material_errors)} 个岗位。')
            return int(not ready or bool(material_errors) or blocked > 0)
        if not ready:
            print(f'汇总：成功 verified=0 / 跳过={len(plan)} / 失败=0 / 未确认 unverified=0')
            return 0
        return _execute(plan, jobs, root, args.headless, candidate_digest=candidate_digest)
    except apply_guard.LedgerCorrupt as exc:
        print(f'台账损坏，已停止且未覆盖原文件：{exc}', file=sys.stderr)
        return 3
    except apply_guard.LedgerLockTimeout as exc:
        print(f'台账被占用，已停止：{exc}', file=sys.stderr)
        return 3
    except (OSError, ValueError, SyntaxError, ImportError, RuntimeError) as exc:
        print(f'投递失败：{exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace')
    raise SystemExit(main())

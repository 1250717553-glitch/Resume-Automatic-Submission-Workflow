"""智联投递入口：默认只打印计划，显式 --yes 才加载浏览器。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import random
import re
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from paths import (qualified_jobs_path, profile_path, resume_text_path, materials_dir,
                   deliver_dir, apply_log_path, RUNS_DIR)
from deliver import apply_guard
from zhilian import selectors
from zhilian.parsers import normalize_link
from deliver.material_index import material_digest, marker_matches, resolve_material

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


def _greeting(run_dir, index, job=None):
    for folder in _job_folders(run_dir, index, job):
        md = folder / '岗位信息+招呼语.md'
        if md.is_file():
            text = md.read_text(encoding='utf-8')
            match = re.search(r'^##\s*招呼语[^\n]*\n(.*?)(?=^##\s|\Z)', text, re.M | re.S)
            if match and match.group(1).strip() not in ('', '（未生成）'):
                return match.group(1).strip()
    if job is not None:
        path = resolve_material(run_dir, job, 'greeting', index=index)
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
    seen, links = set(), []
    for value in raw:
        link = normalize_link(str(value or '').strip())
        if link and link not in seen:
            seen.add(link)
            links.append(link)
    return links


def build_plan(run_dir, jobs, indexes, person, want_image, shared_image=None, shared_greeting=None,
               sort_by: str = 'index') -> list[dict]:
    if sort_by not in ('index', 'score'):
        raise ValueError('sort_by 只能是 index 或 score')
    plan = []
    ordered = sorted(indexes, key=lambda i: -int(jobs[i - 1].get('score') or 0) if sort_by == 'score' else i)
    for index in ordered:
        if not 1 <= index <= len(jobs):
            raise ValueError(f'序号超出范围：{index}')
        job = jobs[index - 1]
        greeting = str(shared_greeting).strip() if shared_greeting is not None else _greeting(run_dir, index, job)
        digest = material_digest(run_dir, job, index=index)
        links = _job_links(job)
        skip_base, reasons_base = False, []
        if not links:
            skip_base = True
            reasons_base.append('无 link，无法打开岗位')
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
            if not image:
                reasons_base.append('未找到简历图，将不带图片投递（不跳过）')
        for link in links or ['']:
            skip, reasons = skip_base, list(reasons_base)
            if link:
                duplicate, reason = apply_guard.should_skip(link, job.get('company') or '')
                if duplicate:
                    skip = True
                    reasons.append(reason)
            plan.append({'index': index, 'company': str(job.get('company') or ''),
                         'title': str(job.get('title') or ''), 'link': link, 'greeting': greeting,
                         'image': image, 'skip': skip, 'skip_reason': '；'.join(reasons),
                         'salary': str(job.get('salary') or ''), 'score': job.get('score'),
                         'digest': digest})
    return plan


def _group(name):
    aliases = {'send_button': 'chat_send', 'captcha_flag': 'el_captcha', 'upload_input': 'file_input'}
    delivery = getattr(selectors, 'DELIVERY', {})
    return delivery.get(name) or delivery.get(aliases.get(name, '')) or selectors.DETAIL.get(name) or selectors.LOGIN.get(name) or selectors.LOGIN.get(aliases.get(name, '')) or selectors.DETAIL.get(aliases.get(name, '')) or ()


def print_plan(plan):
    print('序号 | 公司 | 岗位 | 薪资 | 分数 | 招呼语前15字 | 图片 | 状态/跳过原因')
    for item in plan:
        preview = ' '.join(item['greeting'].split())[:15]
        print(f'#{item["index"]} | {item["company"]} | {item["title"]} | {item["salary"] or "面议"} | '
              f'{item["score"] if item["score"] is not None else "-"} | {preview} | {item["image"] or "无"} | '
              f'{"跳过" if item["skip"] else "待投"} {item["skip_reason"]}')
    print('拟执行元素（均来自 zhilian.selectors；登录态流程待联机验证）：')
    for name in ('apply_button', 'online_resume', 'submit_button', 'chat_button', 'chat_input', 'send_button', 'upload_input', 'applied_flag', 'sent_message', 'captcha_flag'):
        print(f'  {name}: {_group(name) or "未配置，不能执行该步"}')
    print('路径 A：立即申请/投递简历 → 选在线简历 → 提交；A 未确认时检查 B：聊一聊/继续沟通 → 填招呼语 → 发送 → 消息回读。')


def _locator(value):
    kind, expression = selectors.split_selector(value)
    return f'{kind}:{expression}' if kind != 'text' else 'text:' + expression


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
            if name != 'upload_input' and states is not None and not states.is_displayed:
                continue
            return element, candidate
    return None, ''


def _click(page, name):
    element, candidate = _find(page, name)
    if not element:
        return False
    _captcha(page)
    print(f'将点击 selectors.{name}: {candidate}；文字={getattr(element, "text", "")[:80]}')
    element.click()
    _captcha(page)
    return True


class CaptchaStop(RuntimeError):
    pass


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


def _message_count(page, greeting):
    # 仅检查消息气泡，不在全页 HTML 查输入框的草稿，避免误报发送成功。
    found = 0
    for candidate in _group('sent_message'):
        try:
            bubbles = page.eles(_locator(candidate), timeout=0.3)
        except Exception:
            continue
        count = sum(1 for bubble in bubbles if greeting in str(bubble.text))
        found = max(found, count)
    return found


def _open_path(page) -> str:
    """判定本轮唯一入口：A=立即申请，B=聊一聊；都不满足则 planned。"""
    if _find(page, 'apply_button')[0]:
        return 'A'
    if _find(page, 'chat_button')[0] or _find(page, 'chat_input')[0]:
        return 'B'
    return ''


def _upload_image(page, item, note):
    upload, candidate = _find(page, 'upload_input')
    if not upload:
        return note + '；未找到文件输入控件，图片未发送'
    print(f'将上传 selectors.upload_input: {candidate}')
    upload.input(item['image'])
    return note + '；图片已交给上传控件，附件接收未验证'


def _wait_applied(page, seconds=6.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        _captcha(page)
        if _find(page, 'success_toast', timeout=0.3)[0] or _applied(page):
            return True
        time.sleep(0.4)
    return False


def _send_greeting(page, item):
    """A 投递成功后走「继续沟通」把定制招呼语发出去；返回 (ok, note)。"""
    greeting = (item.get('greeting') or '').strip()
    if not greeting:
        return False, '无招呼语'
    browser = page.browser
    target = page
    editor = page.ele('css:.im-sender__input', timeout=1)
    if not editor and not _click(page, 'chat_continue'):
        return False, '没有「继续沟通」入口'
    if not editor:
        # 「继续沟通」会跳到 i.zhaopin.com/im（同标签或新标签）。原页面可能被关闭，
        # 所以一律用浏览器级 latest_tab 取最新页面，再等 URL 变成 /im。
        deadline = time.monotonic() + 15
        retried = False
        while time.monotonic() < deadline:
            try:
                target = browser.latest_tab
                editor = target.ele('css:.im-sender__input', timeout=1)
                if editor:
                    break
            except Exception:
                editor = None
            # 成功弹窗刚出现时第一次点击可能落在遮罩上，3 秒后重点一次。
            if not retried and time.monotonic() > deadline - 12:
                retried = True
                try:
                    _click(page, 'chat_continue')
                except Exception:
                    pass
            time.sleep(0.8)
    if not editor:
        return False, '未找到聊天输入框'
    try:
        bubbles = lambda: sum(1 for b in target.eles('css:.im-message__bubble--me', timeout=0.4)
                              if greeting in str(b.text))
    except Exception:
        bubbles = lambda: 0
    before = bubbles() if callable(bubbles) else 0
    editor.input(greeting, clear=True)
    time.sleep(0.4)
    try:
        target.ele('css:.im-sender__send-btn', timeout=2).click()
    except Exception:
        if not _click(target, 'chat_send'):
            return False, '未找到发送按钮'
    for _ in range(8):
        time.sleep(0.6)
        _captcha(target)
        try:
            if bubbles() > before:
                return True, '定制招呼语已发送并回读'
        except Exception:
            continue
    return False, '已点击发送但未回读到气泡'


def _deliver_one(page, item, job):
    page.get(item['link'])
    _captcha(page)
    if _applied(page):
        ok, note = _send_greeting(page, item)
        return ('sent' if ok else 'applied'), '页面原已投递，已核实并补记台账' + ('；' + note if ok else '')
    path = _open_path(page)
    if not path:
        return 'planned', 'A/B 均无可见入口，未点击任何按钮'
    if path == 'A':
        try:
            if not _click(page, 'apply_button'):
                return 'unverified', 'A 按钮点击前消失，未执行任何申请'
            time.sleep(1.2)
            # 智联真实弹窗：选择在线简历 → 点「投递简历」。
            online, _ = _find(page, 'online_resume', timeout=1.5)
            if online and 'is-active' not in (online.attr('class') or ''):
                online.click()
                time.sleep(0.3)
            clicked = _click(page, 'submit_button')
            if not clicked and not _wait_applied(page, 3):
                return 'unverified', '未找到弹窗「投递简历」按钮，未确认已投递'
            if not _wait_applied(page, 8):
                return 'unverified', 'A 路径已提交但未回读成功提示，需人工核对'
            time.sleep(1.5)  # 等成功弹窗动画结束，再点「继续沟通」，否则会点到遮罩上
            ok, note = _send_greeting(page, item)
            if ok:
                return 'sent', 'verified：A 路径投递成功（在线简历）；' + note
            return 'applied', 'verified：A 路径投递成功（在线简历）；' + note
        except CaptchaStop:
            raise
        except Exception as exc:
            return 'unverified', f'A 路径执行异常：{exc}；需核对是否实际送达'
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


def _execute(plan, jobs, run_dir, headless):
    # 惰性导入严格放在 --yes 分支；帮助和演练不会加载 DrissionPage。
    from zhilian.auth import open_browser
    from zhilian.login_state import detect_login_state
    # 复用抓取阶段配置的登录态目录（与 crawl_params.json 的 user_data_dir 保持一致），
    # 否则新 profile 必然是未登录状态，真实投递一律被拦。
    user_data_dir = Path(RUNS_DIR) / 'chrome_user_data'
    params_path = Path(run_dir) / 'state' / 'crawl_params.json'
    try:
        params = json.loads(params_path.read_text(encoding='utf-8'))
        if params.get('user_data_dir'):
            user_data_dir = Path(params['user_data_dir'])
    except (OSError, ValueError):
        pass
    page = open_browser(str(user_data_dir), headless=headless)
    results = []
    halted = False
    # 先落到智联首页并等加载，否则登录态未渲染时会被误判为 unknown。
    page.get('https://www.zhaopin.com/')
    try:
        page.wait.load_start()
    except Exception:
        pass
    time.sleep(2)
    state = detect_login_state(page)
    if state in ('captcha', 'need_login', 'unknown'):
        reason = {'captcha': '验证码拦截', 'need_login': '登录态失效',
                  'unknown': '登录态无法确认（需人工核对）'}[state]
        for item in plan:
            results.append({**item, 'status': 'blocked', 'note': reason})
        print(f'汇总：blocked={len(plan)}（{reason}，未执行任何投递）')
        page.quit()
        return 4
    try:
        for item in plan:
            if item['skip']:
                results.append({**item, 'status': 'skipped', 'note': item['skip_reason']})
                continue
            if halted:
                results.append({**item, 'status': 'skipped', 'note': '验证码导致整批停止'})
                continue
            # 确认后材料被改/重渲染：摘要不一致就停下，不发送未核对的内容。
            now_digest = material_digest(run_dir, jobs[item['index'] - 1], index=item['index'])
            if item.get('digest') and now_digest != item['digest']:
                results.append({**item, 'status': 'blocked',
                                'note': '材料在计划确认后发生变化（重渲染/手改），请重新演练核对'})
                continue
            # 每条前重读台账，防同批后续公司和岗位重复发送。
            duplicate, reason = apply_guard.should_skip(item['link'], item['company'])
            if duplicate:
                results.append({**item, 'status': 'skipped', 'note': reason})
                continue
            # 动作前先落 pending：进程中断时，下一次运行会把它当阻塞项。
            entry_id = apply_guard.record_pending(item['link'], item['company'], item['title'], item['greeting'])
            try:
                status, note = _deliver_one(page, item, jobs[item['index'] - 1])
            except CaptchaStop as exc:
                status, note, halted = 'blocked', str(exc), True
            except Exception as exc:
                status, note = 'failed', f'打开详情失败：{exc}'
            apply_guard.record_result(entry_id, item['link'], item['company'], item['title'],
                                      item['greeting'], status=status, note=note)
            results.append({**item, 'status': status, 'note': note})
            print(f'#{item["index"]} {status}: {note}')
            Path(apply_log_path(run_dir)).parent.mkdir(parents=True, exist_ok=True)
            Path(apply_log_path(run_dir)).write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding='utf-8')
            if not halted:
                time.sleep(random.uniform(*INTERVAL_SECONDS))
    finally:
        page.quit()
    success = sum(r['status'] in ('applied', 'sent') for r in results)
    skipped = sum(r['status'] == 'skipped' for r in results)
    planned = sum(r['status'] == 'planned' for r in results)
    blocked = sum(r['status'] == 'blocked' for r in results)
    unverified = sum(r['status'] == 'unverified' for r in results)
    failed = sum(r['status'] == 'failed' for r in results)
    print(f'汇总：成功 verified={success} / 跳过={skipped} / 计划未动 planned={planned} / '
          f'受阻 blocked={blocked} / 失败={failed} / 未确认 unverified={unverified}')
    if blocked:
        return 4
    return 3 if failed or unverified else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='智联投递：不带 --yes 只打印计划')
    parser.add_argument('run_dir')
    parser.add_argument('--yes', action='store_true', help='显式确认执行真实投递')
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
    if args.image:
        shared = Path(args.image).expanduser()
        if not shared.is_file() or shared.stat().st_size <= 0:
            print(f'--image 不是可用图片或大小为 0：{shared}', file=sys.stderr)
            return 2
    try:
        root = Path(args.run_dir).resolve()
        jobs = json.loads(Path(qualified_jobs_path(root)).read_text(encoding='utf-8'))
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
        plan = build_plan(root, jobs, indexes, profile.get('name', ''), not args.no_image, args.image, args.greeting,
                          sort_by=args.sort)
        resume = Path(resume_text_path(root))
        evidence = resume.read_text(encoding='utf-8') if resume.exists() else ''
        facts = json.dumps(profile, ensure_ascii=False)
        for item in plan:
            if item['skip']:
                continue
            ok, errors, warnings = apply_guard.validate_greeting(item['greeting'], evidence, facts, jobs[item['index'] - 1].get('detail_jd', ''))
            if not ok:
                suggestion = apply_guard.fix_greeting(item['greeting'])
                item['skip'] = True
                item['skip_reason'] += ('；' if item['skip_reason'] else '') + '招呼语校验失败：' + '；'.join(errors)
                print(f'#{item["index"]} 清理建议（需人工确认后保存）：{suggestion}')
            for warning in warnings:
                print(f'#{item["index"]} 提醒：{warning}')
        print_plan(plan)
        if not args.yes:
            print('演练完成：未执行任何投递操作。')
            return 0
        if sum(not item['skip'] for item in plan) > MAX_APPLICATIONS:
            raise ValueError(f'单次投递上限 {MAX_APPLICATIONS}，请用 --only 或 --company 缩小范围')
        if not any(not item['skip'] for item in plan):
            print(f'汇总：成功 verified=0 / 跳过={len(plan)} / 失败=0 / 未确认 unverified=0')
            return 0
        return _execute(plan, jobs, root, args.headless)
    except apply_guard.LedgerCorrupt as exc:
        print(f'台账损坏，已停止且未覆盖原文件：{exc}', file=sys.stderr)
        return 3
    except apply_guard.LedgerLockTimeout as exc:
        print(f'台账被占用，已停止：{exc}', file=sys.stderr)
        return 3
    except (OSError, ValueError, ImportError, RuntimeError) as exc:
        print(f'投递失败：{exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace')
    raise SystemExit(main())

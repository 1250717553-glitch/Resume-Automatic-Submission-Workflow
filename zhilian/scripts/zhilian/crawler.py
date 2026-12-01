"""智联列表翻页、详情补采与跨文件去重。"""
import csv
import hashlib
import json
import math
from pathlib import Path
import time
from urllib.parse import urlencode

from paths import RUNS_DIR, STATE_DIR, job_data_dir
from zhilian.auth import check_login_status, open_browser
from zhilian.city_codes import resolve_city_pair
from zhilian.data_loader import read_job_csv
from zhilian.parsers import (JOB_FIELDS, dedupe_key, extract_embedded_json,
                             extract_job_id, merge_detail_into_job,
                             parse_detail_json, parse_list_dom, parse_list_json)
from zhilian.state import CrawlState
from zhilian.utils import get_logger, jitter_sleep, looks_like_captcha, now_ts

LOG = get_logger()


class CrawlBlocked(RuntimeError):
    """风控或登录缺失，调用方不得重试。"""


def duplicate_ratio(jobs, previous_keys):
    keys = [dedupe_key(job) for job in jobs if dedupe_key(job)]
    return sum(key in previous_keys for key in keys) / len(keys) if keys else 0.0


def should_skip_remaining_pages(page_size, duplicates):
    return page_size > 0 and duplicates / page_size >= 0.8


def _parse_list(html, page=None, base_url='https://sou.zhaopin.com/'):
    payload = extract_embedded_json(html)
    return parse_list_json(payload, base_url=base_url) or parse_list_dom(page if page is not None else html)


def _empty_result(payload, html):
    if isinstance(payload, dict):
        for key, value in payload.items():
            if key in ('jobList', 'positionList', 'results') and value == []:
                return True
            if isinstance(value, dict) and _empty_result(value, ''):
                return True
    return any(text in html for text in ('暂未找到', '暂无职位', '没有符合', '未找到相关职位'))


def _blocked(reason, html, folder):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    snapshot = folder / ('captcha_' + time.strftime('%Y%m%d_%H%M%S') + '_' + str(time.time_ns()) + '.html')
    snapshot.write_text(str(html or ''), encoding='utf-8')
    raise CrawlBlocked(f'{reason}；已保存现场：{snapshot}。请人工处理后再运行。')


def _detail(job, session, folder):
    job_id = job.get('job_id') or extract_job_id(job.get('link', ''))
    if not job_id:
        LOG.warning('岗位缺少 job_id，保留列表字段：%s', job.get('title', ''))
        return {}
    for attempt in range(3):
        jitter_sleep(1, 2)
        try:
            response = session.get(
                'https://fe-api.zhaopin.com/c/i/jobs/position-detail-new',
                params={'number': job_id}, timeout=(10, 20),
                headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36',
                         'Referer': job.get('link') or 'https://sou.zhaopin.com/'})
            if looks_like_captcha(response.status_code, response.text, response.cookies):
                _blocked('详情接口出现安全验证', response.text, folder)
            if response.status_code in (401, 403):
                _blocked('详情接口拒绝访问或登录失效', response.text, folder)
            response.raise_for_status()
            payload = response.json()
            if payload.get('code') == 500 and payload.get('apiCode') == 211:
                LOG.warning('岗位已失效：%s', job_id)
                return None
            detail = parse_detail_json(payload)
            if not detail:
                raise ValueError('详情接口未返回可识别的岗位字段')
            return detail
        except CrawlBlocked:
            raise
        except Exception as exc:
            if attempt == 2:
                LOG.warning('详情补采失败，保留列表字段 %s：%s', job_id, exc)
                return {}


def crawl(params: dict, out_csv: str, *, headless=True, count_limit=None,
          dump_html=None, dry_run=False) -> dict:
    started = now_ts()
    summary = {'written': 0, 'skipped': 0, 'files': [], 'keywords': [],
               'cities': [], 'started_at': started, 'finished_at': '', 'parsed': 0,
               'skip_reasons': []}
    if dry_run:
        if not dump_html:
            raise ValueError('dry-run 必须提供 --dump-html 本地列表 HTML。')
        html = Path(dump_html).read_text(encoding='utf-8-sig')
        if looks_like_captcha(200, html, []):
            raise CrawlBlocked('离线样本是安全验证页；dry-run 不写入快照。')
        jobs = _parse_list(html)
        if not jobs and not _empty_result(extract_embedded_json(html), html):
            raise ValueError('本地 HTML 未解析出岗位，页面结构待核对。')
        summary['keywords'] = [str(k) for k in (params.get('keywords') or [])]
        summary['cities'] = [str(c.get('name') if isinstance(c, dict) else c)
                             for c in (params.get('cities') or [])]
        summary.update(parsed=len(jobs), finished_at=now_ts())
        print(json.dumps(summary, ensure_ascii=False))
        return summary
    raw_keywords = params.get('keywords')
    if not isinstance(raw_keywords, list) or not raw_keywords:
        raise ValueError('keywords 必须是非空列表。')
    keywords = []
    for keyword in raw_keywords:
        text = str(keyword or '').strip()
        if not text:
            raise ValueError('keywords 不能包含空字符串。')
        keywords.append(text)
    raw_cities = params.get('cities')
    if not isinstance(raw_cities, list) or not raw_cities:
        raise ValueError('cities 必须是非空列表。')
    cities = []
    for city in raw_cities:
        if isinstance(city, dict):
            name, resolved = resolve_city_pair(city.get('name') or city.get('code'))
            code = str(city.get('code') or resolved)
        else:
            name, code = resolve_city_pair(city)
        if not code:
            raise ValueError(f'城市编码未核实：{name}，请先确认城市码。')
        cities.append((name, code))
    max_pages = params.get('max_pages')
    if max_pages is not None:
        try:
            max_pages = int(max_pages)
        except (TypeError, ValueError):
            raise ValueError('max_pages 必须是 >=1 的整数。') from None
        if max_pages < 1:
            raise ValueError('max_pages 必须 >=1。')
    summary['keywords'] = keywords
    summary['cities'] = [name for name, _ in cities]
    limit = int(params.get('count_per_keyword', 0) if count_limit is None else count_limit)
    if limit < 0:
        raise ValueError('数量限制不能为负数。')
    output = Path(out_csv).resolve()
    folder = Path(params.get('run_dir') or output.parent) / 'intermediate'
    state = CrawlState(Path(params.get('state_path') or Path(STATE_DIR) / 'crawl_state.json'))
    # CSV 是已写盘的权威记录；状态文件只辅助恢复，不据未落盘状态丢弃岗位。
    # CSV 是已写盘的权威记录；历史 CSV 参与去重，避免重复采集、
    # 但已去重的岗位不会再占用本轮 --count 名额（collected 只在真正写入后递增）。
    state.seen_keys.clear()
    history = set(Path(job_data_dir()).glob('*.csv')) | set(output.parent.glob('*.csv'))
    for source in sorted(history):
        for job in read_job_csv(source):
            state.mark_seen(dedupe_key(job))
    page = open_browser(params.get('user_data_dir') or Path(RUNS_DIR) / 'chrome_user_data', headless=headless)
    handle = None
    import requests
    session = requests.Session()
    total_pages = 0
    try:
        for keyword in keywords:
            for city_name, code in cities:
                previous_keys = set()
                page_no, collected, page_cap = 1, 0, max_pages
                while page_cap is None or page_no <= page_cap:
                    url = 'https://sou.zhaopin.com/?' + urlencode({'jl': code, 'kw': keyword, 'p': page_no})
                    for attempt in range(3):
                        try:
                            loaded = page.get(url)
                            if loaded is False:
                                status = check_login_status(page)
                                if status in ('captcha', 'need_login'):
                                    _blocked('安全验证或登录失效', page.html, folder)
                                raise RuntimeError('列表页面加载失败')
                            break
                        except CrawlBlocked:
                            raise
                        except Exception:
                            if attempt == 2:
                                raise
                            jitter_sleep(3, 5)
                    html = page.html
                    status = check_login_status(page)
                    if status in ('captcha', 'need_login'):
                        _blocked('检测到安全验证' if status == 'captcha' else '未登录或登录已过期', html, folder)
                    if dump_html:
                        target = Path(dump_html)
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_text(html, encoding='utf-8')
                    jobs = _parse_list(html, page, url)
                    if not jobs:
                        if _empty_result(extract_embedded_json(html), html):
                            break
                        raise RuntimeError('列表未解析出岗位且未发现空页标志，请用 --dump-html 保存页面核对选择器。')
                    summary['parsed'] += len(jobs)
                    if previous_keys and duplicate_ratio(jobs, previous_keys) >= 0.8:
                        reason = {'keyword': keyword, 'city': city_name, 'page': page_no,
                                  'reason': '相邻页重复率≥0.8，跳过剩余分页'}
                        summary['skip_reasons'].append(reason)
                        summary['skipped'] += len(jobs)
                        LOG.warning('%s', reason)
                        break
                    keys = {dedupe_key(job) for job in jobs if dedupe_key(job)}
                    digest = hashlib.sha256('\n'.join(sorted(keys)).encode('utf-8')).hexdigest()
                    state.page_hashes[url] = sorted(keys)
                    state.seen_pages.add(digest)
                    if limit:
                        wanted = math.ceil(limit / len(jobs))
                        page_cap = wanted if page_cap is None else min(page_cap, wanted)
                    for job in jobs:
                        if limit and collected >= limit:
                            break
                        key = dedupe_key(job)
                        if not key or state.is_seen(key):
                            summary['skipped'] += 1
                            continue
                        detail = _detail(job, session, folder)
                        if detail is None:
                            summary['skipped'] += 1
                            continue
                        merged = merge_detail_into_job(job, detail)
                        merged.update(source_keyword=keyword, crawled_at=now_ts())
                        final_key = dedupe_key(merged)
                        if state.is_seen(final_key):
                            summary['skipped'] += 1
                            continue
                        if handle is None:
                            output.parent.mkdir(parents=True, exist_ok=True)
                            exists = output.exists() and output.stat().st_size > 0
                            handle = output.open('a', encoding='utf-8-sig', newline='')
                            writer = csv.DictWriter(handle, fieldnames=JOB_FIELDS)
                            if not exists:
                                writer.writeheader()
                            summary['files'] = [str(output)]
                        writer.writerow({field: '' if merged.get(field) is None else merged.get(field, '')
                                         for field in JOB_FIELDS})
                        handle.flush()
                        collected += 1
                        state.mark_seen(key)
                        state.mark_seen(final_key)
                        summary['written'] += 1
                    state.save()
                    previous_keys = keys
                    total_pages += 1
                    if limit and collected >= limit:
                        break
                    page_no += 1
                    jitter_sleep(3, 5)
                    if total_pages % 10 == 0:
                        jitter_sleep(25, 35)
        summary['finished_at'] = now_ts()
        print(json.dumps(summary, ensure_ascii=False))
        return summary
    finally:
        if handle is not None:
            handle.close()
        session.close()
        page.quit()

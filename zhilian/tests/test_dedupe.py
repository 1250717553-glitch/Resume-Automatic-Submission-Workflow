"""去重、状态与风控工具的离线回归。"""
import csv
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from zhilian.crawler import duplicate_ratio, should_skip_remaining_pages
from zhilian.data_loader import load_job_data
from zhilian.parsers import JOB_FIELDS, dedupe_key
from zhilian.state import CrawlState
from zhilian.utils import looks_like_captcha, sanitize_filename


def test_cross_csv_dedupe(tmp_path):
    job_id = 'CC281784280J40109517108'
    rows = [{'job_id': job_id, 'link': f'https://jobs.zhaopin.com/{job_id}.htm?utm_source=a'},
            {'job_id': job_id, 'link': f'https://www.zhaopin.com/jobdetail/{job_id}.htm'}]
    paths = []
    for i, row in enumerate(rows):
        path = tmp_path / f'{i}.csv'
        with path.open('w', encoding='utf-8-sig', newline='') as handle:
            writer = csv.DictWriter(handle, fieldnames=JOB_FIELDS)
            writer.writeheader()
            writer.writerow(row)
        paths.append(path)
    assert dedupe_key(rows[0]) == dedupe_key(rows[1])
    assert len(load_job_data(paths)) == 1
    assert dedupe_key({'link': 'https://WWW.zhaopin.com/job/x/?utm_source=a#z'}) == dedupe_key({'link': 'https://www.zhaopin.com/job/x'})


def test_duplicate_boundary():
    jobs = [{'job_id': str(i)} for i in range(10)]
    assert duplicate_ratio(jobs, {f'id:{i}' for i in range(8)}) == .8
    assert should_skip_remaining_pages(10, 10)
    assert not should_skip_remaining_pages(10, 8)
    assert not should_skip_remaining_pages(0, 0)
    assert duplicate_ratio([], set()) == 0


def test_filename():
    assert sanitize_filename(' a/b:c*?"<>|. ') == 'a_b_c______'
    assert sanitize_filename('CON') == '_CON'
    assert sanitize_filename('...') == 'unnamed'
    assert len(sanitize_filename('岗' * 100)) == 80


def test_captcha():
    assert looks_like_captcha(200, 'Security Verification', [])
    assert looks_like_captcha(403, '<script src="TEOCaptchaWidget.js"></script>', [])
    assert looks_like_captcha(200, '', [{'name': 'EO-Bot-Captcha-Token', 'value': 'redacted'}])
    assert not looks_like_captcha(403, 'Forbidden', [])
    assert not looks_like_captcha(200, '正常岗位列表：验证码工程师', {})
    assert not looks_like_captcha(200, 'x' * 5120 + 'Security Verification', {})


def test_state(tmp_path):
    path = tmp_path / 'nested/state.json'
    state = CrawlState(path)
    state.mark_seen('id:1')
    state.page_hashes['page1'] = ['id:1']
    state.seen_pages.add('hash1')
    state.save()
    loaded = CrawlState(path)
    assert loaded.is_seen('id:1')
    assert loaded.page_hashes == {'page1': ['id:1']}
    assert loaded.seen_pages == {'hash1'}
    assert list(path.parent.iterdir()) == [path]
    path.write_text('{bad', encoding='utf-8')
    assert not CrawlState(path).seen_keys

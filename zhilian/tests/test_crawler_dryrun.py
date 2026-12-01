"""本地夹具 dry-run：禁止网络、浏览器和输出写盘。"""
import json
from pathlib import Path
import re
import sys
from urllib.parse import parse_qs, urlsplit

import pytest
import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from stages.crawl_jobs import main
from zhilian import crawler

FIXTURE = ROOT / 'tests/fixtures/zhilian_list_sample.html'


@pytest.fixture(autouse=True)
def forbid_live(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError('离线测试禁止网络和浏览器')
    monkeypatch.setattr(crawler, 'open_browser', forbidden)
    monkeypatch.setattr(requests.sessions.Session, 'request', forbidden)


def test_dry_run_cli(tmp_path, capsys, monkeypatch):
    params = tmp_path / 'params.json'
    params.write_text(json.dumps({'keywords': ['Python'], 'cities': [{'name': '杭州', 'code': '653'}]}), encoding='utf-8')
    output = tmp_path / 'job_data'
    import stages.crawl_jobs as stage
    monkeypatch.setattr(stage, 'job_data_dir', lambda: str(output))
    before = set(tmp_path.rglob('*'))
    assert main(['--params', str(params), '--run-dir', str(tmp_path / 'run'),
                 '--dry-run', '--dump-html', str(FIXTURE)]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary['parsed'] >= 3
    assert summary['written'] == 0 and summary['files'] == []
    assert before == set(tmp_path.rglob('*'))
    assert not list(tmp_path.rglob('*.csv'))
    assert not list(tmp_path.rglob('crawl_summary.json'))


def test_dom_fallback_dryrun(tmp_path):
    html = re.sub(r'<script\b[^>]*>.*?</script>', '', FIXTURE.read_text(encoding='utf-8'), flags=re.S)
    source = tmp_path / 'list.html'
    source.write_text(html, encoding='utf-8')
    summary = crawler.crawl({}, str(tmp_path / 'absent/result.csv'), dry_run=True, dump_html=source)
    assert summary['parsed'] >= 3
    assert not (tmp_path / 'absent').exists()


def test_live_loop_with_offline_fakes(tmp_path, monkeypatch):
    # 仅注入内存页面与响应，不创建任何真实网络连接或浏览器。
    html = FIXTURE.read_text(encoding='utf-8')
    class Page:
        url = ''
        closed = False
        def get(self, url):
            self.url = url
            self.html = html
        def cookies(self, **kwargs):
            return []
        def ele(self, *args, **kwargs):
            return None
        def quit(self):
            self.closed = True
    class Response:
        status_code, text, cookies = 200, '{}', []
        def raise_for_status(self):
            pass
        def json(self):
            return {'code': 200, 'data': {'detailedPosition': {
                'positionName': '示例职位', 'jobDesc': '<p>岗位职责：Python</p>'}}}
    class Session:
        def get(self, *args, **kwargs):
            return Response()
        def close(self):
            pass
    page = Page()
    monkeypatch.setattr(crawler, 'open_browser', lambda *a, **k: page)
    monkeypatch.setattr(requests, 'Session', Session)
    monkeypatch.setattr(crawler, 'jitter_sleep', lambda *a: None)
    monkeypatch.setattr(crawler, 'job_data_dir', lambda: str(tmp_path / 'csv'))
    params = {'keywords': ['Python'], 'cities': ['杭州'], 'count_per_keyword': 0,
              'state_path': str(tmp_path / 'state.json'), 'run_dir': str(tmp_path / 'run')}
    summary = crawler.crawl(params, str(tmp_path / 'csv/first.csv'))
    assert summary['written'] == 4
    assert summary['skip_reasons'][0]['page'] == 2
    assert page.closed
    # Fresh matching can include current versions of previously collected jobs.
    summary = crawler.crawl(params, str(tmp_path / 'csv/second.csv'), count_limit=4)
    assert summary['written'] == 4
    # Incremental mode skips existing jobs and still checks the next page.
    summary = crawler.crawl({**params, 'dedupe_history': True}, str(tmp_path / 'csv/third.csv'), count_limit=4)
    assert summary['written'] == 0
    assert summary['skip_reasons'][0]['page'] == 2
    assert not (tmp_path / 'csv/third.csv').exists()


@pytest.mark.parametrize('loaded', [True, False])
def test_captcha_stops_before_detail(tmp_path, monkeypatch, loaded):
    class Page:
        url = 'https://sou.zhaopin.com/'
        html = '<html>Security Verification</html>'
        def get(self, url):
            return loaded
        def cookies(self, **kwargs):
            return []
        def quit(self):
            pass
    monkeypatch.setattr(crawler, 'open_browser', lambda *a, **k: Page())
    monkeypatch.setattr(crawler, 'job_data_dir', lambda: str(tmp_path / 'csv'))
    with pytest.raises(crawler.CrawlBlocked, match='安全验证'):
        crawler.crawl({'keywords': ['Python'], 'cities': ['杭州'],
                       'run_dir': str(tmp_path), 'state_path': str(tmp_path / 'state.json')},
                      str(tmp_path / 'csv/new.csv'))
    assert len(list((tmp_path / 'intermediate').glob('captcha_*.html'))) == 1
    assert not list(tmp_path.rglob('*.csv'))


def test_missing_source_does_not_start_browser(tmp_path):
    with pytest.raises(ValueError, match='dump-html'):
        crawler.crawl({}, str(tmp_path / 'result.csv'), dry_run=True)
    assert not list(tmp_path.iterdir())


def test_overlapping_page_still_collects_new_jobs(tmp_path, monkeypatch):
    visited = []

    class Page:
        html = '<html></html>'

        def get(self, url):
            self.url = url
            visited.append(int(parse_qs(urlsplit(url).query)['p'][0]))

        def quit(self):
            pass

    def parse_page(html, page, url):
        ids = (1, 2, 3, 4, 5) if visited[-1] == 1 else (1, 2, 3, 4, 6)
        return [{'job_id': str(job_id), 'title': f'示例岗位 {job_id}'} for job_id in ids]

    monkeypatch.setattr(crawler, 'open_browser', lambda *args, **kwargs: Page())
    monkeypatch.setattr(crawler, 'check_login_status', lambda page: 'logged_in')
    monkeypatch.setattr(crawler, '_parse_list', parse_page)
    monkeypatch.setattr(crawler, '_detail', lambda *args: {})
    monkeypatch.setattr(crawler, 'jitter_sleep', lambda *args: None)
    params = {'keywords': ['Python'], 'cities': ['杭州'], 'max_pages': 2,
              'state_path': str(tmp_path / 'state.json')}
    out = tmp_path / 'jobs.csv'

    summary = crawler.crawl(params, str(out), count_limit=6)

    assert visited == [1, 2]
    assert summary['written'] == 6
    assert {job['job_id'] for job in crawler.read_job_csv(out)} == set('123456')

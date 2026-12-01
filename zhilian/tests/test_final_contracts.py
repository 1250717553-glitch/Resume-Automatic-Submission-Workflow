"""最终验收契约：多链接计划、排序、材料摘要、verify 边界、登录态与抓取计数。"""
import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import paths
from deliver import apply, material_index
from verify import verify_no_fabrication
from zhilian import login_state, selectors
from stages import crawl_jobs


@pytest.fixture
def run(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, 'sent_ledger_path', lambda: str(tmp_path / 'ledger.json'))
    for name in ('state', 'materials', 'deliver', 'intermediate'):
        (tmp_path / name).mkdir()
    (tmp_path / 'state/resume_text.txt').write_text('Python 后端开发，QPS 800→3200，熟悉 Docker。', encoding='utf-8')
    return tmp_path


def _jobs():
    return [{'company': 'A 公司', 'title': '后端', 'link': 'https://jobs.zhaopin.com/1.htm', 'score': 60,
             'links': ['https://jobs.zhaopin.com/1b.htm']},
            {'company': 'B 公司', 'title': '平台', 'link': 'https://jobs.zhaopin.com/2.htm', 'score': 90}]


def test_plan_expands_links_and_sorts_by_score(run):
    plan = apply.build_plan(run, _jobs(), [1, 2], '', False, shared_greeting='熟悉接口设计与自动化测试。')
    assert [(item['index'], item['link']) for item in plan] == [
        (1, 'https://jobs.zhaopin.com/1.htm'), (1, 'https://jobs.zhaopin.com/1b.htm'),
        (2, 'https://jobs.zhaopin.com/2.htm')]
    ranked = apply.build_plan(run, _jobs(), [1, 2], '', False, shared_greeting='熟悉接口设计与自动化测试。',
                              sort_by='score')
    assert [item['index'] for item in ranked] == [2, 1, 1]


def test_material_digest_changes_with_greeting(run):
    (run / 'materials/greeting_1_A 公司.txt').write_text('熟悉接口设计。', encoding='utf-8')
    (run / 'materials/resume_1_A 公司.json').write_text('{"optimized_resume": {}}', encoding='utf-8')
    first = material_index.material_digest(run, _jobs()[0], index=1)
    (run / 'materials/greeting_1_A 公司.txt').write_text('熟悉接口设计与自动化测试。', encoding='utf-8')
    assert material_index.material_digest(run, _jobs()[0], index=1) != first


def test_verify_material_missing_and_json(run, monkeypatch):
    assert verify_no_fabrication.main([str(run), '--material', 'materials/absent.txt', '--json']) == 1
    good = run / 'materials/named.txt'
    good.write_text('熟悉 Docker。', encoding='utf-8')
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        code = verify_no_fabrication.main([str(run), '--material', str(good), '--json'])
    assert code == 0
    report = json.loads(buffer.getvalue())
    assert report['ok'] and report['mode'] == 'material'


def test_verify_no_text_and_deliver_cell(run):
    (run / 'materials/resume_1_A 公司.json').write_text(
        json.dumps({'optimized_resume': {'skills': ['Kubernetes']}}, ensure_ascii=False), encoding='utf-8')
    (run / 'state/qualified_jobs.json').write_text(json.dumps(_jobs()[:1], ensure_ascii=False), encoding='utf-8')
    # no-text：不比对词项，只看文件存在。
    assert verify_no_fabrication.main([str(run), '--no-text', '--material', 'materials/resume_1_A 公司.json']) == 0
    folder = run / 'deliver/#1-A 公司-后端'
    folder.mkdir()
    (folder / '岗位信息+招呼语.md').write_text('# 岗位信息\n\n熟悉 Kubernetes 与接口设计。', encoding='utf-8')
    (folder / '候选人.png').write_bytes(b'png')
    assert verify_no_fabrication.main([str(run), '--deliver-cell', '1', '--no-text']) == 1
    from PIL import Image
    Image.new('RGB', (32, 32), 'white').save(folder / '候选人.png')
    assert verify_no_fabrication.main([str(run), '--deliver-cell', '1', '--no-text']) == 0
    assert verify_no_fabrication.main([str(run), '--deliver-cell', '1']) == 1  # 文本含 Kubernetes 无出处


def test_two_calls_on_same_verify_do_not_read_message(run):
    # 只提供文件；没有任何 message/会话对象，仍应给出确定结论。
    (run / 'materials/greeting_1_A 公司.txt').write_text('熟悉 Docker。', encoding='utf-8')
    assert verify_no_fabrication.main([str(run), '--material', 'materials/greeting_1_A 公司.txt']) == 0


@pytest.mark.parametrize('state_name,groups', [
    ('captcha', ('captcha_flag',)),
    ('need_login', ('el_login_button',)),
    ('logged_in', ('el_logged_in',)),
    ('unknown', ()),
])
def test_detect_login_state(monkeypatch, state_name, groups):
    chosen = set(groups)

    def fake_has(page, group):
        return group in (selectors.DELIVERY.get('captcha_flag', ()), selectors.LOGIN.get('el_captcha', ()),
                         selectors.LOGIN.get('el_login_button', ()), selectors.LOGIN.get('el_logged_in', ())) and \
            (('captcha' in state_name and group == selectors.DELIVERY.get('captcha_flag', ())) or
             ('need_login' in state_name and group == selectors.LOGIN.get('el_login_button', ())) or
             ('logged_in' in state_name and group == selectors.LOGIN.get('el_logged_in', ())))

    monkeypatch.setattr(login_state, '_has', fake_has)
    class Page:
        url = 'https://sou.zhaopin.com/'
        cookies = []
    assert login_state.detect_login_state(Page()) == state_name


def test_crawl_count_zero_means_unlimited(tmp_path):
    params = tmp_path / 'params.json'
    params.write_text(json.dumps({'keywords': ['python'], 'cities': [{'name': '北京', 'code': '530'}],
                                  'count_per_keyword': 3, 'max_pages': 1,
                                  'filters': {'salary': '1-2万'}, 'min_count': 2}, ensure_ascii=False),
                      encoding='utf-8')
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        assert crawl_jobs.main(['--params', str(params), '--run-dir', str(tmp_path / 'run'), '--dry-run',
                                '--count', '0']) == 0
    plan = json.loads(buffer.getvalue())
    assert plan['count_limit'] == 0
    assert plan['unsupported'] == ['filters', 'min_count']

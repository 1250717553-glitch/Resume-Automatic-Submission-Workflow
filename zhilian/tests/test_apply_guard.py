import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import paths
from deliver import apply_guard as guard


@pytest.fixture(autouse=True)
def ledger(tmp_path, monkeypatch):
    target = tmp_path / 'sent_ledger.json'
    monkeypatch.setattr(paths, 'sent_ledger_path', lambda: str(target))
    return target


def test_ledger_roundtrip_and_double_dedupe():
    guard.record_sent('https://jobs.zhaopin.com/CC123J456.htm?from=a', '星河科技有限公司', '开发', '有接口开发经验')
    assert guard.should_skip('https://jobs.zhaopin.com/CC123J456.htm?other=b')[0]
    assert guard.should_skip('https://jobs.zhaopin.com/other.htm', '星河网络股份有限公司')[0]
    assert not guard.should_skip('https://jobs.zhaopin.com/new.htm', '远山科技')[0]
    assert guard.load_ledger()['stats']['total'] == 1


@pytest.mark.parametrize('name', ['星河科技有限公司', '张先生 星河（科技）集团有限公司', '星河网络信息股份有限公司', '星河 有限责任公司'])
def test_company_normalization(name):
    assert guard._core(name) == '星河'


def test_corrupt_ledger(ledger):
    ledger.write_text('{broken', encoding='utf-8')
    # 只读展示可以降级为空；任何会写台账或据此判定的路径必须显式报错。
    assert guard.load_ledger()['entries'] == []
    with pytest.raises(guard.LedgerCorrupt):
        guard.should_skip('url')
    ledger.write_text('{"entries":null}', encoding='utf-8')
    with pytest.raises(guard.LedgerCorrupt):
        guard.should_skip('url')


def test_pending_blocks_until_finalized():
    entry_id = guard.record_pending('https://example.com/p', '星河', '开发', '有接口经验')
    assert guard.should_skip('https://example.com/p')[0]
    guard.record_result(entry_id, 'https://example.com/p', '星河', '开发', '有接口经验', 'sent', 'ok')
    entry = guard.load_ledger()['entries'][0]
    assert entry['status'] == 'sent' and entry['id'] == entry_id


def test_dedupe_uses_company_and_position():
    guard.record_sent('https://example.com/a', '星河科技有限公司', '后端开发', '')
    assert guard.should_skip('https://example.com/b', '星河网络股份有限公司', '后端开发')[0]
    assert not guard.should_skip('https://example.com/b', '星河网络股份有限公司', '测试工程师')[0]


def test_failed_is_retryable_unverified_is_blocked():
    guard.record_sent('https://example.com/1', '星河', '', '', status='failed')
    assert not guard.should_skip('https://example.com/1')[0]
    guard.record_sent('https://example.com/1', '星河', '', '', status='unverified')
    assert guard.should_skip('https://example.com/1')[0]


@pytest.mark.parametrize(('text', 'reason'), [
    ('您好，能使用 Python 交付接口。', '客套词'),
    ('可以全职坐班，负责接口开发。', '就业类型'),
    ('项目中使用数据库。毕业于南华大学。', '学校/专业'),
    ('我是星海大学计算机专业的学生，熟悉接口开发。', '身份标签'),
    ('不知是否可以介绍岗位？', '反问'),
    ('优化接口性能提升了37%。', '数字'),
    ('开发3个接口。', '数字'),
])
def test_greeting_blocks(text, reason):
    ok, errors, _ = guard.validate_greeting(text)
    assert not ok
    assert any(reason in error for error in errors)


def test_numeric_evidence_and_jd_school():
    assert guard.validate_greeting('完成37个接口。', '完成37个接口。')[0]
    assert guard.validate_greeting('项目应用给排水知识。', jd_text='要求给排水知识')[0]
    assert not guard.validate_greeting('完成37个接口。', '完成137个接口。')[0]


def test_fix_idempotent():
    original = '您好，我是南华大学给排水专业的应届生，' + '负责接口设计、数据清洗与自动化测试，能够结合现有系统定位故障并交付可维护的服务。' * 5 + '请问还招人吗？'
    fixed = guard.fix_greeting(original)
    assert guard.fix_greeting(fixed) == fixed
    assert len(fixed) <= 120
    assert '您好' not in fixed and '请问' not in fixed
    assert guard.fix_greeting('负责接口开发。') == '负责接口开发。'



def test_pending_blocks_resend_until_result(tmp_path, monkeypatch):
    import deliver.apply_guard as guard
    guard.paths.sent_ledger_path = lambda: str(tmp_path / 'ledger.json')
    entry = guard.record_pending('https://example.com/1', '示例公司', '后端工程师', '您好')
    assert entry
    skip, _ = guard.should_skip('https://example.com/1', '示例公司', '后端工程师')
    assert skip is True
    guard.record_result(entry, 'https://example.com/1', '示例公司', '后端工程师', '您好', 'failed', '页面超时')
    skip, _ = guard.should_skip('https://example.com/1', '示例公司', '后端工程师')
    assert skip is False


def test_corrupt_ledger_fails_closed(tmp_path, monkeypatch):
    import deliver.apply_guard as guard
    ledger = tmp_path / 'ledger.json'
    ledger.write_text('{broken json', encoding='utf-8')
    guard.paths.sent_ledger_path = lambda: str(ledger)
    with pytest.raises(guard.LedgerCorrupt):
        guard.load_ledger(strict=True)
    with pytest.raises(guard.LedgerCorrupt):
        guard.record_pending('https://example.com/2', '公司', '岗位', '您好')


def test_numeric_tokens_keep_units_and_do_not_substring_match():
    from deliver.apply_guard import _number_tokens
    tokens = _number_tokens('QPS 从 800 提升到 3200，转化率 25%，面试 5 轮')
    assert '800' in tokens and '3200' in tokens and '25%' in tokens
    assert '5' in tokens and '25' not in tokens


def test_two_workers_cannot_reserve_job_aliases(ledger):
    from concurrent.futures import ThreadPoolExecutor
    paths = ['https://jobs.zhaopin.com/CC123456789J123456789.htm',
             'https://www.zhaopin.com/jobdetail/CC123456789J123456789.htm']
    with ThreadPoolExecutor(max_workers=2) as workers:
        claims = list(workers.map(lambda url: guard.record_pending(url, '示例', '开发', '合成内容'), paths))
    assert sum(claim is not None for claim in claims) == 1
    assert len(guard.load_ledger(strict=True)['entries']) == 1


def test_only_the_verified_job_reference_is_excluded_from_resume_claims():
    job = {'company': '360科技', 'title': '3D建模实习生'}
    opening = '关注到360科技的3D建模实习生岗位，'
    assert guard.validate_greeting(opening + '我做过模型制作。', job=job)[0]
    assert not guard.validate_greeting(opening + '我制作了360个模型。', job=job)[0]
    assert not guard.validate_greeting(opening + '我可实习。', job=job)[0]
    assert not guard.validate_greeting(opening.replace('360', '123') + '做过模型制作。', job=job)[0]

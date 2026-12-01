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
    assert guard.load_ledger()['entries'] == []
    ledger.write_text('{"entries":null}', encoding='utf-8')
    assert not guard.should_skip('url')[0]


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

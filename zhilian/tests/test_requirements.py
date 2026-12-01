"""岗位需求抽取的离线单测（不联网、不真调 LLM）。

覆盖：学历/经验/薪资边界与"薪资面议"、JD 正则抽取、硬门槛、LLM 兜底失败必须回退。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))

from matcher.requirements import (  # noqa: E402
    extract_requirements,
    parse_degree_level,
    parse_exp_years,
    parse_salary,
)


# ---------------------------------------------------------------------------
# 学历
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('text,expected', [
    ('博士', 6),
    ('硕士', 5),
    ('研究生', 5),
    ('本科', 4),
    ('本科及以上', 4),      # "及以上"不抬高门槛
    ('大专或本科', 3),      # 并列取最低可接受档
    ('大专', 3),
    ('中专/高中', 2),
    ('不限', 0),
    ('学历不限', 0),
    ('', 0),
    (None, 0),
])
def test_parse_degree_level(text, expected):
    assert parse_degree_level(text) == expected


def test_parse_degree_level_unrecognized_uses_default():
    assert parse_degree_level('看能力', default=4) == 4


# ---------------------------------------------------------------------------
# 经验
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('text,expected', [
    ('3-5年', 3.0),        # 区间取下限
    ('3~5 年', 3.0),
    ('1.5-2.5年', 1.5),
    ('2.5年以上', 2.5),
    ('5年以上', 5.0),
    ('经验不限', 0.0),
    ('不接受应届，要求3年以上相关经验', 3.0),
    ('不可接受应届，要求3年经验', 3.0),
    ('应届', 0.0),
    ('应届毕业生', 0.0),
    ('1年以内', 0.0),
    ('', None),
    ('面议', None),
])
def test_parse_exp_years(text, expected):
    assert parse_exp_years(text) == expected


# ---------------------------------------------------------------------------
# 薪资
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('text,expected', [
    ('15-25K', (15, 25)),
    ('20K', (20, 20)),
    ('1.5-2万', (15, 20)),
    ('1-2万', (10, 20)),
    ('15-25K·13薪', (15, 25)),
    ('月薪1-1.4万，3年经验', (10, 14)),
    ('面议', (0, 0)),
    ('', (0, 0)),
])
def test_parse_salary(text, expected):
    assert parse_salary(text) == expected


# ---------------------------------------------------------------------------
# 整段 JD 抽取
# ---------------------------------------------------------------------------

JD_FULL = """岗位职责：负责公司核心业务系统的后端开发与维护。
任职要求：
1. 本科及以上学历，计算机相关专业；
2. 3-5 年 Python 开发经验，熟悉 Django/Flask；
3. 熟悉 MySQL、Redis，有 Docker 使用经验；
4. 薪资 15-25K，五险一金。
"""


def test_extract_requirements_from_full_jd():
    result = extract_requirements(JD_FULL)
    assert result['degree_level'] == 4
    assert result['exp_years'] == 3.0
    assert (result['salary_min'], result['salary_max']) == (15, 25)
    # 技能：词表命中，展示名保留可读写法
    assert 'Python' in result['skills']
    assert 'MySQL' in result['skills']
    assert 'Redis' in result['skills']
    assert result['raw']['source'] == 'rule'


def test_extract_requirements_salary_neutralizes_year_noise():
    """JD 里"3-5年"在金额之前，不能被误当成薪资数字。"""
    result = extract_requirements('3-5年经验，月薪 18-22K。')
    assert (result['salary_min'], result['salary_max']) == (18, 22)
    assert result['exp_years'] == 3.0


def test_extract_requirements_negotiable_salary():
    result = extract_requirements('本科及以上，3年以上经验，薪资面议。')
    assert result['degree_level'] == 4
    assert (result['salary_min'], result['salary_max']) == (0, 0)


@pytest.mark.parametrize('text,expected', [
    ('薪资20-30万元/年', (17, 25)),
    ('工资450-500元/天', (10, 11)),
    ('项目预算50万元，月薪12-15K', (12, 15)),
    ('设备采购预算50万元。', (0, 0)),
    ('餐补30元/天，月薪12-15K', (12, 15)),
    ('工资面议，每月交通补贴1000元/月', (0, 0)),
])
def test_extract_salary_uses_pay_context_and_period(text, expected):
    result = extract_requirements(text)
    assert (result['salary_min'], result['salary_max']) == expected


def test_unknown_platform_degree_falls_back_only_to_jd_degree():
    result = extract_requirements('学历要求本科，专业不限。', job={'degree': '未注明'})
    assert result['degree_level'] == 4
    assert result['raw']['degree_unlimited'] is False


def test_explicitly_unrestricted_platform_degree_beats_jd_preference():
    result = extract_requirements('本科优先。', job={'degree': '无学历要求'})
    assert result['degree_level'] == 0
    assert result['raw']['degree_unlimited'] is True


def test_extract_requirements_degree_unlimited():
    result = extract_requirements('学历不限，经验不限，薪资 10-15K。')
    assert result['degree_level'] == 0
    assert result['exp_years'] == 0.0
    assert result['raw']['degree_unlimited'] is True


def test_extract_requirements_gates():
    result = extract_requirements('需持有会计资格证；能接受出差；不接受应届。')
    assert '需持证' in result['gates']
    assert '需出差' in result['gates']
    assert '不接受应届' in result['gates']


def test_extract_requirements_profile_skills_supplement():
    """简历里自造的技术词，只要 JD 提到也收进来。"""
    result = extract_requirements('熟悉自研框架 QuickFlow 与 Python。',
                                  {'skills': ['QuickFlow']})
    assert 'QuickFlow' in result['skills']
    assert 'Python' in result['skills']


def test_extract_requirements_empty_input():
    result = extract_requirements('')
    assert result['degree_level'] == 0
    assert result['exp_years'] is None
    assert result['salary_max'] == 0
    assert result['skills'] == []


# ---------------------------------------------------------------------------
# LLM 兜底：失败必须回退，不允许抛
# ---------------------------------------------------------------------------

def test_llm_failure_falls_back_to_rule(monkeypatch):
    """给了 run_dir 且关键项缺失 → 尝试 LLM；LLM 抛错时保留规则结果并标记失败。"""
    import llm.client as llm_client

    def _boom(*args, **kwargs):
        raise RuntimeError('模拟模型不可用')

    monkeypatch.setattr(llm_client, 'chat_json', _boom)

    result = extract_requirements('学历不限，经验不限，薪资面议。', run_dir='runs/fake')
    # 没抛异常，且规则结果仍在
    assert result['degree_level'] == 0
    assert result['exp_years'] == 0.0
    assert result['raw'].get('llm_fallback') == 'failed'


def test_no_llm_call_without_run_dir(monkeypatch):
    """没给 run_dir 时绝不调 LLM（纯规则路径）。"""
    import llm.client as llm_client

    calls = []

    def _spy(*args, **kwargs):
        calls.append(1)
        return {}

    monkeypatch.setattr(llm_client, 'chat_json', _spy)
    extract_requirements('学历不限，经验不限，薪资面议。', run_dir=None)
    assert calls == []


def test_llm_fill_only_missing_fields(monkeypatch):
    """LLM 只补缺失项，不覆盖规则已抽到的字段。"""
    import llm.client as llm_client

    monkeypatch.setattr(llm_client, 'chat_json',
                        lambda *a, **k: {'degree_level': 6, 'exp_years': 9,
                                         'salary_min': 99, 'salary_max': 120})
    # 学历与经验规则能抽到（本科 / 3年），薪资写"面议"=缺失 → 只有薪资可能被补
    result = extract_requirements('本科及以上，3年经验，薪资面议。', run_dir='runs/fake')
    assert result['degree_level'] == 4     # 规则结果不被 LLM 的 6 覆盖
    assert result['exp_years'] == 3.0      # 也不被 9 覆盖
    assert (result['salary_min'], result['salary_max']) == (99, 120)

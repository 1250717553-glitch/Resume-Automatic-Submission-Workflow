"""规则评分与分档的离线单测（不联网、不调 LLM）。

覆盖：学历/经验/薪资边界、技术栈锁死、tier 分档、score 单调性、输入不被修改。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))

from matcher.scoring import classify, score_job  # noqa: E402


# 一位"标准"候选人：硕士、4 年经验、期望北京 20-30K、后端技能齐全
PROFILE = {
    'name': '张三',
    'degree': '硕士',
    'experience_years': 4,
    'expected_salary': '20-30K',
    'expected_city': '北京',
    'skills': ['Python', 'MySQL', 'Redis', 'Django'],
}

# 一个完全匹配的后端岗位
GOOD_JOB = {
    'job_id': 'J1',
    'title': 'Python 后端开发',
    'company': '示例科技',
    'salary': '20-30K',
    'city': '北京',
    'degree': '本科',
    'experience': '3-5年',
    'skills': 'Python|MySQL|Redis|Django',
    'hr_active': '今日活跃',
    'detail_jd': '负责后端开发，要求本科及以上，3-5年经验，熟悉 Python/Django/MySQL/Redis。',
}


def _requirements(**overrides) -> dict:
    """构造一份 requirements，便于定点测试各维度。"""
    base = {
        'degree_level': 4,
        'exp_years': 3.0,
        'salary_min': 20,
        'salary_max': 30,
        'skills': ['Python', 'MySQL', 'Redis', 'Django'],
        'gates': [],
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# 基本行为
# ---------------------------------------------------------------------------

def test_good_job_is_qualified_and_high_score():
    result = score_job(GOOD_JOB, PROFILE)
    assert result['category'] == 'qualified'
    assert 90 <= result['score'] <= 100
    assert classify(result['score'], result['category']) == 'tier1'
    # 返回的是副本，原 job 不被污染
    assert 'score' not in GOOD_JOB


def test_input_job_not_mutated():
    snapshot = dict(GOOD_JOB)
    score_job(GOOD_JOB, PROFILE)
    assert GOOD_JOB == snapshot


def test_score_within_0_100():
    for salary in ('面议', '1-2K', '200-300K', '20-30K'):
        job = dict(GOOD_JOB, salary=salary)
        assert 0 <= score_job(job, PROFILE)['score'] <= 100


# ---------------------------------------------------------------------------
# 学历边界
# ---------------------------------------------------------------------------

def test_degree_unlimited_full_mark():
    result = score_job(dict(GOOD_JOB, degree='不限'), PROFILE)
    assert any('学历不限' in r for r in result['reasons'])
    assert result['category'] == 'qualified'


def test_degree_too_high_cannot_apply():
    """岗位要博士（6），简历硕士（5）→ 学历硬性不达标。"""
    result = score_job(dict(GOOD_JOB, degree='博士'), PROFILE)
    assert result['category'] == 'cannot_apply'
    assert classify(result['score'], result['category']) == 'tier4'


def test_degree_exact_boundary_ok():
    """岗位要硕士，简历硕士 → 恰好达标。"""
    result = score_job(dict(GOOD_JOB, degree='硕士'), PROFILE)
    assert result['category'] == 'qualified'


# ---------------------------------------------------------------------------
# 经验边界
# ---------------------------------------------------------------------------

def test_experience_parsing_ignores_unrelated_large_year_number():
    from matcher.requirements import parse_exp_years
    assert parse_exp_years('岗位编号8年，要求3-5年') == 3
    assert parse_exp_years('岗位要求8年及以上') == 8
    assert parse_exp_years('2024年入职') is None
    assert parse_exp_years('3年以上相关经验') == 3
    assert parse_exp_years('2024届毕业生') is None


def test_experience_gap_3_years_cannot_apply():
    """要求最低 8 年，简历 4 年 → 差 4 年（≥3）→ 不可投递。"""
    result = score_job(GOOD_JOB, PROFILE, _requirements(exp_years=8.0))
    assert result['category'] == 'cannot_apply'
    assert any('经验差' in g for g in result['gaps'])


def test_explicit_zero_experience_uses_platform_gate_if_jd_is_unknown():
    profile = dict(PROFILE, experience_years=0, experience_years_known=True)
    result = score_job(GOOD_JOB, profile, _requirements(exp_years=None))
    assert result['category'] == 'cannot_apply'


def test_missing_profile_experience_does_not_count_as_zero_years():
    profile = dict(PROFILE, experience_years=0, experience_years_known=False)
    result = score_job(GOOD_JOB, profile, _requirements(exp_years=None))
    assert '简历未填工作年限，无法确认经验' in result['gaps']
    assert result['category'] != 'cannot_apply'


def test_legacy_zero_profile_defaults_to_unknown_experience():
    result = score_job(GOOD_JOB, dict(PROFILE, experience_years=0), _requirements(exp_years=None))
    assert '简历未填工作年限，无法确认经验' in result['gaps']


def test_experience_met_exactly():
    result = score_job(GOOD_JOB, PROFILE, _requirements(exp_years=4.0))
    assert result['category'] == 'qualified'
    assert any('经验符合' in r for r in result['reasons'])


def test_experience_unlimited_ok():
    result = score_job(GOOD_JOB, PROFILE, _requirements(exp_years=0.0))
    assert result['category'] == 'qualified'
    assert any('经验不限' in r or '应届' in r for r in result['reasons'])


def test_experience_gap_under_3_is_need_optimization():
    """差 2 年：不到硬门槛，但不足以 qualified → need_optimization。"""
    result = score_job(GOOD_JOB, PROFILE, _requirements(exp_years=6.0))
    assert result['category'] == 'need_optimization'
    assert result['score'] < 100


# ---------------------------------------------------------------------------
# 薪资边界
# ---------------------------------------------------------------------------

def test_salary_overlap_full_mark():
    result = score_job(GOOD_JOB, PROFILE, _requirements(salary_min=25, salary_max=35))
    assert any('薪资匹配' in r for r in result['reasons'])
    assert result['category'] == 'qualified'


def test_salary_thirteen_months_is_not_misparsed_as_yearly():
    from matcher.requirements import parse_salary
    assert parse_salary('1-1.4万·14薪') == (10, 14)


def test_salary_jd_experience_year_does_not_change_monthly_salary():
    from matcher.requirements import extract_requirements
    result = extract_requirements('岗位要求：3年以上经验，月薪1-1.4万')
    assert (result['salary_min'], result['salary_max']) == (10, 14)


def test_salary_missing_does_not_treat_jd_numbers_as_salary():
    from matcher.requirements import extract_requirements
    result = extract_requirements('岗位职责：负责水处理项目；编号2，人数5。')
    assert (result['salary_min'], result['salary_max']) == (0, 0)


def test_salary_negotiable_neutral():
    result = score_job(dict(GOOD_JOB, salary='面议'), PROFILE)
    assert any('面议' in r or '未知' in r for r in result['reasons'])
    # 面议不能让岗位凭空变成 cannot_apply（无薪资硬门槛）
    assert result['category'] in ('qualified', 'need_optimization')


def test_salary_gap_over_8k_cannot_apply():
    """期望 20-30K，岗位 5-8K → 差 12K（>8）→ 不可投递。"""
    result = score_job(dict(GOOD_JOB, salary='5-8K'), PROFILE)
    assert result['category'] == 'cannot_apply'
    assert any('薪资' in g for g in result['gaps'])


def test_salary_slightly_low_is_need_optimization():
    """期望下限 20K，岗位 16-18K → 差 2K，不触发硬门槛，扣分后需优化。"""
    result = score_job(dict(GOOD_JOB, salary='16-18K'), PROFILE)
    assert result['category'] == 'need_optimization'
    assert result['score'] < 100


# ---------------------------------------------------------------------------
# 技术栈锁死
# ---------------------------------------------------------------------------

def test_stack_mismatch_locks_category_and_caps_score():
    """简历是 Python 栈，岗位要 Java → 技术栈锁死，直接 cannot_apply 且分数封顶 75。"""
    job = {
        'job_id': 'J2',
        'salary': '20-30K',
        'city': '北京',
        'degree': '本科',
        'experience': '3-5年',
        'skills': 'Java|Spring Boot',
        'hr_active': '今日活跃',
        'detail_jd': 'Java 后端开发，熟悉 Spring Boot、MySQL。',
    }
    profile = dict(PROFILE, skills=['Python', 'Django'])
    result = score_job(job, profile)
    assert result['category'] == 'cannot_apply'
    assert result['score'] <= 75
    assert any('技术栈' in r for r in result['reasons'] + result['gaps'])


def test_empty_profile_stack_skips_lock():
    """简历未声明语言时不触发锁死（无法判断不误杀）。"""
    profile = dict(PROFILE, skills=['沟通', 'Excel'])
    job = dict(GOOD_JOB, skills='Java|Spring Boot', detail_jd='Java 后端，Spring Boot。')
    result = score_job(job, profile)
    assert result['category'] != 'cannot_apply' or '技术栈' not in ''.join(result['reasons'])


# ---------------------------------------------------------------------------
# tier 分档
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('score,category,expected', [
    (100, 'qualified', 'tier1'),
    (80, 'qualified', 'tier1'),
    (79, 'qualified', 'tier2'),
    (60, 'need_optimization', 'tier2'),
    (59, 'need_optimization', 'tier3'),
    (0, 'need_optimization', 'tier3'),
    (100, 'cannot_apply', 'tier4'),
])
def test_classify_boundaries(score, category, expected):
    assert classify(score, category) == expected


# ---------------------------------------------------------------------------
# 单调性
# ---------------------------------------------------------------------------

def test_score_monotonic_in_skill_hits():
    """技能命中数增加，分数不应下降。"""
    required_sets = [
        ['Java', 'Excel', 'SQL', 'Tableau'],   # 0 命中
        ['Python', 'Excel', 'SQL', 'Tableau'],  # 1 命中
        ['Python', 'MySQL', 'Excel', 'SQL'],    # 2 命中
        ['Python', 'MySQL', 'Redis', 'Django'],  # 4 命中
    ]
    scores = [score_job(GOOD_JOB, PROFILE, _requirements(skills=req))['score']
              for req in required_sets]
    assert scores == sorted(scores), scores


def test_province_expectation_matches_city_in_province():
    from matcher.scoring import _location_factor
    assert _location_factor({'city': '南京'}, {'expected_city': '江苏'})[0] == 1.0
    assert _location_factor({'city': '苏州'}, {'expected_city': '江苏'})[0] == 1.0
    assert _location_factor({'city': '上海'}, {'expected_city': '江苏'})[0] == 0.0


def test_score_monotonic_in_salary_fit():
    """薪资越贴合期望，分数不应下降。"""
    tight = score_job(GOOD_JOB, PROFILE, _requirements(salary_min=20, salary_max=30))['score']
    far = score_job(GOOD_JOB, PROFILE, _requirements(salary_min=10, salary_max=14))['score']
    assert tight >= far

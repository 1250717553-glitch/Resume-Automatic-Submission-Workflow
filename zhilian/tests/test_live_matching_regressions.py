# -*- coding: utf-8 -*-
"""真实抓取数据暴露的匹配回归：结构化字段优先、县级市、JD 噪声。

这些用例的数据形状取自 job_data/2026-12-01_18-24-37_130439.csv：
JD 正文里混着列表序号（"2.3年以上"）、作息时间（"8.30-20.30"），
而平台字段（experience/salary/degree）是干净的——所以以结构化字段为准。
"""
import pytest

from matcher.requirements import extract_requirements, parse_exp_years
from matcher.scoring import _location_factor


def _job(**kw):
    base = {
        'title': '废水处理工程师', 'company': '示例环保', 'city': '南京',
        'district': '江宁区', 'degree': '本科', 'experience': '3-5年',
        'salary': '1-1.4万·14薪', 'detail_jd': '',
    }
    base.update(kw)
    return base


def test_structured_fields_win_over_dirty_jd():
    jd = '岗位职责：2.3年以上水处理经验，上班8.30-20.30，薪资面议。'
    req = extract_requirements(jd, {'skills': ['office']}, job=_job())
    assert req['degree_level'] > 0
    assert req['exp_years'] == 3.0          # 平台 3-5年，不是 JD 的 2.3
    assert (req['salary_min'], req['salary_max']) == (10, 14)  # 不是 8.30-20.30
    assert req['raw']['source'] == 'job+rule'


def test_job_without_detail_jd_still_gets_requirements():
    req = extract_requirements('', {}, job=_job(experience='5-10年'))
    assert req['exp_years'] == 5.0
    assert (req['salary_min'], req['salary_max']) == (10, 14)
    assert req['degree_level'] > 0


def test_missing_structured_salary_does_not_borrow_jd_numbers():
    req = extract_requirements('负责废水站运维，8.30-20.30 两班倒。', {},
                               job=_job(salary=''))
    assert (req['salary_min'], req['salary_max']) == (0, 0)


def test_experience_unlimited_and_platform_values():
    assert parse_exp_years('不限') == 0.0
    assert parse_exp_years('经验不限') == 0.0
    assert parse_exp_years('1年以下') == 0.0
    assert parse_exp_years('3年以上相关经验') == 3.0
    assert parse_exp_years('2、8年及以上') == 8.0


@pytest.mark.parametrize('city,district,expected_city', [
    ('南京', '江宁区', '江苏'),
    ('苏州', '工业园区', '江苏'),
    ('张家港', '', '江苏'),      # 县级市直接出现在 city
    ('苏州', '昆山', '江苏'),    # 县级市出现在 district
    ('昆山', '昆山', '江苏省'),
])
def test_jiangsu_province_matches_prefecture_and_county(city, district, expected_city):
    factor, reason = _location_factor({'city': city, 'district': district},
                                      {'expected_city': expected_city})
    assert factor == 1.0, reason


def test_city_outside_province_still_rejected():
    factor, reason = _location_factor({'city': '杭州', 'district': '西湖区'},
                                      {'expected_city': '江苏'})
    assert factor == 0.0, reason
    # "苏州工业园区"这类复合名也要能命中
    assert _location_factor({'city': '苏州工业园区', 'district': ''},
                            {'expected_city': '江苏'})[0] == 1.0


def test_county_preference_does_not_match_other_counties_in_same_city():
    profile = {'expected_city': '昆山市'}
    assert _location_factor({'city': '苏州', 'district': '张家港市'}, profile)[0] == 0.0
    assert _location_factor({'city': '苏州', 'district': '昆山市'}, profile)[0] == 1.0
    assert _location_factor({'city': '昆山市'}, {'expected_city': '苏州'})[0] == 1.0


def test_multiple_and_nationwide_location_preferences():
    job = {'city': '张家港', 'district': ''}
    assert _location_factor(job, {'expected_city': '南京、苏州'})[0] == 1.0
    assert _location_factor(job, {'expected_city': '南京，杭州'})[0] == 0.0
    assert _location_factor(job, {'expected_city': '全国'})[0] == 1.0


@pytest.mark.parametrize('preference', ['江苏省苏州市', '南京/苏州'])
def test_location_accepts_legacy_composite_preferences(preference):
    assert _location_factor({'city': '苏州'}, {'expected_city': preference})[0] == 1.0

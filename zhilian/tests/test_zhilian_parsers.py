"""智联站点契约的离线验收测试（不联网、不 import DrissionPage）。

这个文件是 task-2 的**契约验收**：只断言 INTERFACES 第 4 节承诺过的函数名与行为，
所以它刻意不依赖任何真实抓取产物 —— 全部输入来自 ``tests/fixtures/`` 下手写的样本。

跑法::

    python -m pytest tests/test_zhilian_parsers.py -q

约定：本文件里所有 ``assert`` 失败都代表**契约被破坏**，不是夹具写错了。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
# crawler / data_loader 以 ``scripts`` 为 sys.path[0] 运行（见 INTERFACES 全局约定），
# 这里两种导入路径都挂上，顺便把「两种路径都能 import」本身变成一条断言。
for _entry in (str(ROOT / "scripts"), str(ROOT)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from zhilian.parsers import (  # noqa: E402
    JOB_FIELDS,
    dedupe_key,
    detail_to_job_fields,
    extract_embedded_json,
    extract_job_id,
    normalize_link,
    normalize_salary,
    parse_detail_dom,
    parse_detail_json,
    parse_job_detail,
    parse_job_list,
    parse_list_dom,
    parse_list_json,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"
LIST_HTML = (FIXTURES / "zhilian_list_sample.html").read_text(encoding="utf-8")
DETAIL_HTML = (FIXTURES / "zhilian_detail_sample.html").read_text(encoding="utf-8")

JOB_IDS = (
    "CC281784280J40109517108",
    "CC100000001J10000000001",
    "CC200000002J20000000002",
    "CC300000003J30000000003",
)

#: INTERFACES 第 4 节：CSV 固定列顺序，逐字核对，不允许增删或换序。
EXPECTED_FIELDS = (
    "job_id",
    "title",
    "company",
    "company_url",
    "salary",
    "city",
    "district",
    "degree",
    "experience",
    "job_type",
    "scale",
    "industry",
    "skills",
    "welfare",
    "hr_name",
    "hr_title",
    "hr_active",
    "link",
    "detail_jd",
    "company_info",
    "source_keyword",
    "crawled_at",
)


# ---------------------------------------------------------------------------
# 契约：字段表与导入路径
# ---------------------------------------------------------------------------
def test_job_fields_match_interface():
    assert tuple(JOB_FIELDS) == EXPECTED_FIELDS
    assert len(JOB_FIELDS) == 22


def test_importable_through_both_package_paths():
    """crawler 用 ``zhilian.parsers``，测试/脚本用 ``scripts.zhilian.parsers``。"""
    import scripts.zhilian.parsers as via_root  # noqa: PLC0415

    assert tuple(via_root.JOB_FIELDS) == EXPECTED_FIELDS
    assert via_root.parse_list_json is not None


def test_parsers_never_touch_the_network():
    source = (ROOT / "scripts" / "zhilian" / "parsers.py").read_text(encoding="utf-8")
    for forbidden in ("urllib.request", "urlopen", "socket", "requests.", "httpx", "aiohttp"):
        assert forbidden not in source, forbidden


# ---------------------------------------------------------------------------
# 列表：内嵌 JSON 通路
# ---------------------------------------------------------------------------
def test_extract_embedded_json_from_fixture():
    payload = extract_embedded_json(LIST_HTML)
    assert isinstance(payload, dict)
    assert "sou" in payload


def test_parse_list_json_from_embedded_json():
    payload = extract_embedded_json(LIST_HTML)
    jobs = parse_list_json(payload)
    assert len(jobs) >= 3
    assert len(jobs) == 4

    first = next(j for j in jobs if j["job_id"] == JOB_IDS[0])
    assert first["title"] == "Python后端开发工程师"
    assert first["company"] == "万才科技(杭州)有限公司"
    assert first["salary"] == "8000-15000元·13薪"
    assert first["city"] == "杭州"
    assert first["district"] == "西湖区"
    assert first["experience"] == "1-3年"
    assert first["degree"] == "大专"
    assert first["link"].startswith("https://jobs.zhaopin.com/")
    assert "utm_source" not in first["link"]


def test_parse_list_json_accepts_fe_api_payload():
    """crawler 可能直接拿到 ``/c/i/jobs/...`` 的接口回包，也要能解析。"""
    payload = {
        "code": 200,
        "data": {
            "results": [
                {
                    "number": "CC900000009J90000000009",
                    "positionName": "运维工程师",
                    "companyName": "示例运维有限公司",
                    "salary60": "10-15K",
                    "positionWorkCity": "成都",
                    "cityDistrict": "武侯区",
                    "education": "本科",
                    "positionWorkingExp": "3-5年",
                    "positionUrl": "https://jobs.zhaopin.com/CC900000009J90000000009.htm",
                    "skillLabel": ["Linux", "Kubernetes"],
                    "welfareLabel": ["五险一金"],
                    "staff": {"staffName": "王先生", "hrJob": "招聘专员", "lastOnlineTimeText": "刚刚活跃"},
                }
            ]
        },
    }
    jobs = parse_list_json(payload)
    assert len(jobs) == 1
    job = jobs[0]
    assert job["job_id"] == "CC900000009J90000000009"
    assert job["title"] == "运维工程师"
    assert job["salary"] == "10-15K"
    assert job["city"] == "成都"
    assert job["district"] == "武侯区"
    assert job["skills"] == "Linux|Kubernetes"
    assert job["hr_name"] == "王先生"
    assert job["hr_title"] == "招聘专员"


# ---------------------------------------------------------------------------
# 列表：DOM 通路
# ---------------------------------------------------------------------------
def test_parse_list_dom_from_fixture():
    jobs = parse_list_dom(LIST_HTML)
    assert len(jobs) >= 3
    assert {j["job_id"] for j in jobs} == set(JOB_IDS)

    by_id = {j["job_id"]: j for j in jobs}
    second = by_id[JOB_IDS[1]]
    assert second["title"] == "数据分析工程师"
    assert second["salary"] == "15K-25K"
    assert second["city"] == "北京"
    assert second["district"] == "石景山"
    assert second["degree"] == "本科"
    # 改版类名（.job-item）的卡片也要被收进来
    third = by_id[JOB_IDS[2]]
    assert third["title"] == "Java开发工程师"
    assert third["salary"] == ""  # 智联脱敏薪资不当作薪资
    # 只有 data-jobid 的裸卡片：至少 id 与 link 要在
    fourth = by_id[JOB_IDS[3]]
    assert fourth["title"] == "测试工程师"
    assert fourth["link"]


def test_parse_job_list_returns_full_field_shape():
    for job in parse_job_list(LIST_HTML):
        assert set(job) == set(JOB_FIELDS)
        for key, value in job.items():
            assert isinstance(value, str), (key, value)


# ---------------------------------------------------------------------------
# 详情
# ---------------------------------------------------------------------------
def test_parse_job_detail_from_html():
    detail = parse_job_detail(DETAIL_HTML)
    assert detail["title"] == "Python后端开发工程师"
    assert detail["company"] == "万才科技(杭州)有限公司"
    assert detail["salary"] == "8000-15000元·13薪"
    assert detail["city"] == "杭州"
    assert detail["district"] == "西湖区"
    assert detail["degree"] == "大专"
    assert detail["experience"] == "1-3年"
    assert detail["hr_name"] == "林女士"
    assert detail["hr_title"] == "人事经理"
    # 智联的活跃态文案有多种（「在线」「今日回复50+次」「刚刚活跃」），
    # 契约只保证这里能拿到**非空的活跃描述**，具体措辞交给匹配阶段判。
    assert detail["hr_active"]
    assert detail["can_chat"] is True


def test_parse_job_detail_yields_detail_jd():
    detail = parse_job_detail(DETAIL_HTML)
    row = detail_to_job_fields(detail)
    assert row["detail_jd"], "detail_jd 不能为空"
    assert "岗位职责" in row["detail_jd"]
    assert "任职要求" in row["detail_jd"]
    # jd / requirement 已切开，便于匹配阶段分别打分
    assert detail["jd"] and "任职要求" not in detail["jd"]
    assert detail["requirement"] and "任职要求" in detail["requirement"]


def test_parse_detail_dom_from_fixture():
    """DOM 通路必须能独立拿到 jd（夹具里刻意保留了 .describtion__detail-content）。

    这里先剥掉内嵌 JSON，强制解析器走 DOM 分支 —— 否则它优先吃 JSON，
    测到的就不是选择器组了。
    """
    dom_only = re.sub(r"(?is)<script\b.*?</script>", "", DETAIL_HTML)
    assert '"detailedPosition"' not in dom_only
    detail = parse_detail_dom(dom_only)
    row = detail_to_job_fields(detail)
    assert row["detail_jd"]
    assert "岗位职责" in row["detail_jd"]
    assert detail["apply_button"] == "立即申请"
    # 夹具里公司链接写的是 http（智联老页面常见），normalize_link 只做去 tracking /
    # 去尾斜杠 / 小写 host，不擅自改协议 —— 所以这里只断言主机与路径。
    assert detail["company_url"].endswith("company.zhaopin.com/CZ281784280.htm")
    assert "?" not in detail["company_url"]
    assert "utm_source" not in detail["link"]


def test_parse_detail_json_from_embedded_payload():
    payload = extract_embedded_json(DETAIL_HTML)
    detail = parse_detail_json(payload)
    assert detail["title"] == "Python后端开发工程师"
    assert detail["job_id"] == JOB_IDS[0]
    assert detail["company_info"]
    assert detail["can_chat"] is True
    assert detail["applied"] is False


# ---------------------------------------------------------------------------
# 归一化
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "raw",
    [
        "https://jobs.zhaopin.com/CC281784280J40109517108.htm?utm_source=sou&spm=abc.def",
        "https://jobs.zhaopin.com/CC281784280J40109517108.htm?utm_campaign=x&at=1&rt=2",
        "https://jobs.zhaopin.com/CC281784280J40109517108.htm/",
        "https://JOBS.zhaopin.com/CC281784280J40109517108.htm#frag",
    ],
)
def test_normalize_link_strips_tracking(raw):
    assert normalize_link(raw) == "https://jobs.zhaopin.com/CC281784280J40109517108.htm"


def test_normalize_link_keeps_meaningful_query():
    url = "https://sou.zhaopin.com/?jl=653&kw=python&p=2"
    assert normalize_link(url) == url


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://jobs.zhaopin.com/CC281784280J40109517108.htm", "CC281784280J40109517108"),
        ("https://www.zhaopin.com/jobdetail/CC100000001J10000000001.htm?x=1", "CC100000001J10000000001"),
        ("CC300000003J30000000003", "CC300000003J30000000003"),
        ("https://sou.zhaopin.com/?kw=python", ""),
        ("", ""),
    ],
)
def test_extract_job_id(raw, expected):
    assert extract_job_id(raw) == expected


def test_extract_job_id_from_html():
    assert extract_job_id("", LIST_HTML) in JOB_IDS


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("15-25K", "15-25K"),
        ("15-25K·13薪", "15-25K·13薪"),
        ("8000-15000元·13薪", "8000-15000元·13薪"),
        ("面议", "面议"),
        ("**-**元", ""),
        ("", ""),
        (None, ""),
    ],
)
def test_normalize_salary(raw, expected):
    assert normalize_salary(raw) == expected


def test_dedupe_key_prefers_job_id_then_link():
    a = {"job_id": JOB_IDS[0], "link": "https://jobs.zhaopin.com/a.htm", "title": "A", "company": "X"}
    b = {"job_id": JOB_IDS[0], "link": "https://jobs.zhaopin.com/b.htm?utm_source=z", "title": "B", "company": "Y"}
    assert dedupe_key(a) == dedupe_key(b)

    c = {"job_id": "", "link": "https://jobs.zhaopin.com/c.htm?utm_source=1", "title": "C", "company": "Z"}
    d = {"job_id": "", "link": "https://jobs.zhaopin.com/c.htm", "title": "C2", "company": "Z2"}
    assert dedupe_key(c) == dedupe_key(d)

    assert dedupe_key({"job_id": "", "link": "", "title": "", "company": ""}) == ""


def test_dedupe_key_survives_list_fixture():
    jobs = parse_job_list(LIST_HTML)
    keys = [dedupe_key(job) for job in jobs]
    assert all(keys)
    assert len(set(keys)) == len(keys)


# ---------------------------------------------------------------------------
# 未知结构：一律返回空，不抛异常
# ---------------------------------------------------------------------------
def test_unknown_structure_returns_empty():
    assert parse_job_list("<html><body><p>暂未找到符合你要求的职位</p></body></html>") == []
    assert parse_job_list("") == []
    assert parse_job_list(None) == []
    assert parse_job_list(12345) == []
    assert parse_list_json(None) == []
    assert parse_list_json({"code": 500, "message": "boom"}) == []
    assert parse_list_dom("<html></html>") == []
    assert parse_job_detail("<html><body>hello</body></html>") == {}
    assert parse_detail_dom("") == {}
    assert parse_detail_json({"unrelated": 1}) == {}
    assert extract_embedded_json("<html><body>no json</body></html>") is None


def test_malformed_html_does_not_raise():
    broken = "<div class='joblist-box'><div class='joblist-box__item'><a href="
    assert parse_job_list(broken) == []

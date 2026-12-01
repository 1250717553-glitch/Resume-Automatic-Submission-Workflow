# -*- coding: utf-8 -*-
"""``scripts/zhilian/parsers.py`` 的离线单元测试。

全部基于 ``tests/fixtures/`` 下手写的**示例夹具**（非真实抓取），不联网、不登录。

覆盖点：
* 列表页：内嵌 JSON 通路 / 纯 DOM 通路 / 多代类名并集 / 字段齐全 / 缺字段为空串；
* 链接与 job_id：tracking 参数剥离、协议补全、相对链接、尾斜杠、移动版域名归一；
* 详情页：JD 与「任职要求」按小标题切分、投递按钮文案、可沟通判定、上传入口、
  「已投递」未知时返回 None 而不是 False；
* 内嵌 JSON：``__NEXT_DATA__`` 与 ``window.__INITIAL_STATE__`` 都能抽；
* 健壮性：未知结构 / 空输入 / None / 鸭子类型 DOM 对象一律返回空值，绝不抛异常；
* 契约：``JOB_FIELDS`` 与 ``docs/INTERFACES.md`` 第 4 节逐字一致；
  ``selectors`` 每个字段都是 ``tuple[str, ...]`` 且有中文 ``DESCRIBE``；
  ``parsers.py`` 源码里不出现任何网络库。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.zhilian import selectors as S  # noqa: E402
from scripts.zhilian.city_codes import (  # noqa: E402
    CITY_CODES,
    CITY_CODES_PENDING,
    city_url_name,
    has_verified_code,
    is_known_city,
    normalize_city,
)
from scripts.zhilian.parsers import (  # noqa: E402
    DETAIL_FIELDS,
    JOB_FIELDS,
    dedupe_key,
    detail_to_job_fields,
    extract_embedded_json,
    extract_job_id,
    merge_detail_into_job,
    normalize_degree,
    normalize_experience,
    normalize_link,
    normalize_salary,
    parse_job_detail,
    parse_job_list,
    split_jd,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"
LIST_HTML = (FIXTURES / "zhilian_list_sample.html").read_text(encoding="utf-8")
DETAIL_HTML = (FIXTURES / "zhilian_detail_sample.html").read_text(encoding="utf-8")

_SCRIPT_RE = re.compile(r"(?is)<script\b.*?</script>")

LIST_DOM_ONLY = _SCRIPT_RE.sub("", LIST_HTML)
DETAIL_DOM_ONLY = _SCRIPT_RE.sub("", DETAIL_HTML)

#: 夹具里 4 张卡片的 job_id（自造，但符合智联真实格式）
JOB_IDS = (
    "CC281784280J40109517108",
    "CC100000001J10000000001",
    "CC200000002J20000000002",
    "CC300000003J30000000003",
)


# ---------------------------------------------------------------------------
# 契约
# ---------------------------------------------------------------------------
def test_job_fields_match_interfaces_doc():
    """JOB_FIELDS 必须与 INTERFACES 第 4 节逐字一致（CSV 列顺序即契约）。"""
    assert JOB_FIELDS == (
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


def test_selectors_are_tuples_of_str_with_describe():
    groups = S.all_groups()
    # DELIVERY 是 2026-12-01 应 delivery 要求新增的第四组（投递/沟通动作元素）。
    assert set(groups) == {"LOGIN", "LIST", "DETAIL", "DELIVERY"}
    for group_name, group in groups.items():
        assert group, "%s 不能为空" % group_name
        for field, value in group.items():
            assert isinstance(value, tuple), "%s.%s 必须是 tuple" % (group_name, field)
            assert value, "%s.%s 不能为空 tuple" % (group_name, field)
            for selector in value:
                assert isinstance(selector, str) and selector.strip()
            key = "%s.%s" % (group_name, field)
            assert key in S.DESCRIBE, "DESCRIBE 缺少 %s" % key
            assert S.DESCRIBE[key].strip()


def test_selector_prefix_parsing():
    assert S.split_selector("css:.a")[0] == "css"
    assert S.split_selector("xpath://div")[0] == "xpath"
    assert S.split_selector("立即申请") == ("text", "立即申请")
    assert S.split_selector("")[0] == "text"


def test_parsers_have_no_network_imports():
    """parsers.py 是纯函数模块，源码里不允许出现网络库。"""
    source = (ROOT / "scripts" / "zhilian" / "parsers.py").read_text(encoding="utf-8")
    for banned in ("urllib.request", "urlopen", "socket", "requests", "httpx", "aiohttp"):
        assert banned not in source, "parsers.py 不应出现 %s" % banned


# ---------------------------------------------------------------------------
# 列表页：内嵌 JSON 通路
# ---------------------------------------------------------------------------
def test_list_from_embedded_json():
    jobs = parse_job_list(LIST_HTML)
    assert len(jobs) == 4, "应解析出 4 条（夹具里就是 4 张卡片）"

    by_id = {job["job_id"]: job for job in jobs}
    assert set(by_id) == set(JOB_IDS)

    job = by_id["CC281784280J40109517108"]
    assert job["title"] == "Python后端开发工程师"
    assert job["company"] == "万才科技(杭州)有限公司"
    assert job["salary"] == "8000-15000元·13薪"
    assert job["city"] == "杭州"
    assert job["district"] == "西湖区"
    assert job["degree"] == "大专"
    assert job["experience"] == "1-3年"
    assert job["job_type"] == "全职"
    assert job["skills"] == "Python|Django"
    assert job["welfare"] == "五险一金|年终奖"
    assert job["link"] == "https://jobs.zhaopin.com/CC281784280J40109517108.htm"
    # 每条记录都必须带齐 CSV 全部列（未知字段是空串，不是 None、不是缺键）
    assert set(job) == set(JOB_FIELDS)
    for value in job.values():
        assert isinstance(value, str)


def test_list_json_masked_salary_and_normalization():
    jobs = parse_job_list(LIST_HTML)
    by_id = {job["job_id"]: job for job in jobs}
    # 智联脱敏薪资「**-**元」→ 空串（表示未知，不能当 0）
    assert by_id["CC200000002J20000000002"]["salary"] == ""
    assert by_id["CC200000002J20000000002"]["experience"] == "不限"
    assert by_id["CC100000001J10000000001"]["salary"] == "15K-25K"
    # 缺公司名的条目返回空串
    assert by_id["CC300000003J30000000003"]["company"] == ""


# ---------------------------------------------------------------------------
# 列表页：纯 DOM 通路（去掉 <script>，只剩卡片）
# ---------------------------------------------------------------------------
def test_list_from_dom_only():
    # 判据用 JSON 里独有的键名，而不是全局变量名：夹具注释里提到过
    # window.__INITIAL_STATE__ 这个词，拿它当判据会误报。
    assert '"jobList"' not in LIST_DOM_ONLY
    jobs = parse_job_list(LIST_DOM_ONLY)
    assert len(jobs) == 4, "多代类名（.joblist-box__item / .job-item / div[data-jobid]）应并集收集"

    by_id = {job["job_id"]: job for job in jobs}
    assert set(by_id) == set(JOB_IDS)

    job = by_id["CC281784280J40109517108"]
    assert job["title"] == "Python后端开发工程师"
    assert job["company"] == "万才科技(杭州)有限公司"
    assert job["salary"] == "8000-15000元·13薪"
    assert job["city"] == "杭州"
    assert job["district"] == "西湖区"
    assert job["experience"] == "1-3年"
    assert job["degree"] == "大专"
    assert job["welfare"] == "五险一金|年终奖"


def test_list_dom_fallback_classes():
    """改版类名（.job-item）与裸 data-jobid 卡片也要能解析。"""
    jobs = parse_job_list(LIST_DOM_ONLY)
    by_id = {job["job_id"]: job for job in jobs}

    revised = by_id["CC200000002J20000000002"]
    assert revised["title"] == "Java开发工程师"
    assert revised["company"] == "示例软件有限公司"
    assert revised["salary"] == ""          # **-**元 → 空串
    assert revised["city"] == "上海"
    assert revised["district"] == "浦东新区"
    assert revised["degree"] == "硕士"

    bare = by_id["CC300000003J30000000003"]
    assert bare["title"] == "测试工程师"
    assert bare["company"] == ""
    assert bare["salary"] == ""
    assert bare["city"] == "深圳"
    assert bare["district"] == "南山区"


def test_list_links_are_normalized():
    for jobs in (parse_job_list(LIST_HTML), parse_job_list(LIST_DOM_ONLY)):
        assert jobs
        for job in jobs:
            link = job["link"]
            assert link.startswith("https://"), link
            assert "utm_" not in link, link
            assert "spm=" not in link, link
            assert not link.endswith("/"), link
            assert "#" not in link, link


def test_list_relative_link_uses_base_url():
    inline = (
        '<div class="joblist-box"><div class="joblist-box__item">'
        '<a class="joblist-box__item__title" href="/jobdetail/CC999999999J99999999999.htm">'
        "前端工程师</a></div></div>"
    )
    jobs = parse_job_list(inline, base_url="https://www.zhaopin.com/sou/")
    assert len(jobs) == 1
    assert jobs[0]["link"] == "https://www.zhaopin.com/jobdetail/CC999999999J99999999999.htm"
    assert jobs[0]["job_id"] == "CC999999999J99999999999"
    assert jobs[0]["title"] == "前端工程师"


# ---------------------------------------------------------------------------
# 详情页
# ---------------------------------------------------------------------------
def test_detail_from_embedded_json():
    detail = parse_job_detail(DETAIL_HTML)
    assert detail, "详情夹具应能解析出内容"
    assert set(detail) == set(DETAIL_FIELDS)

    assert detail["title"] == "Python后端开发工程师"
    assert detail["job_id"] == "CC281784280J40109517108"
    assert detail["company"] == "万才科技(杭州)有限公司"
    assert detail["salary"] == "8000-15000元·13薪"
    assert detail["city"] == "杭州"
    assert detail["district"] == "西湖区"
    assert detail["degree"] == "大专"
    assert detail["experience"] == "1-3年"
    assert detail["scale"] == "20-99人"
    assert "产业互联网" in detail["industry"]

    # JD 按「任职要求」小标题切开
    assert "负责后端服务的设计与开发" in detail["jd"]
    assert "任职要求" not in detail["jd"]
    assert "任职要求" in detail["requirement"]
    assert "熟悉 Python / Django / MySQL" in detail["requirement"]

    assert detail["hr_name"] == "林女士"
    assert detail["hr_title"] == "人事经理"
    assert detail["hr_active"] == "今日回复50+次"
    assert detail["can_chat"] is True
    assert detail["applied"] is False
    assert detail["apply_type"] == "1"
    # 接口回包里没有按钮文案，解析器不许凭空编一个
    assert detail["apply_button"] == ""


def test_detail_from_dom_only():
    # 同上：判据用 JSON 里独有的键名，避免命中夹具注释中的词。
    assert '"detailedPosition"' not in DETAIL_DOM_ONLY
    detail = parse_job_detail(DETAIL_DOM_ONLY)
    assert detail

    assert detail["title"] == "Python后端开发工程师"
    assert detail["job_id"] == "CC281784280J40109517108"
    assert detail["company"] == "万才科技(杭州)有限公司"
    assert detail["salary"] == "8000-15000元·13薪"
    assert detail["city"] == "杭州"
    assert detail["district"] == "西湖区"
    assert detail["degree"] == "大专"
    assert detail["experience"] == "1-3年"

    assert "负责后端服务的设计与开发" in detail["jd"]
    assert "任职要求" in detail["requirement"]

    # 投递按钮文案（一键投递路径）
    assert detail["apply_button"] == "立即申请"
    # 存在 IM 输入框 → 可沟通
    assert detail["can_chat"] is True
    assert detail["hr_name"] == "林女士"
    assert detail["hr_title"] == "人事经理"
    assert detail["hr_active"] == "在线"
    # 有 input[type=file] → 有上传简历入口
    assert detail["upload_entry"] == "yes"
    # 页面上没有「已投递」标记 → 未知（None），不是 False
    assert detail["applied"] is None
    # canonical 链接的 tracking 参数被剥掉
    assert detail["link"] == "https://www.zhaopin.com/jobdetail/CC281784280J40109517108.htm"


def test_detail_to_job_fields_and_merge():
    detail = parse_job_detail(DETAIL_HTML)
    row = detail_to_job_fields(detail)
    assert row["job_id"] == "CC281784280J40109517108"
    assert "任职要求" in row["detail_jd"]
    assert "负责后端服务" in row["detail_jd"]

    # 列表已有值不被详情覆盖，空值才补
    listed = {field: "" for field in JOB_FIELDS}
    listed["title"] = "列表里的标题"
    listed["city"] = ""
    merged = merge_detail_into_job(listed, detail)
    assert merged["title"] == "列表里的标题"
    assert merged["city"] == "杭州"
    assert merged["hr_name"] == "林女士"


# ---------------------------------------------------------------------------
# 内嵌 JSON
# ---------------------------------------------------------------------------
def test_extract_embedded_json():
    next_data = extract_embedded_json(DETAIL_HTML)
    assert isinstance(next_data, dict)
    assert "props" in next_data

    initial_state = extract_embedded_json(LIST_HTML)
    assert isinstance(initial_state, dict)
    assert "sou" in initial_state

    assert extract_embedded_json("<html><body><p>没有 JSON</p></body></html>") is None
    assert extract_embedded_json("") is None
    assert extract_embedded_json(None) is None


def test_extract_embedded_json_tolerates_js_literals():
    markup = '<script>window.__INITIAL_STATE__ = {"a": undefined, "b": [1, 2,],};</script>'
    data = extract_embedded_json(markup)
    assert data == {"a": None, "b": [1, 2]}


# ---------------------------------------------------------------------------
# 归一化工具
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "raw,expected",
    [
        ("https://jobs.zhaopin.com/CC1J2.htm?utm_source=x&spm=y&at=abc#frag",
         "https://jobs.zhaopin.com/CC1J2.htm"),
        ("//m.zhaopin.com/jobdetail/X.htm/", "https://www.zhaopin.com/jobdetail/X.htm"),
        ("https://www.zhaopin.com/sou/?jl=653&kw=python&utm_medium=cpc",
         "https://www.zhaopin.com/sou?jl=653&kw=python"),
        ("", ""),
        (None, ""),
    ],
)
def test_normalize_link(raw, expected):
    assert normalize_link(raw) == expected


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://jobs.zhaopin.com/CC281784280J40109517108.htm", "CC281784280J40109517108"),
        ("https://jobs.zhaopin.com/CCL1282463400J40058899815.htm", "CCL1282463400J40058899815"),
        ("https://www.zhaopin.com/jobdetail/CC100000001J10000000001.htm?x=1",
         "CC100000001J10000000001"),
        ("https://sou.zhaopin.com/?jl=653&kw=python", ""),
        ("", ""),
        (None, ""),
    ],
)
def test_extract_job_id(url, expected):
    assert extract_job_id(url) == expected


def test_extract_job_id_from_html():
    assert extract_job_id("", LIST_HTML) == "CC281784280J40109517108"
    assert extract_job_id("", "<html>nothing</html>") == ""


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("15k-25k", "15K-25K"),
        ("8000-15000元·13薪", "8000-15000元·13薪"),
        ("1.5-2万", "1.5-2万"),
        ("**-**元", ""),
        ("面议", "面议"),
        ("", ""),
        (None, ""),
    ],
)
def test_normalize_salary(raw, expected):
    assert normalize_salary(raw) == expected


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("本科及以上", "本科"),
        ("大专", "大专"),
        ("专科", "大专"),
        ("硕士", "硕士"),
        ("学历不限", "不限"),
        ("", ""),
    ],
)
def test_normalize_degree(raw, expected):
    assert normalize_degree(raw) == expected


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("1~3年", "1-3年"),
        ("1-3年", "1-3年"),
        ("经验不限", "不限"),
        ("10年以上", "10年以上"),
        ("应届毕业生", "在校/应届"),
        ("", ""),
    ],
)
def test_normalize_experience(raw, expected):
    assert normalize_experience(raw) == expected


def test_split_jd():
    jd, req = split_jd("岗位职责：\n1. 写代码\n任职要求：\n1. 会写代码")
    assert jd == "岗位职责：\n1. 写代码"
    assert req == "任职要求：\n1. 会写代码"

    only_jd, empty_req = split_jd("岗位职责：\n1. 写代码")
    assert only_jd.startswith("岗位职责")
    assert empty_req == ""

    assert split_jd("") == ("", "")
    assert split_jd(None) == ("", "")


def test_dedupe_key():
    assert dedupe_key({"job_id": "CC1J2", "link": "https://x/y"}) == "id:CC1J2"
    assert (
        dedupe_key({"link": "https://jobs.zhaopin.com/A.htm?utm_source=1"})
        == "link:https://jobs.zhaopin.com/A.htm"
    )
    assert dedupe_key({"title": "T", "company": "C"}) == "meta:T|C"
    assert dedupe_key({}) == ""
    assert dedupe_key(None) == ""


# ---------------------------------------------------------------------------
# 城市编码
# ---------------------------------------------------------------------------
def test_city_codes():
    assert normalize_city("杭州") == "653"
    assert normalize_city("杭州市") == "653"
    assert normalize_city(" 上海 ") == "538"
    assert normalize_city("北京") == "530"
    assert normalize_city("全国") == "489"
    assert normalize_city("不限") == "489"
    assert normalize_city("653") == "653"
    assert normalize_city("jl653") == "653"

    # 编码待实测确认的城市返回空串，而不是编一个 3 位数
    assert normalize_city("合肥") == ""
    assert normalize_city("石家庄") == ""
    assert normalize_city("火星") == ""
    assert normalize_city("") == ""

    assert city_url_name("杭州") == "hangzhou"
    assert city_url_name("北京") == "beijing"
    assert city_url_name("火星") == "火星"

    verified = [name for name in CITY_CODES if name not in ("全国", "不限")]
    assert len(verified) >= 23, "至少要覆盖 23 个已核实的主要城市"
    assert len(CITY_CODES_PENDING) >= 30, "省会/主要城市应至少登记 30 个待补编码"

    assert has_verified_code("北京") is True
    assert has_verified_code("石家庄") is False
    assert is_known_city("石家庄") is True
    assert is_known_city("火星") is False


# ---------------------------------------------------------------------------
# 健壮性：任何输入都不许抛异常
# ---------------------------------------------------------------------------
def test_unknown_structure_returns_empty():
    bare = "<html><body><div class='x'>无关页面</div></body></html>"
    assert parse_job_list(bare) == []
    assert parse_job_detail(bare) == {}
    assert parse_job_list("") == []
    assert parse_job_list(None) == []
    assert parse_job_list(12345) == []
    assert parse_job_detail("") == {}
    assert parse_job_detail(None) == {}
    assert parse_job_detail("<html><body><h1>标题</h1></body></html>").get("title") == "标题"


def test_duck_typed_dom_object_is_tolerated():
    class FakePage:
        def ele(self, selector, **kwargs):
            return None

        def eles(self, selector, **kwargs):
            return []

    page = FakePage()
    assert parse_job_list(page) == []
    assert parse_job_detail(page) == {}


def test_malformed_html_does_not_raise():
    broken = "<div class='joblist-box'><div class='joblist-box__item'><a href="
    assert parse_job_list(broken) == []
    assert parse_job_detail(broken) == {}

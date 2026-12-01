"""真实站点快照回归。

夹具来自 2026-12-01 用真实 Edge 打开的搜索结果页与详情接口：
- 列表页把岗位挂在 ``window.__INITIAL_STATE__.positionList``（20 条/页），
  且页面正文先出现 JSON-LD（``@context``），按文档顺序取第一个 dict 会拿错；
- 详情接口放在 ``data.detailedPosition`` / ``data.detailedCompany``。

这两处都曾经让解析器返回空标题，因此单独锁定行为。
"""

import json
from pathlib import Path

from zhilian.parsers import (
    extract_embedded_json,
    parse_detail_json,
    parse_list_dom,
    parse_list_json,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _list_state() -> dict:
    return json.loads((FIXTURES / "zhilian_live_list.json").read_text(encoding="utf-8"))


def _detail_payload() -> dict:
    return json.loads((FIXTURES / "zhilian_live_detail.json").read_text(encoding="utf-8"))


def test_parse_list_json_reads_position_list():
    jobs = parse_list_json(_list_state())

    assert len(jobs) == 3
    assert jobs[0]["title"] == "数据分析岗"
    assert jobs[0]["company"] == "北京佳美惠邻超市管理有限公司"
    assert jobs[0]["salary"] == "1-2万"
    assert jobs[0]["city"] == "北京"
    assert jobs[0]["link"].endswith("CCL1480684160J40954257212.htm")


def test_embedded_json_prefers_initial_state_over_jsonld():
    state = _list_state()
    markup = (
        '<script type="application/ld+json">{"@context": "https://schema.org"}</script>'
        "<script>window.__INITIAL_STATE__ = "
        + json.dumps(state, ensure_ascii=False)
        + ";</script>"
    )

    payload = extract_embedded_json(markup)
    assert payload is not None
    assert "positionList" in payload

    jobs = parse_list_dom(markup)
    assert len(jobs) == 3
    assert jobs[0]["title"] == "数据分析岗"


def test_parse_detail_json_reads_detailed_position():
    detail = parse_detail_json(_detail_payload())

    assert detail["title"] == "数据分析岗"
    assert detail["company"] == "北京佳美惠邻超市管理有限公司"
    assert detail["salary"] == "1-2万"
    assert isinstance(detail["can_chat"], bool)
    assert detail["jd"]
    assert detail["experience"] == "3-5年"
# -*- coding: utf-8 -*-
"""``scripts/zhilian/selectors.py`` 的结构自检。

这个文件**不测业务**，只守三条结构性契约 —— 它们一旦破了，crawler / delivery
会在运行时静默拿到空列表，很难查：

1. **分组齐全**：``LOGIN`` / ``LIST`` / ``DETAIL`` / ``DELIVERY`` 四组都在，
   delivery 依赖的六个动作元素（``chat_button`` / ``online_resume`` /
   ``submit_button`` / ``sent_message`` / ``captcha_flag`` / ``file_input``）
   必须存在且各有 ≥1 条候选。
2. **没有死选择器**：每条候选都要能被 ``parsers`` 的选择器引擎真正解析
   （CSS 走 ``_parse_simple``，XPath 走那四个 ``_XP_*`` 正则，纯文本原样）。
   写错一个 ``:hover`` 或 ``div > a`` 就等价于这条候选永久落空。
3. **文档不脱节**：``DESCRIBE`` 与各组的键必须双向一一对应，不能有孤儿。

跑法::

    python -m pytest tests/test_selectors_groups.py -q
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for _entry in (str(ROOT / "scripts"), str(ROOT)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

# 注意：不能写 ``import selectors`` —— 标准库有同名模块（I/O 多路复用），
# 它会被 subprocess/asyncio 在启动时预先导入并缓存进 sys.modules，
# 于是拿到的是标准库那个，而不是我们的选择器模块。
from zhilian import parsers as P  # noqa: E402
from zhilian import selectors as S  # noqa: E402

#: delivery 明确要求的六个动作元素组
REQUIRED_DELIVERY = (
    "chat_button",
    "online_resume",
    "submit_button",
    "sent_message",
    "captcha_flag",
    "file_input",
)

ALL_GROUP_NAMES = ("LOGIN", "LIST", "DETAIL", "DELIVERY")


# ---------------------------------------------------------------------------
# 1. 分组齐全
# ---------------------------------------------------------------------------
def test_all_groups_registered():
    groups = S.all_groups()
    for name in ALL_GROUP_NAMES:
        assert name in groups, name
        assert isinstance(groups[name], dict)
    assert len(groups) == len(ALL_GROUP_NAMES)


@pytest.mark.parametrize("name", REQUIRED_DELIVERY)
def test_delivery_group_present_with_candidates(name):
    assert name in S.DELIVERY, name
    candidates = S.DELIVERY[name]
    assert isinstance(candidates, tuple)
    assert len(candidates) >= 1, name
    for candidate in candidates:
        assert isinstance(candidate, str) and candidate.strip()


@pytest.mark.parametrize("name", REQUIRED_DELIVERY)
def test_flat_aliases_match_group(name):
    """``from selectors import chat_button`` 与 ``selectors.DELIVERY[...]`` 必须同一份。"""
    flat = getattr(S, name)
    assert isinstance(flat, tuple)
    assert flat == S.DELIVERY[name]
    assert name in S.__all__


def test_chat_button_is_separate_from_chat_input():
    """delivery 要先「点开入口」再「填输入框」，两者不能是同一组。"""
    assert S.DELIVERY["chat_button"] != S.DETAIL["chat_input"]
    assert set(S.DELIVERY["chat_button"]).isdisjoint(S.DETAIL["chat_input"])


def test_submit_button_differs_from_apply_button():
    """apply_button 打开弹窗，submit_button 在弹窗里确认 —— 混用会重复提交。"""
    assert set(S.DELIVERY["submit_button"]).isdisjoint(S.DETAIL["apply_button"])


def test_login_captcha_group_kept_and_extended():
    """LOGIN.el_captcha 原有实测条目一条都不能少（只允许追加）。"""
    captcha = S.LOGIN["el_captcha"]
    for kept in (
        "css:#captcha",
        "css:script[src*='TEOCaptchaWidget']",
        "xpath://*[contains(text(),'Security Verification')]",
        "xpath://*[contains(text(),'正在验证连接安全性')]",
    ):
        assert kept in captcha, kept
    assert len(captcha) >= 11


# ---------------------------------------------------------------------------
# 2. 没有死选择器
# ---------------------------------------------------------------------------
def _every_selector():
    for group_name, group in S.all_groups().items():
        for key, candidates in group.items():
            for candidate in candidates:
                yield group_name, key, candidate


def test_no_duplicate_candidates_within_a_key():
    for group_name, group in S.all_groups().items():
        for key, candidates in group.items():
            assert len(candidates) == len(set(candidates)), "%s.%s 有重复候选" % (
                group_name,
                key,
            )


def test_keys_are_snake_case_ascii():
    """键名要能直接拼进 ``DESCRIBE`` 的 "GROUP.key" 里，也方便 grep。"""
    import re as _re

    pattern = _re.compile(r"^[a-z][a-z0-9_]*$")
    for group_name, group in S.all_groups().items():
        for key in group:
            assert pattern.match(key), "%s 的键名不规范：%r" % (group_name, key)


def test_same_key_may_repeat_across_groups_but_must_be_described():
    """``container`` 在 LIST 与 DETAIL 里都有，这是合法的 —— 命名空间是组名。

    真正要守的是：DESCRIBE 用 "GROUP.key" 作键，所以两组同名字段各有各的说明，
    不会互相覆盖。
    """
    assert "container" in S.LIST and "container" in S.DETAIL
    assert S.DESCRIBE["LIST.container"] != S.DESCRIBE["DETAIL.container"]


def test_every_selector_is_parseable():
    """逐条喂给真正的解析器：CSS 必须能被 _parse_simple 解析，XPath 必须命中四种形态之一。"""
    for group_name, key, candidate in _every_selector():
        kind, expr = S.split_selector(candidate)
        where = "%s.%s -> %r" % (group_name, key, candidate)
        assert expr, where
        if kind == "css":
            for simple in P._split_css(expr):
                assert P._parse_simple(simple) is not None, "CSS 无法解析：%s" % where
        elif kind == "xpath":
            assert _xpath_supported(expr), "XPath 不在支持的四种形态内：%s" % where
        else:
            assert not expr.lower().startswith(("css:", "xpath:")), where


def _xpath_supported(expr: str) -> bool:
    return any(
        pattern.match(expr)
        for pattern in (P._XP_TEXT, P._XP_ATTR_CONTAINS, P._XP_ATTR_EQ, P._XP_ATTR_HAS)
    )


def test_css_selectors_avoid_unsupported_syntax():
    """``>`` ``+`` ``~`` 伪类这些解析器都不支持，写了就是死选择器。

    检查前先把引号里的内容挖掉：``meta[property='og:url']`` 里的冒号是属性值，
    不是伪类。
    """
    quote_re = __import__("re").compile(r"'[^']*'|\"[^\"]*\"")
    for group_name, key, candidate in _every_selector():
        kind, expr = S.split_selector(candidate)
        if kind != "css":
            continue
        bare = quote_re.sub("''", expr)
        for bad in (">", "+", "~", "::", ":"):
            assert bad not in bare, "%s.%s 用了不支持的 CSS 语法 %r：%r" % (
                group_name,
                key,
                bad,
                candidate,
            )


# ---------------------------------------------------------------------------
# 3. 文档不脱节
# ---------------------------------------------------------------------------
def test_describe_covers_every_key():
    described = set(S.DESCRIBE)
    expected = {
        "%s.%s" % (group_name, key)
        for group_name, group in S.all_groups().items()
        for key in group
    }
    assert expected - described == set(), "缺少说明：%s" % sorted(expected - described)
    assert described - expected == set(), "多余的说明：%s" % sorted(described - expected)


def test_describe_entries_are_chinese_and_nonempty():
    for key, text in S.DESCRIBE.items():
        assert isinstance(text, str) and text.strip(), key
        assert len(text) >= 6, key


# ---------------------------------------------------------------------------
# 4. delivery 流程所需的最小语义
# ---------------------------------------------------------------------------
def test_captcha_flag_covers_both_known_shapes():
    flag = S.DELIVERY["captcha_flag"]
    assert "css:#captcha" in flag
    assert any("teocaptcha" in c for c in flag)
    assert any("iframe" in c for c in flag)


def test_file_input_candidates_point_at_input_elements():
    for candidate in S.DELIVERY["file_input"]:
        kind, expr = S.split_selector(candidate)
        assert kind == "css", candidate
        assert "input" in expr, candidate


def test_online_resume_offers_role_and_text_forms():
    """lead 要求「role/text 两种写法都放」：文字匹配可以是纯文本，也可以是 xpath 的 contains(text())。"""
    forms = S.DELIVERY["online_resume"]
    text_like = [
        c
        for c in forms
        if S.split_selector(c)[0] == "text" or "text()" in c
    ]
    assert text_like, "缺按可见文字匹配的写法"
    assert any("role=" in c for c in forms), "缺 role 语义写法"


def test_sent_message_and_chat_button_are_nonempty_groups():
    assert len(S.DELIVERY["sent_message"]) >= 2
    assert len(S.DELIVERY["chat_button"]) >= 2

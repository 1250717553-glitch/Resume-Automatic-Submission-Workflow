# -*- coding: utf-8 -*-
"""智联招聘页面 / 接口数据解析器 —— 纯函数，**不做任何网络请求**。

设计原则
--------
1. **只用标准库**：``re`` / ``html.parser`` / ``json`` / ``urllib.parse``。
   不依赖 lxml、bs4、DrissionPage（DrissionPage 对象只作为输入被"鸭子类型"接受）。
2. **永不抛异常**：解析失败一律返回空值（``[]`` / ``{}`` / ``""`` / ``None``）。
   调用方不需要 try/except。
3. **两种输入**：
   * ``str`` —— HTML 源码，走标准库 ``html.parser`` 建一棵极简 DOM 树；
   * DrissionPage 的 ``ChromiumPage`` / ``ChromiumElement`` —— 只要有
     ``.ele()`` 或 ``.eles()`` 就走 DOM 分支，直接用选择器问浏览器。
4. **两条数据通路**：页面内嵌 JSON（``__NEXT_DATA__`` / ``window.__INITIAL_STATE__``
   等）优先，DOM 兜底。智联的列表与详情都以 JSON 为主、DOM 为辅。
5. 选择器**全部**来自 ``selectors.py``，本文件不硬编码 CSS/XPath。

导出的核心函数
--------------
``parse_job_list(source, *, base_url="") -> list[dict]``
    解析搜索结果列表页 → 每项是 ``JOB_FIELDS`` 的子集（未知字段为 ``""``）。
``parse_job_detail(source) -> dict``
    解析职位详情页 → ``DETAIL_FIELDS``；什么都没解析到返回 ``{}``。
``extract_embedded_json(html) -> dict | None``
    抽取页面内嵌 JSON 对象。
``normalize_link(url) -> str``
    去 tracking 参数 / 统一域名 / 去尾斜杠，供去重。
``extract_job_id(url, html=None) -> str``
    从 URL 或页面源码里抠出智联 job_id（形如 ``CC281784280J40109517108``）。

``JOB_FIELDS`` 与 ``docs/INTERFACES.md`` 第 4 节逐字一致，CSV 列顺序以它为准。
"""

from __future__ import annotations

import html as _html
import json
import re
from html.parser import HTMLParser
from urllib.parse import (
    parse_qsl,
    urlencode,
    urljoin,
    urlsplit,
    urlunsplit,
)

from . import selectors as S
from .city_codes import CITY_CODES, CITY_CODES_PENDING

__all__ = [
    "JOB_FIELDS",
    "DETAIL_FIELDS",
    "parse_job_list",
    "parse_job_detail",
    "parse_list_json",
    "parse_detail_json",
    "parse_list_dom",
    "parse_detail_dom",
    "extract_embedded_json",
    "normalize_link",
    "extract_job_id",
    "dedupe_key",
    "normalize_salary",
    "normalize_degree",
    "normalize_experience",
    "split_jd",
    "detail_to_job_fields",
    "merge_detail_into_job",
]


# ---------------------------------------------------------------------------
# 字段契约
# ---------------------------------------------------------------------------
#: 与 ``docs/INTERFACES.md`` 第 4 节逐字一致的 CSV 列顺序。
JOB_FIELDS: tuple[str, ...] = (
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

#: 详情页解析结果的字段（不是 CSV 列；用 ``detail_to_job_fields`` 映射）。
DETAIL_FIELDS: tuple[str, ...] = (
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
    "jd",
    "requirement",
    "company_info",
    "hr_name",
    "hr_title",
    "hr_active",
    "can_chat",
    "apply_button",
    "apply_type",
    "upload_entry",
    "applied",
    "link",
    "publish_time",
)


# ---------------------------------------------------------------------------
# 极简 DOM：用标准库 html.parser 建树
# ---------------------------------------------------------------------------
class _Text:
    """文本节点。"""

    __slots__ = ("data",)

    def __init__(self, data: str) -> None:
        self.data = data


class _Node:
    """元素节点。"""

    __slots__ = ("tag", "attrs", "children", "parent")

    def __init__(self, tag: str, attrs: dict, parent: "_Node | None") -> None:
        self.tag = tag
        self.attrs = attrs
        self.children: list = []
        self.parent = parent

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return "<_Node %s %r>" % (self.tag, self.attrs)


_VOID_TAGS = frozenset(
    {
        "area", "base", "br", "col", "embed", "hr", "img", "input",
        "link", "meta", "param", "source", "track", "wbr",
    }
)

_BLOCK_TAGS = frozenset(
    {
        "address", "article", "aside", "blockquote", "div", "dl", "dd", "dt",
        "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2", "h3",
        "h4", "h5", "h6", "header", "hr", "li", "main", "nav", "ol", "p",
        "pre", "section", "table", "tbody", "td", "tfoot", "th", "thead", "tr", "ul",
    }
)

_MAX_NODES = 60000


class _TreeBuilder(HTMLParser):
    """把 HTML 变成 ``_Node`` 树。容忍未闭合标签。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node("#document", {}, None)
        self._stack: list[_Node] = [self.root]
        self.count = 0

    # -- 内部 --
    def _append(self, node: _Node) -> None:
        if self.count >= _MAX_NODES:
            return
        self.count += 1
        node.parent = self._stack[-1]
        self._stack[-1].children.append(node)

    # -- HTMLParser 回调 --
    def handle_starttag(self, tag, attrs):
        tag = (tag or "").lower()
        if not tag:
            return
        node = _Node(tag, {k.lower(): (v or "") for k, v in attrs}, self._stack[-1])
        self._append(node)
        if tag not in _VOID_TAGS:
            self._stack.append(node)

    def handle_startendtag(self, tag, attrs):
        tag = (tag or "").lower()
        if not tag:
            return
        node = _Node(tag, {k.lower(): (v or "") for k, v in attrs}, self._stack[-1])
        self._append(node)

    def handle_endtag(self, tag):
        tag = (tag or "").lower()
        for i in range(len(self._stack) - 1, 0, -1):
            if self._stack[i].tag == tag:
                del self._stack[i:]
                return
        # 找不到对应开标签：忽略（HTML 里很常见）

    def handle_data(self, data):
        if not data or not data.strip():
            return
        self._stack[-1].children.append(_Text(data))


def _build_tree(markup: str) -> _Node:
    """HTML 字符串 → DOM 树。任何异常都退化为空文档。"""
    builder = _TreeBuilder()
    try:
        builder.feed(markup)
        builder.close()
    except Exception:
        pass
    return builder.root


def _walk(root: _Node):
    """先序遍历所有元素节点（不含根）。"""
    stack = [root]
    seen = 0
    while stack:
        node = stack.pop()
        for child in node.children:
            if isinstance(child, _Node):
                yield child
                seen += 1
                if seen >= _MAX_NODES:
                    return
                stack.append(child)


# ---------------------------------------------------------------------------
# 文本工具
# ---------------------------------------------------------------------------
_WS_RE = re.compile(r"[ \t\r\f\v\u00a0\u3000]+")
_MULTI_WS_RE = re.compile(r"[ \t\r\f\v\u00a0\u3000]*\n[ \t\r\f\v\u00a0\u3000]*")


def _clean_text(value) -> str:
    """折叠空白、去首尾空白。非字符串返回 ``""``。"""
    if value is None:
        return ""
    if not isinstance(value, str):
        value = str(value)
    return _WS_RE.sub(" ", value).strip()


def _clean_multiline(value: str) -> str:
    """按行清理：每行折叠空白、去掉空行。"""
    if not value:
        return ""
    text = value.replace("\r\n", "\n").replace("\r", "\n")
    lines = []
    for raw in text.split("\n"):
        line = _WS_RE.sub(" ", raw).strip()
        if line:
            lines.append(line)
    return "\n".join(lines)


def _text(node) -> str:
    """节点内所有可见文字，折叠成一行。"""
    if node is None:
        return ""
    if isinstance(node, _Text):
        return _clean_text(node.data)
    buf: list[str] = []

    def rec(n) -> None:
        for child in n.children:
            if isinstance(child, _Text):
                buf.append(child.data)
            else:
                block = child.tag in _BLOCK_TAGS
                if block:
                    buf.append(" ")
                rec(child)
                if block:
                    buf.append(" ")

    rec(node)
    return _clean_text("".join(buf))


def _text_lines(node) -> str:
    """节点内文字，保留换行（用于 JD 分段）。"""
    if node is None:
        return ""
    if isinstance(node, _Text):
        return _clean_text(node.data)
    buf: list[str] = []

    def rec(n) -> None:
        for child in n.children:
            if isinstance(child, _Text):
                buf.append(child.data)
            else:
                brk = child.tag in _BLOCK_TAGS or child.tag == "br"
                if brk:
                    buf.append("\n")
                rec(child)
                if brk:
                    buf.append("\n")

    rec(node)
    return _clean_multiline("".join(buf))


def _escape(value: str) -> str:
    return (
        str(value)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _outer_html(node, limit: int = 40000) -> str:
    """把节点重新序列化成 HTML（只用于抠 job_id）。"""
    if node is None or isinstance(node, _Text):
        return ""
    out: list[str] = []
    size = 0

    def rec(n) -> None:
        nonlocal size
        if size >= limit:
            return
        if isinstance(n, _Text):
            chunk = _escape(n.data)
            out.append(chunk)
            size += len(chunk)
            return
        attrs = "".join(' %s="%s"' % (k, _escape(v)) for k, v in n.attrs.items())
        head = "<%s%s>" % (n.tag, attrs)
        out.append(head)
        size += len(head)
        for child in n.children:
            rec(child)
        if n.tag not in _VOID_TAGS:
            out.append("</%s>" % n.tag)

    rec(node)
    return "".join(out)


# ---------------------------------------------------------------------------
# 选择器引擎（CSS 子集 / 文本 / 极简 XPath）
# ---------------------------------------------------------------------------
_ATTR_RE = re.compile(r"^([\w:.-]+)\s*(\*=|\^=|\$=|=)?\s*(.*)$", re.S)

_XP_TEXT = re.compile(
    r"^//(\*|[A-Za-z][\w-]*)\[\s*contains\(\s*text\(\)\s*,\s*[\"'](.*?)[\"']\s*\)\s*\]$", re.S
)
_XP_ATTR_CONTAINS = re.compile(
    r"^//(\*|[A-Za-z][\w-]*)\[\s*contains\(\s*@([\w:.-]+)\s*,\s*[\"'](.*?)[\"']\s*\)\s*\]$", re.S
)
_XP_ATTR_EQ = re.compile(
    r"^//(\*|[A-Za-z][\w-]*)\[@([\w:.-]+)\s*=\s*[\"'](.*?)[\"']\]$", re.S
)
_XP_ATTR_HAS = re.compile(r"^//(\*|[A-Za-z][\w-]*)\[@([\w:.-]+)\]$", re.S)


def _parse_simple(sel: str):
    """解析单个复合选择器 → ``(tag, ids, classes, attrs)``；不合法返回 None。"""
    sel = (sel or "").strip()
    if not sel:
        return None
    tag = None
    ids: list[str] = []
    classes: list[str] = []
    attrs: list[str] = []
    i, n = 0, len(sel)
    m = re.match(r"[A-Za-z][\w-]*|\*", sel)
    if m:
        tag = m.group(0).lower()
        i = m.end()
    while i < n:
        ch = sel[i]
        if ch == "#":
            j = i + 1
            while j < n and sel[j] not in "#.[":
                j += 1
            if j == i + 1:
                return None
            ids.append(sel[i + 1 : j])
            i = j
        elif ch == ".":
            j = i + 1
            while j < n and sel[j] not in "#.[":
                j += 1
            if j == i + 1:
                return None
            classes.append(sel[i + 1 : j])
            i = j
        elif ch == "[":
            j = sel.find("]", i)
            if j < 0:
                return None
            attrs.append(sel[i + 1 : j].strip())
            i = j + 1
        else:
            return None
    return (tag, ids, classes, attrs)


def _attr_ok(node: _Node, expr: str) -> bool:
    m = _ATTR_RE.match(expr or "")
    if not m:
        return False
    name, op, val = m.group(1).lower(), m.group(2), (m.group(3) or "").strip()
    val = val.strip("\"'")
    if name not in node.attrs:
        return False
    actual = node.attrs.get(name) or ""
    if not op:
        return True
    if op == "=":
        return actual == val
    if op == "*=":
        return val in actual
    if op == "^=":
        return actual.startswith(val)
    if op == "$=":
        return actual.endswith(val)
    return False


def _node_matches(node: _Node, parsed) -> bool:
    tag, ids, classes, attrs = parsed
    if tag and tag != "*" and node.tag != tag:
        return False
    for want in ids:
        if node.attrs.get("id") != want:
            return False
    if classes:
        have = (node.attrs.get("class") or "").split()
        for want in classes:
            if want not in have:
                return False
    for expr in attrs:
        if not _attr_ok(node, expr):
            return False
    return True


def _split_css(expr: str) -> list[str]:
    """按空白切分复合选择器，忽略方括号内的空白。"""
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    for ch in expr:
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth = max(0, depth - 1)
        if ch.isspace() and depth == 0:
            if buf:
                parts.append("".join(buf))
                buf = []
        else:
            buf.append(ch)
    if buf:
        parts.append("".join(buf))
    return parts


def _match_chain(node: _Node, parsed_list) -> bool:
    """后代组合匹配：最后一个复合选择器对 node 生效，其余向前找祖先。"""
    if not _node_matches(node, parsed_list[-1]):
        return False
    idx = len(parsed_list) - 2
    cur = node.parent
    while idx >= 0:
        found = False
        while cur is not None:
            if _node_matches(cur, parsed_list[idx]):
                found = True
                cur = cur.parent
                break
            cur = cur.parent
        if not found:
            return False
        idx -= 1
    return True


def _select_css(root: _Node, expr: str) -> list[_Node]:
    out: list[_Node] = []
    seen: set[int] = set()
    for one in _split_top_commas(expr):
        parts = _split_css(one)
        if not parts:
            continue
        parsed = [_parse_simple(p) for p in parts]
        if any(p is None for p in parsed):
            continue
        for node in _walk(root):
            if id(node) in seen:
                continue
            if _match_chain(node, parsed):
                seen.add(id(node))
                out.append(node)
    return out


def _split_top_commas(expr: str) -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    for ch in expr:
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth = max(0, depth - 1)
        if ch == "," and depth == 0:
            parts.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return [p for p in parts if p]


def _select_text(root: _Node, needle: str) -> list[_Node]:
    """命中「自身文字包含 needle」的最内层元素。"""
    needle = (needle or "").strip()
    if not needle:
        return []
    hits: list[_Node] = []
    for node in _walk(root):
        if needle in _text(node):
            hits.append(node)
    out: list[_Node] = []
    for node in hits:
        inner = False
        for child in node.children:
            if isinstance(child, _Node) and needle in _text(child):
                inner = True
                break
        if not inner:
            out.append(node)
    return out


def _select_xpath(root: _Node, expr: str) -> list[_Node]:
    expr = (expr or "").strip()
    m = _XP_TEXT.match(expr)
    if m:
        tag, needle = m.group(1).lower(), m.group(2)
        return [n for n in _select_text(root, needle) if tag == "*" or n.tag == tag]
    m = _XP_ATTR_CONTAINS.match(expr)
    if m:
        tag, attr, needle = m.group(1).lower(), m.group(2).lower(), m.group(3)
        return [
            n
            for n in _walk(root)
            if (tag == "*" or n.tag == tag) and needle in (n.attrs.get(attr) or "")
        ]
    m = _XP_ATTR_EQ.match(expr)
    if m:
        tag, attr, val = m.group(1).lower(), m.group(2).lower(), m.group(3)
        return [
            n
            for n in _walk(root)
            if (tag == "*" or n.tag == tag) and (n.attrs.get(attr) or "") == val
        ]
    m = _XP_ATTR_HAS.match(expr)
    if m:
        tag, attr = m.group(1).lower(), m.group(2).lower()
        return [n for n in _walk(root) if (tag == "*" or n.tag == tag) and attr in n.attrs]
    return []


def _select(root: _Node, selector: str) -> list[_Node]:
    """按选择器取值；任何异常都返回空列表。"""
    try:
        kind, expr = S.split_selector(selector)
        if not expr:
            return []
        if kind == "css":
            return _select_css(root, expr)
        if kind == "xpath":
            return _select_xpath(root, expr)
        return _select_text(root, expr)
    except Exception:
        return []


def _first(root: _Node, group) -> _Node | None:
    for sel in group or ():
        nodes = _select(root, sel)
        if nodes:
            return nodes[0]
    return None


def _first_text(root: _Node, group) -> str:
    node = _first(root, group)
    return _text(node) if node is not None else ""


# ---------------------------------------------------------------------------
# URL / 数值归一化
# ---------------------------------------------------------------------------
#: 去重时需要剥掉的 tracking / 会话类查询参数。
_TRACKING_KEYS = frozenset(
    {
        "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
        "spm", "from", "source", "ref", "referer", "referrer", "sid", "at", "rt",
        "tracking_id", "track", "channel", "channelid", "biz", "zpclick",
        "share", "share_token", "_v", "t", "timestamp", "clickid", "gclid",
        "fbclid", "scene", "src", "fromcode", "tk",
    }
)

_SCHEME_RE = re.compile(r"^[a-zA-Z][\w+.-]*://")


def normalize_link(url: str) -> str:
    """规范化职位链接，供去重。

    做四件事：补协议（``//x`` → ``https://x``）、小写化域名、剥掉 tracking 与
    会话类查询参数、去掉 fragment 与路径尾斜杠。``m.zhaopin.com`` 归一到
    ``www.zhaopin.com``（移动版与桌面版指向同一岗位）。

    无法识别为 URL 的输入原样返回（不抛异常）；空输入返回 ``""``。
    """
    if not url or not isinstance(url, str):
        return ""
    u = url.strip()
    if not u:
        return ""
    if u.startswith("//"):
        u = "https:" + u
    if not _SCHEME_RE.match(u):
        if u.startswith("/"):
            u = "https://www.zhaopin.com" + u
        else:
            return u
    try:
        p = urlsplit(u)
    except Exception:
        return u
    scheme = (p.scheme or "https").lower()
    host = (p.hostname or "").lower()
    if not host:
        return u
    if host == "m.zhaopin.com":
        host = "www.zhaopin.com"
    try:
        port = p.port
    except Exception:
        port = None
    netloc = host if not port else "%s:%s" % (host, port)
    path = p.path or "/"
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/") or "/"
    query = ""
    if p.query:
        pairs = [
            (k, v)
            for k, v in parse_qsl(p.query, keep_blank_values=True)
            if k.lower() not in _TRACKING_KEYS
        ]
        pairs.sort()
        query = urlencode(pairs)
    return urlunsplit((scheme, netloc, path, query, ""))


def safe_job_link(url: str) -> str:
    """Validate a Zhilian job-detail destination, independently of CSV normalization."""
    try:
        raw = urlsplit(url)
        if raw.username is not None or raw.password is not None or raw.port not in (None, 443):
            return ""
        normalized = urlsplit(normalize_link(url))
    except ValueError:
        return ""
    if normalized.scheme not in ("http", "https"):
        return ""
    if normalized.netloc == "jobs.zhaopin.com":
        pattern = r"/[A-Za-z0-9_-]+\.html?"
    elif normalized.netloc == "www.zhaopin.com":
        pattern = r"/jobdetail/[A-Za-z0-9_-]+\.html?"
    else:
        return ""
    if not re.fullmatch(pattern, normalized.path, flags=re.I):
        return ""
    return urlunsplit(("https", normalized.netloc, normalized.path, "", ""))


#: 智联 job_id：``CC`` + 可选字母 + 数字 + ``J`` + 数字
#: （实测形态：``CC281784280J40109517108``、``CCL1282463400J40058899815``）
_JOB_ID_RE = re.compile(r"(CC[A-Z]?\d{6,}[A-Z]\d{6,})")
_JOB_ID_GENERIC_RE = re.compile(r"\b([A-Z]{2,4}\d{5,}[A-Z]\d{5,})\b")


def extract_job_id(url: str, html: str | None = None) -> str:
    """从 URL（优先）或页面源码里提取 job_id；找不到返回 ``""``。"""
    for src in (url, html):
        if not src or not isinstance(src, str):
            continue
        m = _JOB_ID_RE.search(src)
        if m:
            return m.group(1)
    if isinstance(html, str) and html:
        m = _JOB_ID_GENERIC_RE.search(html)
        if m:
            return m.group(1)
    return ""


def dedupe_key(job: dict) -> str:
    """去重键：优先 job_id，其次规范化 link，最后 title|company。

    三者都拿不到时返回 ``""``（调用方应跳过该条）。
    """
    if not isinstance(job, dict):
        return ""
    jid = _clean_text(job.get("job_id"))
    if jid:
        return "id:" + jid
    link = normalize_link(job.get("link") or "")
    if link:
        return "link:" + link
    title = _clean_text(job.get("title"))
    company = _clean_text(job.get("company"))
    if title or company:
        return "meta:%s|%s" % (title, company)
    return ""


_MASKED_SALARY_RE = re.compile(r"^[\*\s\-~～—–元/天小时月]+$")


def normalize_salary(raw) -> str:
    """薪资文案归一。

    ``"15k-25k"`` → ``"15K-25K"``；``"8000-15000元·13薪"`` 原样保留；
    智联脱敏后的 ``"**-**元"`` → ``""``（表示未知，不要当 0 用）。
    """
    s = _clean_text(raw)
    if not s:
        return ""
    if "*" in s and not re.search(r"\d", s):
        return ""
    if _MASKED_SALARY_RE.match(s):
        return ""
    s = s.replace("～", "-").replace("~", "-").replace("—", "-").replace("–", "-")
    s = s.replace("／", "/").replace("　", "")
    s = re.sub(r"\s*-\s*", "-", s)
    s = re.sub(r"(\d)\s*[kK](?![a-zA-Z])", lambda m: m.group(1) + "K", s)
    return _WS_RE.sub("", s)


#: 学历归一规则：按「学历高低」优先匹配，先命中先用。
_DEGREE_RULES: tuple[tuple[str, str], ...] = (
    ("博士", "博士"),
    ("硕士", "硕士"),
    ("MBA", "MBA"),
    ("EMBA", "EMBA"),
    ("本科", "本科"),
    ("大专", "大专"),
    ("专科", "大专"),
    ("中专", "中专"),
    ("中技", "中技"),
    ("高中", "高中"),
    ("初中", "初中"),
    ("不限", "不限"),
)


def normalize_degree(raw) -> str:
    """学历归一：``"本科及以上"`` → ``"本科"``；认不出时返回原文。"""
    s = _clean_text(raw)
    if not s:
        return ""
    up = s.upper()
    for needle, value in _DEGREE_RULES:
        if needle.upper() in up:
            return value
    return s


def normalize_experience(raw) -> str:
    """经验归一：``"经验不限"`` → ``"不限"``；``"1~3年"`` → ``"1-3年"``。"""
    s = _clean_text(raw)
    if not s:
        return ""
    if re.search(r"不限|无经验|无需经验|不要求", s):
        return "不限"
    if re.search(r"应届|在校|实习", s):
        return "在校/应届"
    s = s.replace("～", "-").replace("~", "-").replace("—", "-")
    m = re.search(r"(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)\s*年", s)
    if m:
        return "%s-%s年" % (m.group(1), m.group(2))
    m = re.search(r"(\d+(?:\.\d+)?)\s*年以[上下]", s)
    if m:
        return _WS_RE.sub("", m.group(0))
    return _WS_RE.sub("", s)


# ---------------------------------------------------------------------------
# JD 正文切分
# ---------------------------------------------------------------------------
#: 「任职要求」类小标题（出现位置之后算要求）
_REQ_HEADINGS: tuple[str, ...] = (
    "任职要求", "岗位要求", "职位要求", "任职资格", "任职条件",
    "岗位需求", "能力要求", "我们希望", "你需要具备", "任职资格要求",
)

#: 「岗位职责」类小标题
_JD_HEADINGS: tuple[str, ...] = (
    "岗位职责", "工作职责", "职位描述", "岗位描述", "工作内容",
    "职责描述", "主要职责", "工作职责描述",
)


def _first_heading_index(text: str, headings) -> int:
    best = -1
    for head in headings:
        idx = text.find(head)
        if idx >= 0 and (best < 0 or idx < best):
            best = idx
    return best


def split_jd(text) -> tuple[str, str]:
    """把一整段 JD 文本切成 ``(岗位职责, 任职要求)``。

    以第一个「任职要求」类小标题为界；找不到时整段算职责、要求为空。
    小标题本身保留在对应段落的开头（便于人读）。
    """
    s = text if isinstance(text, str) else _clean_text(text)
    if not s:
        return "", ""
    s = _clean_multiline(s) if "\n" in s else _clean_text(s)
    if not s:
        return "", ""
    req_idx = _first_heading_index(s, _REQ_HEADINGS)
    if req_idx < 0:
        return s, ""
    return s[:req_idx].strip(), s[req_idx:].strip()


def _html_to_text(value) -> str:
    """把带标签的富文本（如 ``jobDesc``）转成保留换行的纯文本。"""
    s = value if isinstance(value, str) else _clean_text(value)
    if not s:
        return ""
    if "<" not in s:
        return _clean_multiline(s) if "\n" in s else _clean_text(s)
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", s)
    s = re.sub(r"(?i)<br\s*/?>", "\n", s)
    s = re.sub(r"(?i)<li[^>]*>", "\n", s)
    s = re.sub(r"(?i)</(p|div|li|tr|h[1-6]|section|article|ul|ol)>", "\n", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = _html.unescape(s)
    return _clean_multiline(s)


# ---------------------------------------------------------------------------
# 内嵌 JSON
# ---------------------------------------------------------------------------
_JSON_GLOBALS: tuple[str, ...] = (
    "__INITIAL_STATE__",
    "__NUXT__",
    "__PRELOADED_STATE__",
    "__DATA__",
    "__APOLLO_STATE__",
    "__INITIAL_PROPS__",
)

_NEXT_DATA_RE = re.compile(
    r"(?is)<script[^>]*\bid\s*=\s*[\"']__NEXT_DATA__[\"'][^>]*>(.*?)</script>"
)
_JSON_SCRIPT_RE = re.compile(
    r"(?is)<script[^>]*\btype\s*=\s*[\"']application/(?:ld\+)?json[\"'][^>]*>(.*?)</script>"
)


def _clean_js_json(text: str) -> str:
    """把 JS 对象字面量里 json 不接受的写法抹平（尽力而为）。"""
    t = text
    t = re.sub(r"^\s*\(\s*", "", t)
    t = re.sub(r"\s*\)\s*;?\s*$", "", t)
    t = re.sub(r"[\"']use strict[\"']\s*;?", "", t)
    t = re.sub(r"\bundefined\b", "null", t)
    t = re.sub(r"\bNaN\b", "null", t)
    t = re.sub(r"\b-?Infinity\b", "null", t)
    t = re.sub(r",\s*([}\]])", r"\1", t)
    return t


def _loads(text: str):
    """尽力解析 JSON；失败返回 None。"""
    if not text or not text.strip():
        return None
    raw = text.strip()
    try:
        return json.loads(raw)
    except Exception:
        pass
    cleaned = _clean_js_json(raw)
    if cleaned != raw:
        try:
            return json.loads(cleaned)
        except Exception:
            pass
    return None


def _scan_object(text: str, start: int) -> str | None:
    """从 ``text[start] == '{'`` 起做花括号配平扫描（跳过字符串内的括号）。"""
    if start < 0 or start >= len(text) or text[start] != "{":
        return None
    depth = 0
    quote = ""
    escaped = False
    i = start
    n = len(text)
    while i < n:
        ch = text[i]
        if quote:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == quote:
                quote = ""
        else:
            if ch in "\"'":
                quote = ch
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return text[start : i + 1]
        i += 1
    return None


def extract_embedded_json(markup) -> dict | None:
    """抽取页面内嵌的 JSON 对象；找不到或解析失败返回 ``None``。

    依次尝试：``<script id="__NEXT_DATA__">`` → 其它 ``application/json`` 脚本块
    → ``window.__INITIAL_STATE__`` / ``__NUXT__`` / ``__PRELOADED_STATE__`` /
    ``__DATA__`` / ``__APOLLO_STATE__`` / ``__INITIAL_PROPS__`` 赋值。
    只返回 dict（数组形态返回 ``None``）。
    """
    try:
        for data in iter_embedded_json(markup):
            return data
    except Exception:
        return None
    return None


def iter_embedded_json(markup):
    """按“最可能装业务数据”的顺序产出页面内嵌 JSON。

    先 ``window.__INITIAL_STATE__`` 一类全局赋值（新版搜索页把职位挂在
    ``__INITIAL_STATE__.positionList``），再 ``__NEXT_DATA__``，最后才是通用
    ``application/json`` 脚本块。真实页面里 JSON-LD（``@context``）往往排在
    body 前部，按文档顺序取第一个 dict 会拿到它而漏掉真正的岗位数组。
    """
    if not isinstance(markup, str) or not markup.strip():
        return
    for name in _JSON_GLOBALS:
        for m in re.finditer(re.escape(name), markup):
            eq = markup.find("=", m.end())
            if eq < 0 or eq - m.end() > 40:
                continue
            brace = markup.find("{", eq)
            if brace < 0 or brace - eq > 40:
                continue
            blob = _scan_object(markup, brace)
            if not blob:
                continue
            data = _loads(blob)
            if isinstance(data, dict) and data:
                yield data
    for m in _NEXT_DATA_RE.finditer(markup):
        data = _loads(m.group(1))
        if isinstance(data, dict) and data:
            yield data
    for m in _JSON_SCRIPT_RE.finditer(markup):
        data = _loads(m.group(1))
        if isinstance(data, dict) and data:
            yield data


# ---------------------------------------------------------------------------
# 通用小工具
# ---------------------------------------------------------------------------
def _pick(data, *keys):
    """按顺序取第一个非空值。"""
    if not isinstance(data, dict):
        return ""
    for key in keys:
        if key in data:
            value = data[key]
            if value is None or value == "" or value == [] or value == {}:
                continue
            return value
    return ""


def _as_text(value) -> str:
    """把任意值压成干净字符串（dict 取 value/name/label，list 用 ``|`` 连）。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return _clean_text(value)
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, dict):
        for key in ("value", "name", "label", "text", "title", "desc"):
            if value.get(key):
                return _as_text(value[key])
        return ""
    if isinstance(value, (list, tuple)):
        parts = [_as_text(item) for item in value]
        return "|".join([p for p in parts if p])
    return _clean_text(str(value))


def _join_labels(value, sep: str = "|") -> str:
    """把标签数组（``[{"value":"五险一金"}, …]`` 或字符串）连成一串。"""
    if not value:
        return ""
    if isinstance(value, str):
        parts = re.split(r"[|,，、;；/\s]+", value)
        return sep.join([p.strip() for p in parts if p.strip()])
    if isinstance(value, dict):
        return _as_text(value)
    if isinstance(value, (list, tuple)):
        parts = [_as_text(item) for item in value]
        return sep.join([p for p in parts if p])
    return _as_text(value)


def _abs_url(href, base_url: str = "") -> str:
    """相对链接 → 绝对链接。"""
    h = (href or "").strip() if isinstance(href, str) else ""
    if not h:
        return ""
    if h.startswith("//"):
        return "https:" + h
    if _SCHEME_RE.match(h):
        return h
    if h.startswith("/"):
        return urljoin(base_url or "https://www.zhaopin.com", h)
    if base_url:
        return urljoin(base_url, h)
    return h


_CITY_VOCAB: tuple[str, ...] = tuple(
    sorted(
        [c for c in list(CITY_CODES) + list(CITY_CODES_PENDING) if c not in ("全国", "不限")],
        key=len,
        reverse=True,
    )
)

_CITY_SPLIT_RE = re.compile(r"[·・\-–—|｜/]")


def _split_city(raw: str) -> tuple[str, str]:
    """``"杭州·西湖区"`` → ``("杭州", "西湖区")``；``"北京 石景山 苹果园"`` → ``("北京", "石景山 苹果园")``。"""
    s = _clean_text(raw)
    if not s:
        return "", ""
    for city in _CITY_VOCAB:
        if s.startswith(city):
            rest = s[len(city) :].strip(" ·・-–—|｜/")
            return city, rest
    m = _CITY_SPLIT_RE.search(s)
    if m:
        return s[: m.start()].strip(), s[m.end() :].strip()
    parts = s.split(" ", 1)
    if len(parts) == 2:
        return parts[0].strip(), parts[1].strip()
    return s, ""


def _guess_city(text: str) -> str:
    """在整段卡片文字里找城市名，返回 ``"城市·区域"`` 形态的片段。"""
    if not text:
        return ""
    for city in _CITY_VOCAB:
        idx = text.find(city)
        if idx < 0:
            continue
        tail = text[idx : idx + len(city) + 12]
        m = _CITY_SPLIT_RE.search(tail, len(city))
        if m:
            return tail[: m.end() + 8].strip()
        return city
    return ""


#: 在整段卡片文字里找薪资。**每条候选都必须带金额单位**（K/千/万/元），
#: 否则「5-10年」这类经验文案会被误当成薪资。
_SALARY_IN_TEXT_RE = re.compile(
    r"(?P<sal>"
    r"\d+(?:\.\d+)?\s*[kK]\s*[-~～]\s*\d+(?:\.\d+)?\s*[kK]"
    r"|\d+(?:\.\d+)?\s*[-~～]\s*\d+(?:\.\d+)?\s*[kK千万]"
    r"|\d+(?:\.\d+)?\s*[kK千万]\s*[-~～]\s*\d+(?:\.\d+)?\s*元"
    r"|\d+(?:\.\d+)?\s*[-~～]\s*\d+(?:\.\d+)?\s*元(?:·\d+薪)?"
    r"|\*\*\s*-\s*\*\*\s*元"
    r"|面议"
    r")"
)

_SALARY_UNIT_RE = re.compile(r"[kK千万元]")
#: 紧跟在这些字后面的数字不是薪资（「5-10年」「20-99人」）。
_SALARY_NOT_UNIT_CHARS = frozenset("年月天人次岁个名位")


def _guess_salary(text: str) -> str:
    """在整段卡片文字里猜薪资；没有金额单位就不猜（宁可留空）。"""
    if not text:
        return ""
    for match in _SALARY_IN_TEXT_RE.finditer(text):
        cand = match.group("sal")
        nxt = text[match.end() : match.end() + 1]
        if nxt and nxt in _SALARY_NOT_UNIT_CHARS:
            continue
        if cand.strip() == "面议" or _SALARY_UNIT_RE.search(cand):
            return cand
    return ""


def _dedupe_jobs(jobs: list[dict]) -> list[dict]:
    seen: set[str] = set()
    out: list[dict] = []
    for job in jobs:
        key = dedupe_key(job)
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(job)
    return out


def _empty_job() -> dict:
    return {field: "" for field in JOB_FIELDS}


def _empty_detail() -> dict:
    detail = {field: "" for field in DETAIL_FIELDS}
    detail["can_chat"] = None
    detail["applied"] = None
    return detail


# ---------------------------------------------------------------------------
# 内嵌 JSON → 职位
# ---------------------------------------------------------------------------
_JOB_TITLE_KEYS = frozenset({"positionName", "name", "jobName", "title", "positionTitle"})
_JOB_ID_KEYS = frozenset({"number", "positionNumber", "jobId", "positionId"})
_JOB_COMPANY_KEYS = frozenset({"companyName", "companyShortName", "company"})
_JOB_SALARY_KEYS = frozenset({"salary60", "salary", "salaryReal", "salaryDesc"})


def _looks_like_job(item) -> bool:
    if not isinstance(item, dict):
        return False
    keys = set(item)
    if not (keys & _JOB_TITLE_KEYS):
        return False
    score = 1
    if keys & _JOB_ID_KEYS:
        score += 1
    if keys & _JOB_COMPANY_KEYS:
        score += 1
    if keys & _JOB_SALARY_KEYS:
        score += 1
    return score >= 2


def _iter_job_lists(node, depth: int = 0):
    """在任意 JSON 结构里找「像职位数组」的列表。"""
    if depth > 8:
        return
    if isinstance(node, dict):
        for value in node.values():
            yield from _iter_job_lists(value, depth + 1)
    elif isinstance(node, list):
        if any(_looks_like_job(item) for item in node):
            yield node
            return
        for item in node[:5]:
            yield from _iter_job_lists(item, depth + 1)


def _job_from_api_item(item: dict, *, base_url: str = "") -> dict:
    """接口/内嵌 JSON 里的一个职位对象 → ``JOB_FIELDS`` 字典。"""
    job = _empty_job()
    if not isinstance(item, dict):
        return job
    staff = item.get("staff") if isinstance(item.get("staff"), dict) else {}
    company = item.get("detailedCompany") if isinstance(item.get("detailedCompany"), dict) else {}

    job_id = _as_text(_pick(item, "number", "positionNumber", "jobId", "positionId"))
    link = _as_text(_pick(item, "positionUrl", "url", "jobUrl", "emailListPc"))
    if not link and job_id:
        link = "https://jobs.zhaopin.com/%s.htm" % job_id

    company_number = _as_text(_pick(item, "companyNumber")) or _as_text(
        _pick(company, "companyNumber")
    )
    company_url = _as_text(_pick(item, "companyUrl")) or _as_text(
        _pick(company, "companyUrl", "url")
    )
    if not company_url and company_number:
        company_url = "https://company.zhaopin.com/%s.htm" % company_number

    job["job_id"] = job_id
    job["title"] = _as_text(_pick(item, "positionName", "name", "jobName", "title"))
    job["company"] = _as_text(_pick(item, "companyName", "companyShortName")) or _as_text(
        _pick(company, "companyName")
    )
    job["company_url"] = normalize_link(_abs_url(company_url, base_url))
    job["salary"] = normalize_salary(_pick(item, "salary60", "salaryReal", "salary", "salaryDesc"))
    job["city"] = _as_text(_pick(item, "positionWorkCity", "workCity", "cityName", "city"))
    job["district"] = _as_text(
        _pick(item, "positionCityDistrict", "cityDistrict", "district", "workAddress")
    )
    job["degree"] = normalize_degree(_pick(item, "education", "eduLevel", "degree"))
    job["experience"] = normalize_experience(
        _pick(item, "positionWorkingExp", "workingExp", "workExp", "experience")
    )
    job["job_type"] = _as_text(_pick(item, "workType", "emplType", "jobTypeLevelName"))
    job["scale"] = _as_text(_pick(item, "companySize")) or _as_text(_pick(company, "companySize"))
    job["industry"] = _as_text(_pick(item, "industryNameLevel", "industryLevel")) or _as_text(
        _pick(company, "industryNameLevel", "industryLevel")
    )
    job["skills"] = _join_labels(item.get("skillLabel"))
    job["welfare"] = _join_labels(item.get("welfareLabel") or item.get("welfare"))
    job["hr_name"] = _as_text(staff.get("staffName"))
    job["hr_title"] = _as_text(staff.get("hrJob"))
    job["hr_active"] = _as_text(
        _pick(staff, "lastOnlineTimeText", "hrStateInfo", "hrOnlineState")
    ) or _as_text(_pick(item, "hrActiveText"))
    job["link"] = normalize_link(_abs_url(link, base_url))
    job["detail_jd"] = _html_to_text(_pick(item, "jobDesc", "jobDescPC", "positionDesc"))
    job["company_info"] = _html_to_text(
        _pick(item, "companyDescription", "companyIntro")
    ) or _html_to_text(_pick(company, "companyDescription"))
    return job


def _jobs_from_payload(payload, *, base_url: str = "") -> list[dict]:
    """内嵌 JSON → 职位列表。"""
    try:
        for group in _iter_job_lists(payload):
            jobs = [_job_from_api_item(item, base_url=base_url) for item in group]
            jobs = [j for j in jobs if j.get("title") or j.get("job_id") or j.get("link")]
            if jobs:
                return _dedupe_jobs(jobs)
    except Exception:
        return []
    return []


# ---------------------------------------------------------------------------
# HTML / DOM → 职位列表
# ---------------------------------------------------------------------------
def _attr_job_id(node: _Node) -> str:
    """从 ``data-jobid`` / ``data-job-id`` / ``data-number`` 属性取 job_id。"""
    if node is None:
        return ""
    for key in ("data-jobid", "data-job-id", "data-number", "data-positionid"):
        value = (node.attrs.get(key) or "").strip()
        if value:
            return extract_job_id(value) or value
    return ""


def _job_from_card(card: _Node, *, base_url: str = "") -> dict:
    """一张卡片（DOM 节点）→ ``JOB_FIELDS`` 字典。"""
    job = _empty_job()
    card_text = _text(card)

    # --- 链接 ---
    href = ""
    link_node = None
    for sel in S.LIST["link"]:
        for node in _select(card, sel):
            if node.tag == "a" and (node.attrs.get("href") or "").strip():
                link_node = node
                href = (node.attrs.get("href") or "").strip()
                break
        if href:
            break
    if not href:
        for node in _walk(card):
            if node.tag == "a" and (node.attrs.get("href") or "").strip():
                link_node = node
                href = (node.attrs.get("href") or "").strip()
                break

    # --- 标题 ---
    title = _first_text(card, S.LIST["title"])
    if not title and link_node is not None:
        title = _text(link_node)
    job["title"] = _clean_text(title)

    # --- job_id / link ---
    job_id = _attr_job_id(card)
    if not job_id:
        job_id = extract_job_id(href)
    if not job_id:
        job_id = extract_job_id(_outer_html(card))
    job["job_id"] = job_id
    job["link"] = normalize_link(_abs_url(href, base_url))

    # --- 公司 / 薪资 / 城市 / 经验 / 学历 / 标签 ---
    job["company"] = _clean_text(_first_text(card, S.LIST["company"]))
    salary = _first_text(card, S.LIST["salary"])
    if not salary:
        salary = _guess_salary(card_text)
    job["salary"] = normalize_salary(salary)

    city_raw = _first_text(card, S.LIST["city"])
    if not city_raw:
        city_raw = _guess_city(card_text)
    city, district = _split_city(city_raw)
    job["city"] = city
    job["district"] = district or _clean_text(_first_text(card, S.LIST["district"]))

    job["experience"] = normalize_experience(_first_text(card, S.LIST["experience"]))
    job["degree"] = normalize_degree(_first_text(card, S.LIST["degree"]))

    tags = _join_labels(_first_text(card, S.LIST["tags"]))
    # 列表页的标签是「福利 + 技能」混在一起的，无法区分，统一记到 welfare
    job["welfare"] = tags
    return job


def _cards_from_links(scope: _Node) -> list[_Node]:
    """兜底：没有卡片容器时，按职位链接反推卡片（向上找 3 层以内、文字量合理的祖先）。"""
    cards: list[_Node] = []
    seen: set[int] = set()
    for node in _walk(scope):
        if node.tag != "a":
            continue
        href = (node.attrs.get("href") or "").strip()
        if not href:
            continue
        low = href.lower()
        if not (
            "jobs.zhaopin.com" in low
            or "jobdetail" in low
            or extract_job_id(href)
        ):
            continue
        card = node
        for _ in range(4):
            parent = card.parent
            if parent is None or parent.tag in ("#document", "body", "html"):
                break
            if len(_text(parent)) > 400:
                break
            card = parent
        if id(card) in seen:
            continue
        seen.add(id(card))
        cards.append(card)
    return cards


def _collect_cards(scope: _Node, selectors, order: dict[int, int]) -> list[_Node]:
    """按选择器组收集卡片：并集 + 跳过已收集节点的后代 + 按文档顺序排序。

    真实页面里同一屏可能混着两三代类名（改版灰度），只取「第一个非空选择器」
    会漏卡片，所以这里做并集；同时跳过祖先已被收集的节点，避免
    ``div[data-jobid]`` 这类宽选择器把卡片内部节点也当成卡片。
    """
    cards: list[_Node] = []
    seen: set[int] = set()
    for selector in selectors or ():
        for node in _select(scope, selector):
            if id(node) in seen:
                continue
            ancestor = node.parent
            nested = False
            while ancestor is not None:
                if id(ancestor) in seen:
                    nested = True
                    break
                ancestor = ancestor.parent
            if nested:
                continue
            seen.add(id(node))
            cards.append(node)
    if order:
        cards.sort(key=lambda n: order.get(id(n), 1 << 30))
    return cards


def _document_order(root: _Node) -> dict[int, int]:
    return {id(node): index for index, node in enumerate(_walk(root))}


def _list_from_tree(root: _Node, *, base_url: str = "") -> list[dict]:
    container = _first(root, S.LIST["container"])
    scope = container if container is not None else root

    cards = _collect_cards(scope, S.LIST["card"], _document_order(root))
    if not cards:
        cards = _cards_from_links(scope)

    jobs: list[dict] = []
    for card in cards:
        try:
            job = _job_from_card(card, base_url=base_url)
        except Exception:
            continue
        if job.get("title") or job.get("link") or job.get("job_id"):
            jobs.append(job)
    return _dedupe_jobs(jobs)


def parse_job_list(source, *, base_url: str = "") -> list[dict]:
    """解析搜索结果列表页。

    ``source`` 可以是 HTML 字符串，也可以是 DrissionPage 的 page/element 对象。
    优先走页面内嵌 JSON，解析不到再走 DOM。**任何失败都返回 ``[]``**。
    """
    try:
        if _is_dom(source):
            return _list_from_dom(source, base_url=base_url)
        if not isinstance(source, str) or not source.strip():
            return []
        for payload in iter_embedded_json(source):
            jobs = _jobs_from_payload(payload, base_url=base_url)
            if jobs:
                return jobs
        return _list_from_tree(_build_tree(source), base_url=base_url)
    except Exception:
        return []


# ---------------------------------------------------------------------------
# 详情：内嵌 JSON
# ---------------------------------------------------------------------------
def _detail_from_pos(pos: dict, company: dict | None = None) -> dict:
    """``detailedPosition`` (+ ``detailedCompany``) → ``DETAIL_FIELDS``。"""
    detail = _empty_detail()
    if not isinstance(pos, dict) or not pos:
        return {}
    company = company if isinstance(company, dict) else {}
    staff = pos.get("staff") if isinstance(pos.get("staff"), dict) else {}

    detail["job_id"] = _as_text(_pick(pos, "number", "positionNumber"))
    detail["title"] = _as_text(_pick(pos, "positionName", "name", "jobName"))
    detail["company"] = _as_text(_pick(pos, "companyName")) or _as_text(
        _pick(company, "companyName")
    )
    company_number = _as_text(_pick(pos, "companyNumber")) or _as_text(
        _pick(company, "companyNumber")
    )
    company_url = _as_text(_pick(company, "companyUrl", "url"))
    if not company_url and company_number:
        company_url = "https://company.zhaopin.com/%s.htm" % company_number
    detail["company_url"] = normalize_link(_abs_url(company_url))
    detail["salary"] = normalize_salary(
        _pick(pos, "salary60", "salaryReal", "salary", "salaryDesc")
    )
    detail["city"] = _as_text(_pick(pos, "positionWorkCity", "workCity", "cityName"))
    detail["district"] = _as_text(
        _pick(pos, "positionCityDistrict", "cityDistrict", "workAddress")
    )
    detail["degree"] = normalize_degree(_pick(pos, "education", "eduLevel", "degree"))
    detail["experience"] = normalize_experience(
        _pick(pos, "positionWorkingExp", "workingExp", "workExp")
    )
    detail["job_type"] = _as_text(_pick(pos, "workType", "emplType", "jobTypeLevelName"))
    detail["scale"] = _as_text(_pick(company, "companySize")) or _as_text(
        _pick(pos, "companySize")
    )
    detail["industry"] = _as_text(
        _pick(company, "industryNameLevel", "industryLevel")
    ) or _as_text(_pick(pos, "industryNameLevel", "industryLevel"))
    detail["skills"] = _join_labels(pos.get("skillLabel"))
    detail["welfare"] = _join_labels(pos.get("welfareLabel"))

    jd_text = _html_to_text(_pick(pos, "jobDesc", "jobDescPC", "positionDesc", "description"))
    jd, requirement = split_jd(jd_text)
    detail["jd"] = jd
    detail["requirement"] = requirement

    detail["company_info"] = _html_to_text(
        _pick(company, "companyDescription", "companyIntro")
    ) or _html_to_text(_pick(pos, "companyDescription"))
    detail["hr_name"] = _as_text(staff.get("staffName"))
    detail["hr_title"] = _as_text(staff.get("hrJob"))
    detail["hr_active"] = _as_text(
        _pick(staff, "lastOnlineTimeText", "hrStateInfo", "hrOnlineState")
    )

    chat = pos.get("chatWindow")
    if isinstance(chat, bool):
        detail["can_chat"] = chat
    elif isinstance(chat, (int, float)):
        detail["can_chat"] = bool(chat)
    elif isinstance(chat, str) and chat.strip().isdigit():
        detail["can_chat"] = chat.strip() != "0"

    applied = pos.get("hasAppliedPosition")
    if isinstance(applied, bool):
        detail["applied"] = applied

    detail["apply_type"] = _as_text(_pick(pos, "applyType"))
    # 接口回包里没有按钮文案，不要凭空编一个
    detail["apply_button"] = ""
    detail["link"] = normalize_link(_abs_url(_as_text(_pick(pos, "positionUrl", "url"))))
    detail["publish_time"] = _as_text(_pick(pos, "positionPublishTime", "publishTime"))
    return detail


def _detail_from_payload(payload) -> dict:
    """内嵌 JSON → 详情字典。"""
    pos = None
    company = None
    found: list = []

    def find(node, depth: int = 0) -> None:
        if depth > 8 or found:
            return
        if isinstance(node, dict):
            candidate = node.get("detailedPosition")
            if isinstance(candidate, dict) and candidate:
                found.append(
                    (
                        candidate,
                        node.get("detailedCompany")
                        if isinstance(node.get("detailedCompany"), dict)
                        else None,
                    )
                )
                return
            for value in node.values():
                find(value, depth + 1)
        elif isinstance(node, list):
            for value in node[:10]:
                find(value, depth + 1)

    try:
        find(payload)
    except Exception:
        return {}
    if found:
        pos, company = found[0]
    elif isinstance(payload, dict) and _looks_like_job(payload):
        pos = payload
    if not isinstance(pos, dict) or not pos:
        return {}
    return _detail_from_pos(pos, company)


def parse_list_json(payload, *, base_url: str = "") -> list[dict]:
    """公开别名：内嵌 JSON / 接口回包 → 职位列表。

    这是 crawler 与 data_loader 依赖的契约名；内部复用 `_jobs_from_payload`，
    任何异常都收敛成空列表（解析失败不抛）。
    """
    try:
        return _jobs_from_payload(payload, base_url=base_url)
    except Exception:
        return []


def parse_detail_json(payload) -> dict:
    """公开别名：内嵌 JSON / 接口回包 → 详情字典。"""
    try:
        return _detail_from_payload(payload)
    except Exception:
        return {}


# ---------------------------------------------------------------------------
# 详情：HTML / DOM
# ---------------------------------------------------------------------------
def _detail_from_tree(root: _Node, markup: str = "") -> dict:
    detail = _empty_detail()

    title = _first_text(root, S.DETAIL["title"])
    if not title:
        for node in _walk(root):
            if node.tag == "title":
                title = _text(node)
                break
    detail["title"] = _clean_text(re.sub(r"[-_|—].{0,30}$", "", title).strip() or title)

    detail["salary"] = normalize_salary(_first_text(root, S.DETAIL["salary"]))
    detail["company"] = _clean_text(_first_text(root, S.DETAIL["company"]))

    company_link = _first(root, S.DETAIL["company_url"])
    if company_link is not None:
        detail["company_url"] = normalize_link(
            _abs_url((company_link.attrs.get("href") or "").strip())
        )

    detail["company_info"] = _text_lines(_first(root, S.DETAIL["company_info"]))

    city_raw = _first_text(root, S.DETAIL["city"])
    city, district = _split_city(city_raw)
    detail["city"] = city
    detail["district"] = district or _clean_text(_first_text(root, S.DETAIL["district"]))

    detail["degree"] = normalize_degree(_first_text(root, S.DETAIL["degree"]))
    detail["experience"] = normalize_experience(_first_text(root, S.DETAIL["experience"]))
    detail["welfare"] = _join_labels(_first_text(root, S.DETAIL["welfare"]))

    jd_text = _text_lines(_first(root, S.DETAIL["jd"]))
    req_text = _text_lines(_first(root, S.DETAIL["requirement"]))
    if jd_text:
        jd, requirement = split_jd(jd_text)
        detail["jd"] = jd
        detail["requirement"] = req_text or requirement
    elif req_text:
        detail["requirement"] = req_text

    detail["hr_name"] = _clean_text(_first_text(root, S.DETAIL["hr_name"]))
    detail["hr_title"] = _clean_text(_first_text(root, S.DETAIL["hr_title"]))
    detail["hr_active"] = _clean_text(_first_text(root, S.DETAIL["hr_active"]))

    apply_node = _first(root, S.DETAIL["apply_button"])
    detail["apply_button"] = _clean_text(_text(apply_node)) if apply_node is not None else ""

    chat_node = _first(root, S.DETAIL["chat_input"])
    if chat_node is not None:
        detail["can_chat"] = True
    elif detail["apply_button"]:
        detail["can_chat"] = bool(re.search(r"沟通|聊一聊|立即沟通", detail["apply_button"]))

    if _first(root, S.DETAIL["upload_resume"]) is not None:
        detail["upload_entry"] = "yes"
    if _first(root, S.DETAIL["applied_flag"]) is not None:
        detail["applied"] = True

    job_id = _attr_job_id(root)
    if not job_id:
        job_id = extract_job_id(markup) if markup else ""
    detail["job_id"] = job_id

    link = _first(root, S.DETAIL["link"])
    if link is not None:
        detail["link"] = normalize_link(
            (link.attrs.get("href") or link.attrs.get("content") or "").strip()
        )
    if not detail["link"] and job_id:
        detail["link"] = "https://jobs.zhaopin.com/%s.htm" % job_id
    return detail


def _has_content(detail: dict) -> bool:
    for field, value in detail.items():
        if field in ("can_chat", "applied"):
            if value is not None:
                return True
            continue
        if isinstance(value, str) and value.strip():
            return True
    return False


def parse_job_detail(source) -> dict:
    """解析职位详情页 → ``DETAIL_FIELDS`` 字典。

    什么都没解析到时返回 ``{}``（不抛异常）。``can_chat`` / ``applied`` 为三态：
    ``True`` / ``False`` / ``None``（未知）。
    """
    try:
        if _is_dom(source):
            return _detail_from_dom(source)
        if not isinstance(source, str) or not source.strip():
            return {}
        for payload in iter_embedded_json(source):
            detail = _detail_from_payload(payload)
            if _has_content(detail):
                return detail
        detail = _detail_from_tree(_build_tree(source), source)
        return detail if _has_content(detail) else {}
    except Exception:
        return {}


# ---------------------------------------------------------------------------
# DrissionPage 分支（鸭子类型：有 .ele()/.eles() 就当 DOM 用）
# ---------------------------------------------------------------------------
def _is_dom(obj) -> bool:
    """是否是 DrissionPage 的页面/元素对象。"""
    if obj is None or isinstance(obj, (str, bytes, bytearray, dict, list, tuple, int, float)):
        return False
    return callable(getattr(obj, "ele", None)) or callable(getattr(obj, "eles", None))


def _dom_ele(scope, selector: str, timeout: float = 0.5):
    fn = getattr(scope, "ele", None)
    if not callable(fn):
        return None
    try:
        element = fn(selector, timeout=timeout)
    except TypeError:
        try:
            element = fn(selector)
        except Exception:
            return None
    except Exception:
        return None
    return element if element else None


def _dom_eles(scope, selector: str, timeout: float = 0.5) -> list:
    fn = getattr(scope, "eles", None)
    if not callable(fn):
        return []
    try:
        elements = fn(selector, timeout=timeout)
    except TypeError:
        try:
            elements = fn(selector)
        except Exception:
            return []
    except Exception:
        return []
    try:
        return [e for e in (elements or []) if e]
    except Exception:
        return []


def _dom_first(scope, group, timeout: float = 0.5):
    for selector in group or ():
        element = _dom_ele(scope, selector, timeout)
        if element is not None:
            return element
    return None


def _dom_text(element) -> str:
    if element is None:
        return ""
    try:
        return _clean_text(getattr(element, "text", "") or "")
    except Exception:
        return ""


def _dom_attr(element, name: str) -> str:
    if element is None:
        return ""
    for getter in ("attr", "attrs"):
        fn = getattr(element, getter, None)
        if not callable(fn):
            continue
        try:
            value = fn(name)
        except Exception:
            continue
        if value:
            return str(value).strip()
    return ""


def _dom_href(element) -> str:
    href = _dom_attr(element, "href")
    if href:
        return href
    try:
        link = getattr(element, "link", "") or ""
    except Exception:
        return ""
    return str(link).strip()


def _dom_outer_html(element) -> str:
    for getter in ("html", "outer_html"):
        try:
            value = getattr(element, getter, "")
        except Exception:
            continue
        if isinstance(value, str) and value:
            return value
    return ""


def _job_from_dom_card(card, *, base_url: str = "") -> dict:
    job = _empty_job()
    card_text = _dom_text(card)

    link_el = _dom_first(card, S.LIST["link"])
    href = _dom_href(link_el)

    title = _dom_text(_dom_first(card, S.LIST["title"]))
    if not title:
        title = _dom_text(link_el)
    job["title"] = _clean_text(title)

    job_id = _dom_attr(card, "data-jobid") or _dom_attr(card, "data-job-id") or _dom_attr(
        card, "data-number"
    )
    job_id = extract_job_id(job_id) or job_id or extract_job_id(href)
    if not job_id:
        job_id = extract_job_id(_dom_outer_html(card))
    job["job_id"] = job_id
    job["link"] = normalize_link(_abs_url(href, base_url))

    job["company"] = _dom_text(_dom_first(card, S.LIST["company"]))
    salary = _dom_text(_dom_first(card, S.LIST["salary"])) or _guess_salary(card_text)
    job["salary"] = normalize_salary(salary)

    city_raw = _dom_text(_dom_first(card, S.LIST["city"])) or _guess_city(card_text)
    city, district = _split_city(city_raw)
    job["city"] = city
    job["district"] = district or _dom_text(_dom_first(card, S.LIST["district"]))
    job["experience"] = normalize_experience(_dom_text(_dom_first(card, S.LIST["experience"])))
    job["degree"] = normalize_degree(_dom_text(_dom_first(card, S.LIST["degree"])))
    job["welfare"] = _join_labels(_dom_text(_dom_first(card, S.LIST["tags"])))
    return job


def parse_list_dom(page, *, base_url: str = "") -> list[dict]:
    """DrissionPage 页面对象 → 职位列表（公开别名）。

    传 HTML 字符串时退化成 `parse_job_list`：这样离线夹具、`page.html`
    落盘文件都能走同一个入口，不必为了测试去构造假的 page 对象。
    """
    if not _is_dom(page):
        return parse_job_list(page, base_url=base_url)
    # 真实搜索页的职位在 __INITIAL_STATE__ 里，DOM 卡片选择器会漏；先读整页 HTML。
    try:
        markup = getattr(page, "html", "")
        if isinstance(markup, str) and markup:
            jobs = parse_job_list(markup, base_url=base_url)
            if jobs:
                return jobs
    except Exception:
        pass
    try:
        container = _dom_first(page, S.LIST["container"])
        scope = container if container is not None else page
        cards: list = []
        for selector in S.LIST["card"]:
            cards = _dom_eles(scope, selector)
            if cards:
                break
        if not cards:
            cards = _dom_eles(page, "css:a[href*='jobs.zhaopin.com']") or _dom_eles(
                page, "css:a[href*='jobdetail']"
            )
        jobs: list[dict] = []
        for card in cards:
            try:
                job = _job_from_dom_card(card, base_url=base_url)
            except Exception:
                continue
            if job.get("title") or job.get("link") or job.get("job_id"):
                jobs.append(job)
        return _dedupe_jobs(jobs)
    except Exception:
        return []


def _list_from_dom(page, *, base_url: str = "") -> list[dict]:
    return parse_list_dom(page, base_url=base_url)


def parse_detail_dom(page) -> dict:
    """DrissionPage 页面对象 → 详情字典（公开别名）。

    传 HTML 字符串时退化成 `parse_job_detail`，理由同 `parse_list_dom`。
    """
    if not _is_dom(page):
        return parse_job_detail(page)
    try:
        markup = getattr(page, "html", "")
        if isinstance(markup, str) and markup:
            detail = parse_job_detail(markup)
            if _has_content(detail):
                return detail
    except Exception:
        pass
    try:
        detail = _empty_detail()
        detail["title"] = _dom_text(_dom_first(page, S.DETAIL["title"]))
        detail["salary"] = normalize_salary(_dom_text(_dom_first(page, S.DETAIL["salary"])))
        detail["company"] = _dom_text(_dom_first(page, S.DETAIL["company"]))
        company_link = _dom_first(page, S.DETAIL["company_url"])
        if company_link is not None:
            detail["company_url"] = normalize_link(_abs_url(_dom_href(company_link)))
        detail["company_info"] = _dom_text(_dom_first(page, S.DETAIL["company_info"]))
        city_raw = _dom_text(_dom_first(page, S.DETAIL["city"]))
        city, district = _split_city(city_raw)
        detail["city"] = city
        detail["district"] = district or _dom_text(_dom_first(page, S.DETAIL["district"]))
        detail["degree"] = normalize_degree(_dom_text(_dom_first(page, S.DETAIL["degree"])))
        detail["experience"] = normalize_experience(
            _dom_text(_dom_first(page, S.DETAIL["experience"]))
        )
        detail["welfare"] = _join_labels(_dom_text(_dom_first(page, S.DETAIL["welfare"])))

        jd_text = _dom_text(_dom_first(page, S.DETAIL["jd"]))
        req_text = _dom_text(_dom_first(page, S.DETAIL["requirement"]))
        if jd_text:
            jd, requirement = split_jd(jd_text)
            detail["jd"] = jd
            detail["requirement"] = req_text or requirement
        elif req_text:
            detail["requirement"] = req_text

        detail["hr_name"] = _dom_text(_dom_first(page, S.DETAIL["hr_name"]))
        detail["hr_title"] = _dom_text(_dom_first(page, S.DETAIL["hr_title"]))
        detail["hr_active"] = _dom_text(_dom_first(page, S.DETAIL["hr_active"]))
        detail["apply_button"] = _dom_text(_dom_first(page, S.DETAIL["apply_button"]))

        if _dom_first(page, S.DETAIL["chat_input"]) is not None:
            detail["can_chat"] = True
        elif detail["apply_button"]:
            detail["can_chat"] = bool(
                re.search(r"沟通|聊一聊|立即沟通", detail["apply_button"])
            )
        if _dom_first(page, S.DETAIL["upload_resume"]) is not None:
            detail["upload_entry"] = "yes"
        if _dom_first(page, S.DETAIL["applied_flag"]) is not None:
            detail["applied"] = True

        job_id = _dom_attr(page, "data-number") or extract_job_id(_dom_outer_html(page))
        detail["job_id"] = job_id
        try:
            detail["link"] = normalize_link(str(getattr(page, "url", "") or ""))
        except Exception:
            detail["link"] = ""
        return detail if _has_content(detail) else {}
    except Exception:
        return {}


def _detail_from_dom(page) -> dict:
    return parse_detail_dom(page)


# ---------------------------------------------------------------------------
# 详情 → JOB_FIELDS
# ---------------------------------------------------------------------------
def detail_to_job_fields(detail: dict) -> dict:
    """详情解析结果 → ``JOB_FIELDS`` 子集（供 crawler 合并进 CSV 行）。"""
    if not isinstance(detail, dict) or not detail:
        return {}
    jd = _clean_text(detail.get("jd"))
    requirement = _clean_text(detail.get("requirement"))
    if jd and requirement:
        merged_jd = jd + "\n" + requirement
    else:
        merged_jd = jd or requirement
    out = {
        "job_id": _clean_text(detail.get("job_id")),
        "title": _clean_text(detail.get("title")),
        "company": _clean_text(detail.get("company")),
        "company_url": normalize_link(detail.get("company_url") or ""),
        "salary": normalize_salary(detail.get("salary")),
        "city": _clean_text(detail.get("city")),
        "district": _clean_text(detail.get("district")),
        "degree": normalize_degree(detail.get("degree")),
        "experience": normalize_experience(detail.get("experience")),
        "job_type": _clean_text(detail.get("job_type")),
        "scale": _clean_text(detail.get("scale")),
        "industry": _clean_text(detail.get("industry")),
        "skills": _join_labels(detail.get("skills")),
        "welfare": _join_labels(detail.get("welfare")),
        "hr_name": _clean_text(detail.get("hr_name")),
        "hr_title": _clean_text(detail.get("hr_title")),
        "hr_active": _clean_text(detail.get("hr_active")),
        "link": normalize_link(detail.get("link") or ""),
        "detail_jd": merged_jd,
        "company_info": _clean_text(detail.get("company_info")),
    }
    return out


def merge_detail_into_job(job: dict, detail: dict) -> dict:
    """把详情结果合并进列表行：**只填空值，不覆盖列表里已有的值**。"""
    merged = dict(job or {})
    for field, value in detail_to_job_fields(detail).items():
        if field not in merged:
            merged[field] = value
            continue
        if not _clean_text(merged.get(field)) and _clean_text(value):
            merged[field] = value
    return merged

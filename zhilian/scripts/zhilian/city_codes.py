# -*- coding: utf-8 -*-
"""智联招聘城市编码（``jl`` / ``cityId`` 参数）与城市 URL 名。

数据来源与可信度分级
--------------------
**已核实（24 个）** —— ``CITY_CODES``
    编码取自 Apify「Zhaopin Scraper」actor 的 input schema 里的
    ``city.enum`` / ``city.enumTitles`` 成对枚举（2026-12-01 实读
    https://apify.com/solidcode/zhaopin-scraper/api/openapi ，
    23 个城市码与中文名一一对应，顺序一致）；其中
    北京/上海/深圳/广州/天津/武汉/西安/成都/大连/南京/苏州/杭州 这 12 个
    另与 2019 年流传的智联 ``jl`` 参数表交叉一致；
    ``杭州=653`` 还由 2026-12-01 实测的详情接口回包
    （``positionWorkCity=杭州``、``positionCityId=653``）直接印证。
    ``全国=489`` 来自同一份 2019 年参数表，并与另一 actor 的 city 枚举一致。

**待实测确认（编码未知）** —— ``CITY_CODES_PENDING``
    这些城市的**编码我们还没有可信来源**，因此值一律留空 ``""``。
    宁可为空，也不编一个看起来像的 3 位数：错误的 ``jl`` 会静默返回别的城市
    的岗位，比解析失败危险得多。
    补齐方法（登录态浏览器里做，一次可补一批）：
      1. 打开 ``https://sou.zhaopin.com/``，用城市选择器切到目标城市；
      2. 地址栏会变成 ``…/sou/jl<编码>/…``（或 URL 里出现 ``jl=<编码>``），
         记下这个编码；
      3. 用它请求一次搜索结果，确认返回岗位的城市确实是目标城市（**必须回验**，
         不要只看 URL）；
      4. 把 ``"城市": "编码"`` 从 PENDING 挪到 CITY_CODES，并在本注释里补一句来源。
    省会和主要城市优先补齐，见 ``docs/zhilian-site-contract.md`` 末尾清单。

对外 API
--------
``normalize_city(name) -> str``
    中文城市名 → 智联城市编码；**未知或编码待确认时返回空串 ``""``**。
    调用方必须把 ``""`` 当作「不知道」处理（例如回退到按城市名搜、或跳过该城市），
    绝不能把空串拼进 ``jl=`` 参数。
``resolve_city(name) -> str``
    ``normalize_city`` 的别名（供 infer_params 等模块使用，签名稳定）。
``city_url_name(name) -> str``
    中文城市名 → 智联城市频道 URL 里的拼音 slug（``www.zhaopin.com/<slug>/``）。
    ``杭州 → "hangzhou"``（已由实测的 ``//www.zhaopin.com/hangzhou/`` 印证）；
    未知城市回退为去掉空白的原名。
"""

from __future__ import annotations

__all__ = [
    "CITY_CODES",
    "CITY_CODES_PENDING",
    "CITY_PINYIN",
    "NATIONAL_CITY_CODE",
    "normalize_city",
    "resolve_city",
    "resolve_city_pair",
    "city_url_name",
    "city_display_name",
    "is_known_city",
    "has_verified_code",
    "pending_cities",
]

#: 「全国 / 不限」对应的城市编码（搜索时不限城市）。
NATIONAL_CITY_CODE = "489"

#: 中文城市名 → 智联城市编码。**只放已核实的编码**（见模块 docstring）。
CITY_CODES: dict[str, str] = {
    # --- 全国 ---
    "全国": NATIONAL_CITY_CODE,
    "不限": NATIONAL_CITY_CODE,
    # --- 一线 ---
    "北京": "530",
    "上海": "538",
    "深圳": "765",
    "广州": "763",
    # --- 直辖市 ---
    "天津": "531",
    "重庆": "551",
    # --- 新一线 / 主要城市 ---
    "杭州": "653",
    "成都": "801",
    "武汉": "736",
    "西安": "854",
    "南京": "635",
    "苏州": "639",
    "无锡": "636",
    "宁波": "654",
    "长沙": "749",
    "郑州": "719",
    "青岛": "703",
    "济南": "702",
    "沈阳": "599",
    "大连": "600",
    "长春": "613",
    "哈尔滨": "622",
    "厦门": "682",
    "福州": "681",
}

#: 编码待实测确认的城市。值恒为 ``""``（见模块 docstring 的补齐方法）。
CITY_CODES_PENDING: dict[str, str] = {
    # --- 省会 / 自治区首府 ---
    "石家庄": "",
    "太原": "",
    "呼和浩特": "",
    "合肥": "",
    "南昌": "",
    "南宁": "",
    "海口": "",
    "贵阳": "",
    "昆明": "",
    "拉萨": "",
    "兰州": "",
    "西宁": "",
    "银川": "",
    "乌鲁木齐": "",
    # --- 其他主要城市 ---
    "东莞": "",
    "佛山": "",
    "珠海": "",
    "中山": "",
    "惠州": "",
    "汕头": "",
    "湛江": "",
    "江门": "",
    "温州": "",
    "嘉兴": "",
    "绍兴": "",
    "金华": "",
    "台州": "",
    "泉州": "",
    "烟台": "",
    "潍坊": "",
    "常州": "",
    "南通": "",
    "徐州": "",
    "洛阳": "",
    "唐山": "",
    "保定": "",
    "廊坊": "",
    "芜湖": "",
    "绵阳": "",
    "桂林": "",
    "柳州": "",
    "三亚": "",
    "遵义": "",
    "包头": "",
    "鄂尔多斯": "",
    "吉林": "",
    "大庆": "",
    "鞍山": "",
    "株洲": "",
    "宜昌": "",
    "襄阳": "",
}

#: 中文城市名 → 城市频道拼音 slug（``www.zhaopin.com/<slug>/``）。
#: 拼音本身是确定性的，不存在「待确认」问题；只有 slug 是否与站点实际路由一致
#: 需要抽查（``hangzhou`` 已由实测回包印证，其余按同一规则推断）。
CITY_PINYIN: dict[str, str] = {
    "全国": "quanguo",
    "不限": "quanguo",
    "北京": "beijing",
    "上海": "shanghai",
    "广州": "guangzhou",
    "深圳": "shenzhen",
    "天津": "tianjin",
    "重庆": "chongqing",
    "杭州": "hangzhou",
    "成都": "chengdu",
    "武汉": "wuhan",
    "西安": "xian",
    "南京": "nanjing",
    "苏州": "suzhou",
    "无锡": "wuxi",
    "宁波": "ningbo",
    "长沙": "changsha",
    "郑州": "zhengzhou",
    "青岛": "qingdao",
    "济南": "jinan",
    "沈阳": "shenyang",
    "大连": "dalian",
    "长春": "changchun",
    "哈尔滨": "haerbin",
    "厦门": "xiamen",
    "福州": "fuzhou",
    "石家庄": "shijiazhuang",
    "太原": "taiyuan",
    "呼和浩特": "huhehaote",
    "合肥": "hefei",
    "南昌": "nanchang",
    "南宁": "nanning",
    "海口": "haikou",
    "贵阳": "guiyang",
    "昆明": "kunming",
    "拉萨": "lasa",
    "兰州": "lanzhou",
    "西宁": "xining",
    "银川": "yinchuan",
    "乌鲁木齐": "wulumuqi",
    "东莞": "dongguan",
    "佛山": "foshan",
    "珠海": "zhuhai",
    "中山": "zhongshan",
    "惠州": "huizhou",
    "汕头": "shantou",
    "湛江": "zhanjiang",
    "江门": "jiangmen",
    "温州": "wenzhou",
    "嘉兴": "jiaxing",
    "绍兴": "shaoxing",
    "金华": "jinhua",
    "台州": "taizhou",
    "泉州": "quanzhou",
    "烟台": "yantai",
    "潍坊": "weifang",
    "常州": "changzhou",
    "南通": "nantong",
    "徐州": "xuzhou",
    "洛阳": "luoyang",
    "唐山": "tangshan",
    "保定": "baoding",
    "廊坊": "langfang",
    "芜湖": "wuhu",
    "绵阳": "mianyang",
    "桂林": "guilin",
    "柳州": "liuzhou",
    "三亚": "sanya",
    "遵义": "zunyi",
    "包头": "baotou",
    "鄂尔多斯": "eerduosi",
    "吉林": "jilin",
    "大庆": "daqing",
    "鞍山": "anshan",
    "株洲": "zhuzhou",
    "宜昌": "yichang",
    "襄阳": "xiangyang",
}

#: 归一化时会被剥掉的行政区后缀（长后缀在前，避免「自治区」被切成「自治」）。
_SUFFIXES: tuple[str, ...] = (
    "特别行政区",
    "自治区",
    "自治州",
    "地区",
    "省",
    "市",
)

#: 视为「不限城市」的别名。
_NATIONAL_ALIASES: frozenset[str] = frozenset(
    {"全国", "不限", "全部", "所有", "任意", "all", "any", "china", "中国"}
)


def city_display_name(name: str) -> str:
    """把用户/模型给的城市名归一成 ``CITY_CODES`` 里的键形态。

    ``"杭州市"`` / ``" 杭州 "`` / ``"杭州"`` → ``"杭州"``；
    ``"内蒙古自治区"`` → ``"内蒙古"``；空输入 → ``""``。
    不做编码查询，纯字符串归一。
    """
    s = str(name or "").strip()
    if not s:
        return ""
    if s.lower() in _NATIONAL_ALIASES:
        return "全国"
    # 去掉内部的空白（"乌 鲁 木齐"）
    s = "".join(s.split())
    changed = True
    while changed:
        changed = False
        for suf in _SUFFIXES:
            if len(s) > len(suf) and s.endswith(suf):
                s = s[: -len(suf)]
                changed = True
    return s


def normalize_city(name: str) -> str:
    """中文城市名 → 智联城市编码（``jl`` / ``cityId`` 的值）。

    * 已核实城市：返回 3 位编码，如 ``"杭州"`` → ``"653"``；
    * ``"全国"/"不限"``：返回 ``"489"``；
    * 编码待实测确认的城市、以及完全不认识的城市：返回 ``""``。

    调用方必须把 ``""`` 当作「不知道这个城市的编码」处理，不要把空串拼进 URL。
    """
    key = city_display_name(name)
    if not key:
        return ""
    code = CITY_CODES.get(key)
    if code:
        return code
    # 兼容用户直接传编码（"653" / "jl653"）
    raw = str(name or "").strip()
    if raw.isdigit() and raw in set(CITY_CODES.values()):
        return raw
    if raw.lower().startswith("jl") and raw[2:].isdigit():
        return raw[2:]
    return ""


def resolve_city(name: str) -> str:
    """``normalize_city`` 的稳定别名：城市名 → 编码，未知返回 ``""``。"""
    return normalize_city(name)


def resolve_city_pair(name_or_code) -> tuple[str, str]:
    """``(城市名, 编码)`` 二元组版本，对应 task 描述里的 ``resolve_city(name_or_code)``。

    与 :func:`resolve_city` 的区别只在返回值形状：那个返回编码字符串（crawler /
    materials 已按字符串对接），这个返回二元组，方便一次性拿到归一后的城市名。

    * ``"杭州市"`` → ``("杭州", "653")``
    * ``"653"`` / ``"jl653"`` → ``("杭州", "653")``
    * 编码待确认的城市 → ``("合肥", "")``
    * 不认识的城市 → ``(归一后的名字, "")``
    """
    raw = str(name_or_code or "").strip()
    code = normalize_city(raw)
    if code and (raw.isdigit() or raw.lower().startswith("jl")):
        # 传进来的是编码：反查城市名（编码唯一，但「全国/不限」共用一个，取第一个）
        for city, value in CITY_CODES.items():
            if value == code:
                return city, code
        return "", code
    return city_display_name(raw), code


def city_url_name(name: str) -> str:
    """中文城市名 → 智联城市频道 slug（``www.zhaopin.com/<slug>/``）。

    已知城市返回拼音（``"杭州"`` → ``"hangzhou"``）；
    未知城市回退为去掉空白的原名（``"某某市"`` → ``"某某"``），
    保证函数永远返回非空字符串（输入非空时），不会抛异常。
    """
    key = city_display_name(name)
    if not key:
        return ""
    slug = CITY_PINYIN.get(key)
    if slug:
        return slug
    return key


def is_known_city(name: str) -> bool:
    """城市名是否被本模块认识（含编码待确认的城市）。"""
    key = city_display_name(name)
    return bool(key) and (key in CITY_CODES or key in CITY_CODES_PENDING)


def has_verified_code(name: str) -> bool:
    """城市名是否有**已核实**的编码（即 ``normalize_city`` 会返回非空）。"""
    return bool(normalize_city(name))


def pending_cities() -> tuple[str, ...]:
    """返回编码仍待实测确认的城市名（按字母序稳定输出）。"""
    return tuple(sorted(CITY_CODES_PENDING))

# -*- coding: utf-8 -*-
"""智联招聘（zhaopin.com）页面选择器契约 —— 单一事实来源。

本文件是整个项目里**唯一**允许出现选择器的地方。crawler / delivery 一律通过
``selectors.LIST`` / ``selectors.DETAIL`` / ``selectors.LOGIN`` / ``selectors.DELIVERY``
取用，不要在别处硬编码 CSS 或 XPath。

依据
----
* ``sou.zhaopin.com`` 搜索结果页、``www.zhaopin.com/jobdetail/…`` 与
  ``jobs.zhaopin.com/<jobId>.htm`` 详情页的公开页面结构；
* 2026-12-01 实测的「腾讯云 EdgeOne 安全验证」挑战页原始 HTML（见 ``LOGIN`` 中
  标 ``# 实测`` 的条目，那些是逐字来自真实响应体的，不是猜的）；
* 2026-12-01 实测的详情 JSON 接口
  ``https://fe-api.zhaopin.com/c/i/jobs/position-detail-new?number=<jobId>``
  （键名见 ``docs/zhilian-site-contract.md``，parsers 走 JSON 分支时使用）。

诚实性声明
----------
标 ``# 待实测确认`` 的条目**尚未**在真实登录态页面里核对过：它们是根据公开可见的
页面文本形态、智联历史版本类名、以及同类站点命名习惯给出的「最可能有效」的候选。
解析器必须容忍这些选择器**全部落空**（落空时返回空值，绝不抛异常）。任何标了
``# 实测`` 的条目才可以说「已验证」。

约定
----
* 每个字段的值都是 ``tuple[str, ...]``：按顺序尝试，先命中先用，命中即止。
* 选择器写法见下方 ``split_selector`` 的说明。
"""

from __future__ import annotations

__all__ = [
    "LOGIN",
    "LIST",
    "DETAIL",
    "DELIVERY",
    "chat_button",
    "online_resume",
    "submit_button",
    "sent_message",
    "captcha_flag",
    "file_input",
    "DESCRIBE",
    "split_selector",
    "all_groups",
    "text_selector",
]


# ---------------------------------------------------------------------------
# 选择器语法
# ---------------------------------------------------------------------------
#   "css:…"   CSS 子集：标签 / #id / .class / [attr] / [attr=v] / [attr*=v]
#             / [attr^=v] / [attr$=v]，支持用空格表示的后代组合
#             （例："css:div.joblist-box a.joblist-box__item__title"）
#   "xpath:…" 极简 XPath 子集，只支持下面四种形态：
#             //tag[contains(text(),"串")]  //tag[contains(@attr,"串")]
#             //tag[@attr="值"]             //tag[@attr]
#             （"*" 可代替 tag）。其它 XPath 一律视为不匹配，不报错。
#   其它      纯文本 —— 命中「自身可见文字包含该串」的最内层元素。
#
# 之所以只支持子集：解析器只用标准库实现（见 parsers.py 的 _select），
# 不引入 lxml/bs4。写选择器时请只用上面的形态。

CSS_PREFIX = "css:"
XPATH_PREFIX = "xpath:"


def split_selector(selector: str) -> tuple[str, str]:
    """把选择器拆成 ``(kind, expr)``，kind ∈ {"css", "xpath", "text"}。"""
    s = (selector or "").strip()
    low = s.lower()
    if low.startswith(CSS_PREFIX):
        return "css", s[len(CSS_PREFIX):].strip()
    if low.startswith(XPATH_PREFIX):
        return "xpath", s[len(XPATH_PREFIX):].strip()
    return "text", s


def text_selector(text: str) -> str:
    """把一段可见文字包成「按文字匹配」的选择器。"""
    return str(text or "").strip()


# ---------------------------------------------------------------------------
# LOGIN —— 登录态 / 验证码判定
# ---------------------------------------------------------------------------
# 判定顺序建议（crawler 成员照此实现，避免每步都做昂贵的元素查询）：
#   1) 先看 URL：命中 url_captcha → 判定「被风控」，立刻停下等人工；
#      命中 url_login → 判定「未登录」；
#   2) 再看 cookie：命中 cookie_captcha → 说明刚过 EdgeOne 挑战（不等于已登录）；
#      命中 cookie_logged_in 中任意一个 → 倾向「已登录」；
#   3) 最后看元素：el_logged_in 命中 → 已登录；el_login_button 命中 → 未登录；
#   4) 三者都判不出来时**默认按已登录处理**（沿用 BOSS 版
#      ``boss_crawler/auth.py:check_login_status`` 的做法：宁可多抓一页，也不要
#      在用户已经登录时误报「请登录」而打断自动化）。
LOGIN: dict[str, tuple[str, ...]] = {
    # --- 已登录 cookie 名（待实测确认：智联登录态 cookie 名会随版本变化） ---
    "cookie_logged_in": (
        "zp_token",
        "x-zp-client-id",
        "login",
        "atoken",
        "zhaopin_session",
    ),
    # --- 风控 / 验证码 cookie（实测：EdgeOne 挑战通过后由 JS 写入） ---
    "cookie_captcha": (
        "EO-Bot-Captcha-Token",  # 实测：挑战页 JS 里 key="EO-Bot-Captcha-Token="
    ),
    # --- URL 子串：已登录后的常见路径（待实测确认） ---
    "url_logged_in": (
        "/user/",
        "/resume/",
        "/chat/",
        "/geek/",
        "/c/resume",
    ),
    # --- URL 子串：未登录 / 登录页（待实测确认） ---
    "url_login": (
        "login.zhaopin.com",
        "passport.zhaopin.com",
        "/login",
        "/signin",
    ),
    # --- URL 子串：风控拦截页 ---
    "url_captcha": (
        "security-check",
        "captcha",
        "verify",
        "security verification",  # 实测：挑战页 <title>Security Verification</title>
    ),
    # --- 元素：已登录标志（待实测确认） ---
    "el_logged_in": (
        "css:.user-info",
        "css:.zp-user",
        "css:[class*='userName']",
        "css:.header-user",
        "xpath://*[contains(text(),'我的简历')]",
        "xpath://*[contains(text(),'退出登录')]",
    ),
    # --- 元素：未登录标志（待实测确认） ---
    "el_login_button": (
        "css:.login-btn",
        "css:[class*='loginBtn']",
        "css:.header-login",
        "xpath://*[contains(text(),'登录/注册')]",
        "xpath://*[contains(text(),'立即登录')]",
    ),
    # --- 元素：验证码 / 安全验证（前 3 条实测自 EdgeOne 挑战页原始 HTML） ---
    "el_captcha": (
        "css:#captcha",                       # 实测：<div class="c" id="captcha"></div>
        "css:script[src*='TEOCaptchaWidget']",  # 实测：<script src="https://captcha.eo.gtimg.com/TEOCaptchaWidget.js">
        "xpath://*[contains(text(),'Security Verification')]",  # 实测：挑战页 <h1>
        "xpath://*[contains(text(),'正在验证连接安全性')]",       # 实测：挑战页 <p id="tip">
        "css:.geetest_panel",
        "css:.yidun_panel",
        "xpath://*[contains(text(),'请完成验证')]",
        "xpath://*[contains(text(),'拖动滑块')]",
        # 下面三条是 2026-12-01 追加的兜底：EdgeOne 的 widget 会把自己挂进一个
        # 带 teocaptcha 字样的容器，部分版本用 iframe 承载（待实测确认容器名）。
        "css:[class*='teocaptcha']",
        "css:iframe[src*='captcha']",
        "css:[class*='captcha-container']",
    ),
}


# ---------------------------------------------------------------------------
# LIST —— 搜索结果列表页
# ---------------------------------------------------------------------------
LIST: dict[str, tuple[str, ...]] = {
    # 列表容器：找不到时解析器退化为「整页找职位链接」，不会失败。
    "container": (
        "css:.joblist-box",
        "css:.positionlist",
        "css:.search-list",
        "css:.job-list",
        "css:[class*='joblist']",
    ),
    # 单张卡片（多套兜底：主类名 → 旧类名 → 带 jobid 属性的任意 div）
    "card": (
        "css:.joblist-box__item",
        "css:.joblist-box__item__wrapper",
        "css:.job-item",
        "css:.positionlist__item",
        "css:div[data-jobid]",
        "css:div[data-job-id]",
    ),
    # 职位标题（通常就是详情链接本身）
    "title": (
        "css:a.joblist-box__item__title",
        "css:.joblist-box__item__title",
        "css:.job-title",
        "css:.iteminfo__line1__jobname",
        "css:h3 a",
        "css:a[href*='jobdetail']",
        "css:a[href*='jobs.zhaopin.com']",
    ),
    # 公司名
    "company": (
        "css:.joblist-box__item__company",
        "css:.company-name",
        "css:.iteminfo__line2__compname",
        "css:[class*='companyName']",
        "css:[class*='company']",
    ),
    # 薪资（智联会脱敏成 "**-**元"，解析器会归一成空串）
    "salary": (
        "css:.joblist-box__item__salary",
        "css:.salary",
        "css:.iteminfo__line1__salary",
        "css:[class*='salary']",
    ),
    # 城市 / 区域（常见形态："杭州·西湖区" 或 "北京 石景山 苹果园"）
    "city": (
        "css:.joblist-box__item__city",
        "css:.city",
        "css:.iteminfo__line3__city",
        "css:[class*='city']",
    ),
    # 区域/商圈（与 city 同容器时由解析器按分隔符切开）
    "district": (
        "css:.joblist-box__item__district",
        "css:.district",
        "css:.area",
    ),
    # 经验
    "experience": (
        "css:.joblist-box__item__exp",
        "css:.exp",
        "css:[class*='workingExp']",
        "css:[class*='experience']",
        "css:[class*='exp']",
    ),
    # 学历
    "degree": (
        "css:.joblist-box__item__edu",
        "css:.edu",
        "css:[class*='education']",
        "css:[class*='degree']",
        "css:[class*='edu']",
    ),
    # 福利/技能标签（列表页把它们拼成一段文字）
    "tags": (
        "css:.joblist-box__item__welfare",
        "css:.welfare",
        "css:.tags",
        "css:[class*='label']",
    ),
    # 详情链接
    "link": (
        "css:a[href*='jobs.zhaopin.com']",
        "css:a[href*='jobdetail']",
        "css:a[href*='/job/']",
        "css:a[href]",
    ),
    # job_id 提取规则（解析器优先用正则扫 href / 卡片 HTML，这里是属性兜底）
    "job_id": (
        "css:[data-jobid]",
        "css:[data-job-id]",
        "css:[data-number]",
    ),
}


# ---------------------------------------------------------------------------
# DETAIL —— 职位详情页
# ---------------------------------------------------------------------------
DETAIL: dict[str, tuple[str, ...]] = {
    "container": (
        "css:.job-detail",
        "css:.job-summary",
        "css:.summary-plane",
        "css:.position-detail",
    ),
    "title": (
        "css:.job-detail__jobname",
        "css:h1.job-name",
        "css:.summary-plane__title",
        "css:h1",
        "css:h2",
    ),
    "salary": (
        "css:.job-detail__salary",
        "css:.summary-plane__salary",
        "css:[class*='salary']",
    ),
    "company": (
        "css:.company-info__name",
        "css:.company-name",
        "css:[class*='companyName']",
    ),
    "company_url": (
        "css:.company-info a[href*='company.zhaopin.com']",
        "css:a[href*='company.zhaopin.com']",
    ),
    # 公司信息段落（规模/行业/简介）
    "company_info": (
        "css:.company-info__detail",
        "css:.company-info",
        "css:.company-description",
        "css:[class*='companyIntro']",
    ),
    "city": (
        "css:.job-detail__info--city",
        "css:[class*='city']",
    ),
    "district": (
        "css:.job-detail__info--district",
        "css:.work-address",
    ),
    "degree": (
        "css:.job-detail__info--edu",
        "css:[class*='education']",
    ),
    "experience": (
        "css:.job-detail__info--exp",
        "css:[class*='workingExp']",
    ),
    # 岗位职责正文（注意：智联历史类名把 description 拼成 describtion，两个都留）
    "jd": (
        "css:.describtion__detail-content",
        "css:.description__detail-content",
        "css:.job-detail__content",
        "css:.job-sec-text",
        "css:[class*='jobDesc']",
    ),
    # 任职要求（有的页面与职责同容器、有的单独一块；解析器会按小标题再切一次）
    "requirement": (
        "css:.requirement__detail-content",
        "css:.job-detail__requirement",
        "css:[class*='requirement']",
    ),
    "welfare": (
        "css:.welfare__list",
        "css:.job-detail__welfare",
        "css:[class*='welfare']",
    ),
    # HR 信息
    "hr_name": (
        "css:.staff-name",
        "css:.job-detail__staff .staff-name",
        "css:[class*='staffName']",
    ),
    "hr_title": (
        "css:.staff-info",
        "css:.staff-title",
        "css:[class*='staffJob']",
    ),
    # HR 活跃状态（"在线"/"今日回复50+次"/"2小时前活跃"）
    "hr_active": (
        "css:.staff-online",
        "css:.staff-state",
        "css:[class*='online']",
        "css:[class*='activeTime']",
    ),
    # 投递按钮文案（两种路径：一键投递 vs IM 沟通）
    "apply_button": (
        "css:.btn-apply",
        "css:button[class*='apply']",
        "css:a[class*='apply']",
        "css:.a-button.a--bordered.a--filled",
        "xpath://*[contains(text(),'立即申请')]",
        "xpath://*[contains(text(),'立即投递')]",
        "xpath://*[contains(text(),'继续沟通')]",
        "xpath://*[contains(text(),'聊一聊')]",
    ),
    # IM 输入框 / 发送按钮（存在即说明「可沟通」）
    "chat_input": (
        "css:.im-sender__input",
        "css:.chat-input textarea",
        "css:textarea[class*='chat']",
        "css:.im-input textarea",
        "css:.message-input textarea",
        "css:textarea",
    ),
    "chat_send": (
        "css:.im-sender__send-btn",
        "css:.chat-send",
        "css:button[class*='send']",
        "xpath://*[contains(text(),'发送')]",
    ),
    # 上传简历入口
    "upload_resume": (
        "css:input[type='file']",
        "css:.upload-resume",
        "css:[class*='upload']",
        "xpath://*[contains(text(),'上传简历')]",
    ),
    # 投递成功后的「继续沟通」，可直接进入 IM 发定制招呼语
    "chat_continue": (
        "xpath://*[contains(text(),'继续沟通')]",
        "xpath://*[contains(text(),'和TA聊聊')]",
    ),
    # 成功弹窗（比「已投递」标记更及时）
    "success_toast": (
        "xpath://*[contains(text(),'已向对方发送简历和打招呼语')]",
        "xpath://*[contains(text(),'已向对方发送简历和招呼语')]",
        "xpath://*[contains(text(),'投递成功')]",
    ),
    # 已投递标志（避免重复投递）
    "applied_flag": (
        "xpath://*[contains(text(),'已投递')]",
        "xpath://*[contains(text(),'已申请')]",
        "css:.applied",
    ),
    "link": (
        "css:link[rel='canonical']",
        "css:meta[property='og:url']",
    ),
    "job_id": (
        "css:[data-number]",
        "css:[data-jobid]",
    ),
}


# ---------------------------------------------------------------------------
# DELIVERY —— 投递 / IM 沟通的**动作元素**（delivery 成员使用）
# ---------------------------------------------------------------------------
# 与 DETAIL 的分工：DETAIL 回答「这个页面有什么信息」，DELIVERY 回答「点哪里、
# 填哪里、怎么确认已经发生」。delivery 的典型序列是：
#   1) chat_button 命中 → 点开沟通面板 → chat_input 填 → chat_send 点 → 用
#      sent_message 回读「我这条真的发出去了」；
#   2) 否则 apply_button 命中 → 弹窗里选 online_resume → submit_button 提交；
#   3) 任何一步之前/之后都要先查 captcha_flag，命中就停下等人工。
# 在线简历弹窗和「继续沟通」的主要选择器来自联机记录。
DELIVERY: dict[str, tuple[str, ...]] = {
    "apply_button": (
        "css:.btn-apply",
        "css:.a-button.a--bordered.a--filled",
        "xpath://a[contains(text(),'立即投递')]",
        "xpath://a[contains(text(),'立即申请')]",
        "xpath://button[contains(text(),'立即投递')]",
        "xpath://button[contains(text(),'立即申请')]",
    ),
    # 沟通入口按钮（与 DETAIL.chat_input 分开：先点开，才谈得上填）
    "chat_button": (
        "css:.btn-chat",
        "css:button[class*='chat']",
        "css:a[class*='chat']",
        "css:[class*='communicate']",
        "css:[class*='liaotian']",
        "xpath://button[contains(text(),'立即沟通')]",
        "xpath://button[contains(text(),'继续沟通')]",
        "xpath://button[contains(text(),'聊一聊')]",
        "xpath://*[contains(text(),'和TA聊聊')]",
    ),
    "chat_input": DETAIL["chat_input"][:-1],  # 排除详情解析用的全页 textarea 兜底。
    "chat_send": (
        "css:.im-sender__send-btn",
        "css:.chat-send",
    ),
    # 一键投递弹窗里的「在线简历」选项（选项卡或单选框，两种写法都留）
    "online_resume": (
        "css:.a-attachment-select__item--online",
        "css:.resume-tab",
        "css:.online-resume",
        "css:[class*='onlineResume']",
        "css:[class*='resumeItem']",
        "css:[class*='resume-tab']",
        "xpath://*[contains(text(),'在线简历')]",
        "xpath://*[contains(text(),'使用在线简历')]",
        # 最后兜底：role 语义查询。命中面很宽，delivery 应优先用上面的文字匹配，
        # 只有在弹窗内部（而非整页）作用域里才用这两条。
        "css:[role='tab']",
        "css:[role='radio']",
    ),
    # 弹窗内的提交按钮（与列表页 apply_button 区分：那个是「打开弹窗」，这个是「确认」）
    "submit_button": (
        "css:a.a-attachment-select__action-btn__delivery",
        "xpath://a[contains(text(),'投递简历')]",
        "css:.zp-dialog__footer .btn-primary",
        "css:.dialog-footer button[class*='primary']",
        "css:.modal-footer button[class*='confirm']",
        "xpath://button[contains(text(),'确认投递')]",
    ),
    # 自己已发出的消息气泡（回读校验「已发送」，比等接口稳）
    "sent_message": (
        "css:.im-message__bubble--me",
        "css:.chat-message--self",
        "css:.message-item--mine",
        "css:.chat-list__item--right",
        "css:.im-message--right",
        "css:[class*='message'][class*='self']",
    ),
    # 验证码 / 滑块出现标志：任何一步动作前都应先查，命中即停
    "captcha_flag": (
        "css:#captcha",
        "css:[class*='teocaptcha']",
        "css:iframe[src*='captcha']",
        "css:.geetest_panel",
        "css:.yidun_panel",
        "xpath://*[contains(text(),'请完成验证')]",
        "xpath://*[contains(text(),'拖动滑块')]",
        "xpath://*[contains(text(),'Security Verification')]",
        "xpath://*[contains(text(),'验证码')]",
    ),
    # 文件上传入口（IM 发图片附件 / 投递弹窗传简历附件）
    "file_input": (
        "css:input[type='file']",
        "css:.chat-upload input",
        "css:.upload-area input",
        "css:[class*='upload'] input",
    ),
}

#: 上面六个动作元素的**平铺别名**：delivery 可以直接
#: ``from selectors import chat_button`` 而不用记住它们挂在 DELIVERY 下。
chat_button: tuple[str, ...] = DELIVERY["chat_button"]
online_resume: tuple[str, ...] = DELIVERY["online_resume"]
submit_button: tuple[str, ...] = DELIVERY["submit_button"]
sent_message: tuple[str, ...] = DELIVERY["sent_message"]
captcha_flag: tuple[str, ...] = DELIVERY["captcha_flag"]
file_input: tuple[str, ...] = DELIVERY["file_input"]


# ---------------------------------------------------------------------------
# DESCRIBE —— 每个字段对应页面上的什么
# ---------------------------------------------------------------------------
DESCRIBE: dict[str, str] = {
    # LOGIN
    "LOGIN.cookie_logged_in": "登录成功后浏览器里会出现的 cookie 名（任一命中即倾向已登录）",
    "LOGIN.cookie_captcha": "腾讯云 EdgeOne 安全验证通过后写入的 cookie，出现只说明过了风控，不代表已登录",
    "LOGIN.url_logged_in": "已登录状态下才可能出现的 URL 片段（个人中心/简历/沟通）",
    "LOGIN.url_login": "跳转到登录页时 URL 里出现的片段",
    "LOGIN.url_captcha": "被风控拦下时 URL 里出现的片段（security-check / captcha）",
    "LOGIN.el_logged_in": "页面右上角用户区元素，命中即已登录",
    "LOGIN.el_login_button": "页面右上角「登录/注册」按钮，命中即未登录",
    "LOGIN.el_captcha": "安全验证/滑块验证容器，命中即被风控，必须停下等人工",
    # LIST
    "LIST.container": "搜索结果页里包住所有职位卡片的列表容器",
    "LIST.card": "单张职位卡片（一屏 10~20 张）",
    "LIST.title": "卡片里的职位名称，通常同时是详情页链接",
    "LIST.company": "卡片里的公司名称",
    "LIST.salary": "卡片里的薪资文案，如「15K-25K」「8000-15000元·13薪」，脱敏时是「**-**元」",
    "LIST.city": "卡片里的工作城市，可能是「杭州·西湖区」或「北京 石景山 苹果园」",
    "LIST.district": "卡片里的区县/商圈，与 city 同容器时由解析器切开",
    "LIST.experience": "卡片里的经验要求，如「3-5年」「经验不限」",
    "LIST.degree": "卡片里的学历要求，如「本科」「大专」",
    "LIST.tags": "卡片里的福利/技能标签串，如「五险一金 年终奖 弹性工作」",
    "LIST.link": "卡片上指向职位详情的链接（jobs.zhaopin.com/<jobId>.htm 或 /jobdetail/…）",
    "LIST.job_id": "卡片上可能直接挂着 job_id 的 data-* 属性",
    # DETAIL
    "DETAIL.container": "详情页正文容器",
    "DETAIL.title": "详情页职位名称（H1）",
    "DETAIL.salary": "详情页薪资，如「15K-25K」「8000-15000元·13薪」；脱敏时是「**-**元」",
    "DETAIL.company": "详情页公司名称",
    "DETAIL.company_url": "详情页公司主页链接（company.zhaopin.com/CZ…htm）",
    "DETAIL.company_info": "详情页公司简介段落（规模、行业、介绍）",
    "DETAIL.city": "详情页工作城市",
    "DETAIL.district": "详情页工作地点/详细地址",
    "DETAIL.degree": "详情页学历要求",
    "DETAIL.experience": "详情页经验要求",
    "DETAIL.jd": "详情页「岗位职责/工作内容」正文",
    "DETAIL.requirement": "详情页「任职要求/岗位要求」正文",
    "DETAIL.welfare": "详情页福利标签列表",
    "DETAIL.hr_name": "详情页「职位发布者」姓名，如「朱女士」",
    "DETAIL.hr_title": "详情页发布者职位/部门，如「人事经理」「综合中心」",
    "DETAIL.hr_active": "详情页发布者活跃状态，如「在线」「今日回复50+次」「2小时前活跃」",
    "DETAIL.apply_button": "详情页投递按钮文案：「立即申请/投递简历/立即投递」（一键投递）或「继续沟通/聊一聊」（IM 路径）",
    "DETAIL.chat_input": "详情页 IM 输入框，存在即说明该岗位可在线沟通",
    "DETAIL.chat_send": "详情页 IM 发送按钮",
    "DETAIL.upload_resume": "详情页上传简历的入口（input[type=file] 或按钮）",
    "DETAIL.applied_flag": "详情页「已投递/已申请」标记，用于避免重复投递",
    "DETAIL.link": "详情页自身 URL（canonical / og:url）",
    "DETAIL.job_id": "详情页上可能挂着 job_id 的 data-* 属性",
    # DELIVERY
    "DELIVERY.apply_button": "详情页的「立即投递 / 立即申请」入口，用于打开在线简历弹窗",
    "DELIVERY.chat_button": "沟通入口按钮：「立即沟通/继续沟通/聊一聊」，点了才会展开 IM 面板",
    "DELIVERY.chat_input": "可输入招呼语的会话编辑框",
    "DELIVERY.chat_send": "会话内发送招呼语的按钮",
    "DELIVERY.online_resume": "一键投递弹窗里的「在线简历」选项卡或单选项，选中即用站内简历投递",
    "DELIVERY.submit_button": "弹窗内的「投递简历/确认投递/确定」按钮（区别于详情页打开弹窗的 apply_button）",
    "DETAIL.chat_continue": "投递成功弹窗的「继续沟通」，点进 IM 发定制招呼语",
    "DETAIL.success_toast": "投递成功提示（已向对方发送简历和打招呼语/投递成功），比已投递标记更及时",
    "DELIVERY.sent_message": "IM 里自己刚发出的那条消息气泡，用于回读确认「已发送」",
    "DELIVERY.captcha_flag": "验证码/滑块出现标志，任何投递动作前后都要先查，命中即停下等人工",
    "DELIVERY.file_input": "文件上传入口（input[type=file]）：IM 发图片附件、投递弹窗传简历附件",
}


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------
_GROUPS = {"LOGIN": LOGIN, "LIST": LIST, "DETAIL": DETAIL, "DELIVERY": DELIVERY}


def all_groups() -> dict[str, dict[str, tuple[str, ...]]]:
    """返回四组选择器的只读视图，供自检/测试遍历。"""
    return dict(_GROUPS)

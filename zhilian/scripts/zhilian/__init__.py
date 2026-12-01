# -*- coding: utf-8 -*-
"""智联招聘站点契约包：选择器、城市编码、解析器。

本包只做「页面 → 结构化数据」的纯逻辑，**不发起任何网络请求**，
因此可以被单元测试用离线夹具完整覆盖。

* :mod:`scripts.zhilian.selectors` —— 选择器唯一来源（``LOGIN`` / ``LIST`` / ``DETAIL``）
* :mod:`scripts.zhilian.city_codes` —— 城市名 ↔ 智联城市编码
* :mod:`scripts.zhilian.parsers` —— 纯函数解析器（HTML 或 DrissionPage 对象 → dict）
* :mod:`scripts.zhilian.data_loader` —— 合并 ``job_data/*.csv`` 并按去重键归一

注意：为了让 ``import scripts.zhilian.parsers`` 与 ``import zhilian.parsers``
两种方式都能工作，包内模块之间一律使用**相对导入**，且不依赖 ``scripts.paths``。
"""

from __future__ import annotations

__all__ = ["city_codes", "data_loader", "parsers", "selectors"]

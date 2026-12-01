"""智联招聘匹配引擎：需求抽取 + 规则评分 + 深度分析 + 报告。

模块分工：
- requirements: 从岗位详情 JD 里用规则正则抽学历/经验/薪资/技能/硬门槛（LLM 仅兜底）
- scoring:      6 维加权规则评分与投递分类（qualified / need_optimization / cannot_apply）
- deep:         逐岗位调 LLM 做语义匹配，单条失败回退到规则分数
- report:       生成自包含的中文 matching_report.html
"""

__all__ = ['requirements', 'scoring', 'deep', 'report']

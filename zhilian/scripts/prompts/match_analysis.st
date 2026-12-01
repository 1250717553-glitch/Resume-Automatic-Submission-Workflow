# 注入变量：{{profile}}、{{job}}；期望 JSON：单岗 {"score":0,"verdict":"不投","reasons":[],"gaps":[],"suggestions":[]}；聚合由调用方按第8节以job_id为键；第6节评分项可合并 score/reasons/gaps。
根据事实分析智联招聘岗位匹配度。输出结构化 JSON，score 为0-100，verdict 只能是“投”或“不投”，含 reasons/gaps/suggestions 字符串数组。不能因为简历未提及就断言候选人具备某技能；信息不足写入gaps。建议不能虚构经历。
简历：{{profile}}
岗位：{{job}}

# 注入变量：{{profile}}、{{preferences}}；期望 JSON：第3节 crawl_params 对象。
根据简历事实与明确偏好生成智联招聘检索参数。不要把个人愿望当既有技能，不猜测城市码，未知城市码留空。match_mode 只能是 quick 或 deep，count_per_keyword 为0表示不限。
只输出 JSON：
{"keywords":[],"cities":[{"name":"","code":""}],"count_per_keyword":100,"match_mode":"quick","top_n":15,"min_count":20,"filters":{"degree":"","experience":"","salary":"","job_type":"","scale":""},"source":"infer"}
简历：{{profile}}
偏好：{{preferences}}

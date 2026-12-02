根据简历事实与明确偏好生成智联招聘检索参数。不要把个人愿望当既有技能，不猜测城市码，未知城市码留空。match_mode 只能是 quick 或 deep，count_per_keyword 为0表示不限。
同时推荐最多五个可检索的岗位方向，按已有经历与技能的贴合度排序。每个方向给出具体岗位名称、检索词，以及下方证据表的数字序号 evidence_ids。证据不足时 roles 留空，不用学历、意向或一般自我评价代替实际经历。没有明确检索偏好时，keywords 优先选用推荐方向的检索词。
只输出 JSON：
{"keywords":[],"cities":[{"name":"","code":""}],"count_per_keyword":100,"match_mode":"quick","top_n":15,"min_count":20,"filters":{"degree":"","experience":"","salary":"","job_type":"","scale":""},"source":"infer","roles":[{"title":"","keywords":[],"evidence_ids":[]}]}
岗位推荐证据（JSON 键即序号）：{{evidence}}
简历：{{profile}}
偏好：{{preferences}}

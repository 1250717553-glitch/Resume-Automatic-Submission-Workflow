# 注入变量：{{profile}}、{{job}}、{{resume_text}}；期望 JSON：第9节 {"optimized_resume":{同第2节完整profile结构},"suggestions":[]}。
只做重排/精简/关键词对齐，不新增原文没有的经历或技能。保持个人信息、学历、公司、日期、数字事实。技能关键词仅能改写原有同义表达，不得把岗位要求补进简历。建议中的待补充事项不可写成已具备的事实。
optimized_resume 必须保留全部字段：name/gender/age/phone/email/degree/school/major/graduation_year/experience_years/current_title/expected_salary/expected_city/skills/work_experience/projects/education/certificates/self_evaluation。嵌套列表保持输入profile结构；缺失值用空串/空数组/0。只输出 JSON，不加围栏。
结构：{"optimized_resume":{},"suggestions":[]}
简历结构：{{profile}}
简历原文：{{resume_text}}
岗位：{{job}}

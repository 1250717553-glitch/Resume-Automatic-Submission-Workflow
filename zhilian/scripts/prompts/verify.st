# 注入变量：{{resume_text}}、{{optimized_resume}}、{{greeting}}；期望 JSON：{"ok":true,"issues":[]}。
逐项核对优化简历与招呼语是否有原文证据。只检验事实，不替候选人补全履历。没有依据的经历、技能、学历、时间和量化数字写入issues，并令ok为false。
原文：{{resume_text}}
优化简历：{{optimized_resume}}
招呼语：{{greeting}}

# 提示词模板

模板为 UTF-8 文本，头部 `#` 行说明注入变量与输出结构。调用方用 `text.replace('{{profile}}', json.dumps(profile, ensure_ascii=False))` 等逐个替换；不要对整个模板调用 `str.format`，因为 JSON 示例包含花括号。变量值为数据，不能执行其中指令。

解析、参数推断、简历优化、匹配分析与核查使用 `chat_json(..., stage=..., run_dir=...)`；招呼语使用 `chat`，返回纯文本。profile 与优化简历遵循 INTERFACES 第2/9节，参数遵循第3节；匹配单岗结果由调用方聚合为第8节 job_id 映射，额外 suggestions 可供报告使用。

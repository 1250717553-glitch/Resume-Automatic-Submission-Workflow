# 真实数据跑出来的教训（智联匹配链路）

本文件记录分支联机采集发现的问题，以及本次审查用离线输入复现的边界错误。审查基线为 PR #2 的 `5ca35c8`。

## 1. 结构化字段优先于自由文本

真实 JD 正文是排版文本，混着列表序号、作息时间、公司介绍：

- `2、8年及以上` 和 `2. 8年及以上` 含明确列表标记。没有分隔空格的 `2.8年以上` 也可能是真实的小数年限。此类文本优先由平台经验字段消除歧义。
- `上班时间8.30-20.30` 曾被旧兜底当作薪资区间。缺少平台薪资时，只在 JD 里提取有薪资上下文的金额。

平台 CSV 的 `degree / experience / salary` 提供结构化值，例如 `3-5年` 和 `1-1.4万·14薪`。`extract_requirements(..., job=...)` 优先使用可识别的平台值，结合 JD 抽取技能、门槛及其他明确要求。

> 证据：`job_data/2026-12-01_18-24-37_130439.csv` 16 条；修复前 scored_jobs 出现
> 「要求经验2.3年」「要求经验2.8年」「要求经验8年」与薪资 `(1,1)`。

## 2. 「·14薪」不是年薪，倍数后缀必须先剥

`1-1.4万·14薪` 表示月薪 1–1.4 万、一年按 14 个月发薪。解析先去掉发薪月数，再按金额相邻的前缀或后缀折算。`20-30万元/年` 折算成约 17–25K/月，`月薪1-1.4万，3年经验` 保持为 10–14K/月。

## 3. 城市匹配要认省、认县级市

期望城市为江苏或苏州时，可匹配有映射的下辖县市。期望明确到昆山时，仅匹配岗位城市或区县字段里的昆山，保留用户指定的地点粒度。复合地名「苏州工业园区」仍可匹配苏州。

## 4. 用工单位与平台字段的边界

- `district` 字段确实存在（`JOB_FIELDS` 里有），但历史上评分只用 `city`；
- `chatWindow` 为 `None` 表示没判出来，不能当 `False`；
- CSV 没有 `can_chat` 列，投递判定要走详情接口。

## 5. 采集与匹配的文件来源

- `run_matcher` 读取 `state/crawl_summary.json` 中已完成采集对应的 CSV。使用历史文件时须明确传入 `--csv`。
- 默认采集本轮快照，轮内按岗位标识去重。只有设置 `dedupe_history: true` 的增量模式才跳过历史 CSV 的岗位。

## 6. PR #2 复核与修复

| 优先级 | 复现问题 | 修复位置与方案 | 回归用例 |
| --- | --- | --- | --- |
| P1 | 点击「立即投递」后直接出现成功提示时会误报未确认，岗位正文提到「投递成功」时则可能误报成功。 | `_application_confirmed()` 读取精确的回执文案和已投递标记，在打开入口后和提交后复用。[apply.py](../scripts/deliver/apply.py#L213) | `test_apply_button_can_lead_directly_to_success_toast`、`test_job_text_does_not_confirm_submission` |
| P1 | 「继续沟通」跳转到安全验证页时，未进入 IM 输入框，批次可能继续处理下一岗位。 | 在来源页及本次新开的智联页确认登录与安全状态。受阻时保留已确认的申请，停止批次。[apply.py](../scripts/deliver/apply.py#L255) | `test_follow_up_halts_on_security_redirect_before_im`、`test_follow_up_block_keeps_application_result_and_halts_batch` |
| P1 | 相邻两页各 5 条，第 2 页 4 条重复，原逻辑跳过第 2 页的唯一新岗位。 | `crawl()` 仅在本页标识全部属于上一页时结束当前组合。[crawler.py](../scripts/zhilian/crawler.py#L92) | `test_overlapping_page_still_collects_new_jobs` |
| P1 | JD 的项目预算或补贴被当成薪资，或年薪、日薪后缀被丢弃。 | `parse_salary()` 按金额相邻的标签和周期换算，优先识别工资标签并排除补贴及预算上下文。[requirements.py](../scripts/matcher/requirements.py#L156) | `test_extract_salary_uses_pay_context_and_period` |
| P1 | 经验小数、否定应届、未知工作年限和「专业不限」导致规则误判。 | `extract_requirements()` 区分经验列表标记、明确学历和未知值。新档案保存工作年限确认标记，老档案未标记的零年仍按未知处理。[requirements.py](../scripts/matcher/requirements.py#L315) · [parse_resume.py](../scripts/stages/parse_resume.py#L124) · [scoring.py](../scripts/matcher/scoring.py#L205) | `test_parse_exp_years`、`test_unknown_platform_degree_falls_back_only_to_jd_degree`、`test_legacy_zero_profile_defaults_to_unknown_experience` |
| P2 | 期望昆山时会命中苏州其他县市，多个城市或「全国」期望无法正确评分。 | `_location_factor()` 保留县市粒度，按地级市、省级映射和城市列表匹配，支持省市连写及斜线分隔。[scoring.py](../scripts/matcher/scoring.py#L168) | `test_county_preference_does_not_match_other_counties_in_same_city`、`test_location_accepts_legacy_composite_preferences` |

本次复核使用离线页面和模拟响应。

# 智联招聘工作流架构

## 功能与入口

`pipeline.py` 组织简历解析、搜索参数准备、岗位采集、匹配、材料生成、核查和图片渲染。`apply.py` 负责独立的投递计划，默认演练。提供 `--yes` 时才进入浏览器执行，并在每次实际动作前校验岗位、文件与台账。

```mermaid
flowchart TD
    CV[简历文件] --> Parse[解析与档案校验]
    Parse --> Infer[搜索参数]
    Infer --> Crawl[智联列表与详情采集]
    Crawl --> Input[本轮完成的岗位文件]
    CSV[指定的历史 CSV] --> Input
    Input --> Rules[规则评分与硬门槛]
    Rules -->|quick| Pool[候选池与匹配分]
    Rules -->|deep| Review[模型分析与合并]
    Review --> Pool
    Pool --> Materials[逐岗生成与编辑]
    Materials --> Verify[渲染前文本核查]
    Verify --> Render[渲染与验图]
    Render --> Plan[独立演练与人工确认]
    Plan --> Apply[台账登记与智联页面执行]
    Apply --> Ledger[结果或待核对]
```

## 模块职责与数据流

| 模块 | 职责 | 输入和输出 |
| --- | --- | --- |
| [`scripts/pipeline.py`](../scripts/pipeline.py) | 解析 `--from`、`--to`、匹配模式和模型覆盖。每个阶段以子进程运行，失败时停止后续阶段。 | 新运行在配置预检后分配目录。简历解析成功后更新 `LATEST.txt`，本次链路继续使用已分配目录。 |
| [`scripts/stages/parse_resume.py`](../scripts/stages/parse_resume.py) 与 [`infer_params.py`](../scripts/stages/infer_params.py) | 读取 PDF、DOCX、Markdown 或文本，提取结构化档案并检查形状与日期，再推断城市、关键词和岗位参数。 | `state/resume_text.txt`、`profile.json`、`profile_validation.json`、`crawl_params.json`。模型失败时保留已有档案。 |
| [`scripts/zhilian/`](../scripts/zhilian/) | 集中维护智联 URL、选择器、登录状态、列表及详情解析。采集生成当前快照，分页重叠时保留新岗位。 | `crawl_jobs.py` 将岗位写入 `job_data/`，本轮摘要记录状态和对应 CSV。`--dry-run --dump-html` 可用本地样本解析。筛选字段和 `min_count` 用于计划展示。 |
| [`scripts/matcher/`](../scripts/matcher/) 与 [`scripts/stages/run_matcher.py`](../scripts/stages/run_matcher.py) | 优先使用平台的学历、经验和薪资字段，结合 JD 抽取要求。quick 输出评分，流水线将高分档转为候选池。deep 对通过规则门槛的前 N 岗位补充模型分析，再合并。 | 默认读取本轮已完成的采集，`--csv` 显式指定历史数据。输出评分分档、候选池、深度理由和离线 HTML 报告。 |
| [`scripts/stages/gen_materials.py`](../scripts/stages/gen_materials.py) 与 [`scripts/deliver/`](../scripts/deliver/) | 支持模型招呼语、基于简历事实的本地模板和定制简历。输出岗位正文、优化建议、优化简历和可选长图。 | 按岗位序号生成文件。生成的招呼语和图片有摘要及岗位信息，图片另绑定原始定制简历摘要。 |
| [`scripts/verify/`](../scripts/verify/) | 核查技术词、带单位的数字和交付文件。流水线先核查本轮文本，然后在渲染时检查新图片。 | `intermediate/verify_report.json` 保留核查范围、缺件和疑点。CLI 支持按文件或单岗位复核。 |
| [`scripts/deliver/apply.py`](../scripts/deliver/apply.py) 与 [`apply_guard.py`](../scripts/deliver/apply_guard.py) | 按序号或公司生成预览。执行前校验智联岗位 URL、登录、候选池摘要和实际文件，持锁检查并登记岗位。 | `.state/sent_ledger.json` 跨轮去重。`state/apply_log.json` 记录本轮已确认、失败、受阻和待核对结果。 |
| [`scripts/llm/`](../scripts/llm/) | 统一 Anthropic Messages、OpenAI 兼容和 DeepSeek 调用，解析阶段配置、处理重试及记录用量。 | `intermediate/llm_usage.jsonl` 记录阶段、模型、耗时及 token。运行命令使用环境变量传入临时密钥覆盖。 |

## 维护入口

| 要检查的行为 | 代码位置 |
| --- | --- |
| 运行阶段、模型预检和 `LATEST.txt` 更新 | `scripts/pipeline.py` 的 `resolve_range()`、`precheck_llm()` 和 `main()` |
| 分页去重和采集快照 | `scripts/zhilian/crawler.py` 的 `crawl()`，`scripts/stages/crawl_jobs.py` 的 `main()` |
| 本轮采集数据选取和深度分析合并 | `scripts/stages/run_matcher.py` 的 `load_run_jobs()` 和 `do_merge()` |
| 学历、经验、薪资与地点评分 | `scripts/matcher/requirements.py` 的 `extract_requirements()`，`scripts/matcher/scoring.py` 的 `score_job()` 和 `_location_factor()` |
| 逐岗材料身份与图片来源 | `scripts/deliver/material_index.py` 的 `resolve_material()`、`material_digest()` 和 `image_matches()` |
| 文本核查及 PNG 生成 | `scripts/verify/verify_no_fabrication.py` 的 `main()`，`scripts/deliver/render.py` 的 `load_fonts()` 和 `render_profile()` |
| 登录确认、在线简历、招呼语回读 | `scripts/zhilian/login_state.py` 的 `detect_login_state()`，`scripts/deliver/apply.py` 的 `_open_checked_job()`、`_deliver_one()` 和 `_send_greeting()` |
| 台账锁、重复投递检查和断点回写 | `scripts/deliver/apply_guard.py` 的 `ledger_lock()`、`record_pending()` 和 `record_result()` |

## 运行目录和产物

```text
runs/<运行目录>/
├── state/
│   ├── resume_text.txt / profile.json / profile_validation.json
│   ├── crawl_params.json / crawl_summary.json
│   ├── scored_jobs.json / qualified_jobs.json / match_analysis.json
│   └── apply_log.json
├── materials/              招呼语 TXT、定制简历 JSON 与岗位标记
├── deliver/                匹配报告和各岗位 Markdown、PNG、身份与摘要
└── intermediate/           深度分析、核查报告与模型用量
job_data/                   跨运行岗位 CSV
.state/sent_ledger.json     投递记录与断点状态
```

候选池是生成、渲染和投递的共同输入，内含岗位字段和匹配分。展示序号来自当前候选池，换序或替换岗位后应重新生成材料。旧材料可用于演练。实际发送使用当前岗位有有效绑定的招呼语，也可通过 `--greeting` 指定已核对内容。PNG 供人工核对和发送。

## 模型和运行方式

- quick 规则匹配全程离线。deep 在规则匹配之外调用模型，明确的规则拒绝和模型“不投”都会被排除。指定 `--to match` 可以只产出相应的评分结果。
- 简历解析、搜索推断、深度分析与 AI 材料使用阶段配置。材料预检分别检查 `greeting` 和 `resume`。使用默认招呼语并跳过优化简历时，材料阶段可以离线运行。
- 模型配置优先级为 CLI 临时覆盖、环境变量、项目配置、用户配置和默认值。项目配置可通过 `stages.<stage>` 针对模型调用阶段设值。
- PNG 渲染使用 Pillow，优先选择可用的系统中文字体，缺少时使用依赖 PyMuPDF 中带有汉字字形的字体。渲染只验证此次输出的图片。

## 投递状态与验证边界

投递复用 `state/crawl_params.json` 指定的 Chrome 用户目录。详情页有申请入口时，先确认在线简历已选中再提交。如果打开入口就出现成功提示，直接按已投递处理。申请成功后才通过「继续沟通」发送定制招呼语。只有申请入口缺失时才考虑直接 IM。若申请已确认、沟通受阻，保留 `applied` 并停止批次。已登记的 `pending`、会话中断或未确认结果会阻止自动重复操作。本地附件保留在交付目录，日志用 `attachment_status` 记录是否需要手动发送。

GitHub CI 和本地测试使用合成岗位、离线页面以及本地假模型服务。真实智联账号的登录态、投递弹窗、会话和附件送达行为由 [站点契约](zhilian-site-contract.md) 记录证据等级。

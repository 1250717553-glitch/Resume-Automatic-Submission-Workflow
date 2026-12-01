# 智联招聘自动投递工作流 — 执行方案（Lead 版）

> 目标：从既有 BOSS 直聘仓库（`../Resume-Automatic-Submission-Workflow`，main 分支）提取架构与功能，
> 移植成**智联招聘（zhaopin.com）**平台的自动投递项目。本文件是分工与验收基准，
> `docs/INTERFACES.md` 是模块间数据契约，两者先于代码存在，所有队友按契约实现。

## 1. 从源仓库提取的架构（移植对象）

源仓库 = Claude Code Skill + 纯 CLI 双路径，共享同一套引擎；十阶段流水线：

```
parse(简历→profile.json) → infer(profile→crawl_params.json) → crawl(岗位→CSV)
→ match(规则评分→scored_jobs.json) → deep(LLM 逐岗→deep_results.json)
→ merge(→qualified_jobs.json 投递候选池) → materials(招呼语+定制简历→materials/)
→ verify(反造假核查) → render(简历长图→deliver/#N-公司-职位/*.png)
→ apply(浏览器自动投递，必须显式 --yes，默认 dry-run)
```

核心可复用设计（必须保留）：

| 设计 | 源仓库位置 | 作用 | 移植要求 |
|---|---|---|---|
| 统一 LLM 客户端 | `scripts/llm/client.py`（556 行）| requests 直连，anthropic+openai 双协议、三层配置优先级、指数退避重试、并发 `map_concurrent`、`chat_json` 解析失败带原文重问一次、`llm_usage.jsonl` 记账 | 原样移植，去掉 BOSS 命名 |
| LLM 配置 | `scripts/llm/config.py`（316 行）| 命令行>环境变量>`config/llm_config.json`，`stages` 分阶段模型 | 移植，配置目录改 `config/` |
| 提示词模板 | `scripts/prompts/*.st` | 解析/深度匹配/招呼语/简历优化/参数推断/verify | 6 个模板，去 BOSS 语境 |
| 爬虫引擎 | `scripts/boss_crawler/crawler.py`（938 行）| 分页、去重、单页重复率跳过、详情补采、随机抖动+分批冷却、`crawl_summary.json` | 重写为智联选择器/URL 契约 |
| 规则评分 | `scripts/resume_matcher/scoring.py`（1126 行）| 学历/经验/薪资/技能/技术栈锁死，tier1..tier4，qualified/need_optimization/cannot_apply | 移植评分骨架，字段改智联 |
| 投递守卫 | `scripts/deliver/apply_guard.py`（160 行）| `sent_ledger.json` 防重复（link + 公司名归一）、招呼语客套词/就业类型/学校/数字出处校验、`fix_greeting` | 原样移植 |
| 自动投递 | `scripts/deliver/apply.py`（631 行）+ `resume_matcher/auto_apply.py`（1221 行）| 默认 dry-run、plan 打印、上传简历图、发招呼语、回读校验、逐条 3-5s 间隔 | 重写智联投递流程 |
| 流水线编排 | `scripts/pipeline.py`（839 行）| 默认只跑一阶段，`--to` 才连跑，失败即停并打印续跑命令，LLM 预检，退出码 0/1/3 | 原样移植语义 |
| 运行目录隔离 | `assets/<ts>/state|materials|deliver|intermediate/` | 每次运行一个时间戳目录 + `LATEST.txt` 指针 | 改为 `runs/<ts>/` |

源仓库的「不可撤销」设计同样保留：**投递必须显式 `--yes`，pipeline 永不自投**。

## 2. 智联招聘平台差异（本次新增工作）

详见 `docs/zhilian-site-contract.md`（由 site-scout 产出）。要点：

- 搜索：`https://sou.zhaopin.com/?jl=<城市码>&kw=<关键词>&p=<页>`
- 详情：`https://jobs.zhaopin.com/<jobId>.htm`（兼容新版 `www.zhaopin.com/jobdetail/...`）
- 列表数据优先从页面内嵌 JSON（`__INITIAL_STATE__` / `__NEXT_DATA__` / fe-api 响应）提取，DOM 选择器作为兜底
- 登录：`https://login.zhaopin.com/` 扫码，`runs/chrome_user_data` 持久化
- 投递：详情页「立即申请/投递简历」→ 选在线简历 → 提交；「沟通/聊一聊」进入 IM 后发招呼语
- 风控：随机 3-5s、分批冷却、单页重复率跳过、验证码暂停等人工

> 站点结构会变。所有选择器集中在 `scripts/zhilian/selectors.py`，每个目标给多条候选，
> 运行时可 `--dump-html` / `--dump-json` 落现场供修正；代码里禁止把选择器散落各处。

## 3. 目录与模块归属（写作用域互不重叠）

```
Zhilian-Auto-Apply-Workflow/
├── PLAN.md                         Lead（本文件）
├── README.md                       Lead
├── requirements.txt                T1 engine
├── .gitignore                      T1 engine
├── config/llm_config.example.json  T1 engine
├── config/preferences.example.json T1 engine
├── docs/architecture.md            T1 engine
├── docs/INTERFACES.md              Lead（契约，先于代码）
├── docs/zhilian-site-contract.md   T2 site-scout
├── docs/usage-cli.md               Lead
├── scripts/paths.py                T1 engine
├── scripts/llm/{__init__,config,client}.py            T1 engine
├── scripts/prompts/*.st（6 个）                        T1 engine
├── scripts/utils/{llm_check,where_am_i,clean_run}.py  T1 engine
├── scripts/zhilian/{__init__,selectors,city_codes,parsers,data_loader}.py  T2 site-scout
├── scripts/zhilian/{auth,crawler,state,utils}.py      T3 crawler
├── scripts/stages/{crawl_jobs}.py                     T3 crawler
├── scripts/stages/{parse_resume,infer_params,gen_materials}.py  T5 materials
├── scripts/matcher/{__init__,scoring,requirements,deep,report}.py  T4 matcher
├── scripts/stages/{run_matcher,deep_analyze}.py       T4 matcher
├── scripts/verify/{verify_no_fabrication,verify_image}.py  T5 materials
├── scripts/deliver/{render,write_application_md}.py   T5 materials
├── scripts/deliver/{apply,apply_guard}.py             T6 delivery
├── scripts/pipeline.py                                Lead
├── tests/test_llm_*.py / test_paths.py                T1
├── tests/test_zhilian_parsers.py / test_dedupe.py     T2/T3
├── tests/test_scoring.py / test_requirements.py       T4
├── tests/test_parse_resume.py / test_infer.py / test_materials.py  T5
├── tests/test_apply_guard.py / test_apply_plan.py     T6
├── tests/test_pipeline_plan.py                        Lead
└── runs/  .state/  (gitignored 运行产物)
```

## 4. 队伍与模型分配

| 代号 | name（list_agents 可见） | 角色 | 模型 route | 任务 |
|---|---|---|---|---|
| T1 | `engine` | 引擎底座：LLM 客户端/配置/路径/提示词/工具 | `gpt2/gpt-6.1-sol` | 任务 1 |
| T2 | `site-scout` | 智联站点契约：URL/选择器/城市码/解析器 | `bechendeepseek/deepseek-v4.1-flash` | 任务 2 |
| T3 | `crawler` | 爬虫+登录+去重+CSV | `bechendeepseek/deepseek-v4.1-flash` | 任务 3 |
| T4 | `matcher` | 规则评分+需求抽取+深度分析 CLI | 本机默认模型 | 任务 4 |
| T5 | `materials` | 简历解析/参数推断/材料生成/渲染/校验 | `gpt2/gpt-6.1-sol` | 任务 5 |
| T6 | `delivery` | 投递 apply + 守卫 + 台账 | `gpt2/gpt-6.1-sol` | 任务 6 |
| T7 | `lead` | 流水线编排+集成+文档+终检 | 自身模型 | 任务 7 |

说明：用户点名的 “AD1GPT gpt6.2sol” 在本机可路由清单里对应 `gpt2/gpt-6.1-sol`
（`gpt/gpt-6.2-sol` 被会话禁止；`gpt2` 是 AD1GPT 组下授权 provider），以其替代。

## 5. 任务与依赖（team_task_create 实建）

| # | subject | blocked_by | write_scopes |
|---|---|---|---|
| 1 | 引擎底座：LLM 客户端+配置+paths+提示词+utils | — | scripts/llm/, scripts/prompts/, scripts/paths.py, scripts/utils/, config/, requirements.txt, .gitignore, docs/architecture.md, tests/test_llm_*, tests/test_paths.py |
| 2 | 智联站点契约+解析器+城市码 | — | docs/zhilian-site-contract.md, scripts/zhilian/selectors.py, scripts/zhilian/city_codes.py, scripts/zhilian/parsers.py, scripts/zhilian/data_loader.py |
| 3 | 智联爬虫+登录+去重+CSV 落盘 | 1,2 | scripts/zhilian/{__init__,auth,crawler,state,utils}.py, scripts/stages/crawl_jobs.py, tests/test_zhilian_parsers.py, tests/test_dedupe.py |
| 4 | 规则评分+需求抽取+深度分析 | 1 | scripts/matcher/, scripts/stages/run_matcher.py, scripts/stages/deep_analyze.py, tests/test_scoring.py, tests/test_requirements.py |
| 5 | 简历解析/参数推断/材料生成/渲染/反造假校验 | 1 | scripts/stages/{parse_resume,infer_params,gen_materials}.py, scripts/deliver/{render,write_application_md}.py, scripts/verify/, tests/test_parse_resume.py, tests/test_infer.py, tests/test_materials.py |
| 6 | 投递 apply+守卫+台账 | 1,2 | scripts/deliver/{apply,apply_guard}.py, tests/test_apply_guard.py, tests/test_apply_plan.py |
| 7 | 流水线编排+集成+README+终检 | 3,4,5,6 | scripts/pipeline.py, scripts/stages/__init__.py, README.md, docs/usage-cli.md, tests/test_pipeline_plan.py |

## 6. 验收标准（全部满足才算完成）

1. `python -m pytest tests/ -q` 全绿（离线测试，不联网、不调 LLM、不启动浏览器）。
2. `python scripts/pipeline.py --help` 正常；`pipeline.py 简历.md --to render --dry-run` 打印完整阶段命令链。
3. `python scripts/stages/llm_check.py --no-call` 在无 key 时给出清晰报错（退出码 3），配置齐全时打印生效值且 key 打码。
4. `python scripts/deliver/apply.py <run_dir>`（不带 --yes）只打印计划、绝不启动浏览器；带 `--yes` 才执行。
5. `apply_guard.should_skip` 能按 link 与公司名双重去重；`validate_greeting` 能拦住客套词/就业类型/学校/无出处数字。
6. 爬虫对页面内嵌 JSON 与 DOM 两条路径都有解析实现，缺数据时**明确失败而不是写空行**；`--dry-run` 只解析不写。
7. 所有选择器集中在 `scripts/zhilian/selectors.py`，每项多候选。
8. 文档齐：README（安装/配置/十阶段 CLI 用法/产物目录/免责声明）、docs/architecture.md、docs/zhilian-site-contract.md、docs/INTERFACES.md。
9. 代码风格：Python 3.12、Windows、UTF-8；中文注释；依赖仅 requests / DrissionPage / pymupdf / python-docx / chardet / Pillow / pytest（PDF 解析用 pymupdf，未引入 PyPDF2）；LLM 客户端不得强依赖 openai/anthropic SDK。
10. 不含任何真实 api_key、cookie、个人隐私。

### 6.1 验收结果（2026-12-01，离线）

| # | 结果 | 证据 |
|---|---|---|
| 1 | ✅ | `python -m pytest tests/ -q` → 267 passed（含真实 requests 的 fake-LLM 端到端 1 条） |
| 2 | ✅ | `pipeline.py --help` 正常；`pipeline.py 简历.md --to render --dry-run` 打印 parse→infer→crawl→match→deep→merge→materials→verify→render 全链命令，空缺 run_dir 以 `<本轮新建运行目录>` 占位 |
| 3 | ✅ | 无 key 时 `llm_check.py --no-call` 打印生效配置（key 打码）并退出 3 |
| 4 | ✅ | `apply.py runs/e2e-offline` 只打印计划、退出 0，未 import 浏览器 |
| 5 | ✅ | `tests/test_apply_guard.py` 26 passed：link/公司名双重去重、客套词/就业类型/学校/无出处数字拦截 |
| 6 | ✅ | 爬虫 JSON/DOM 双路径 + 缺数据明确报错；`crawl_jobs --dry-run` parsed 4 / written 0，不建 run 目录 |
| 7 | ✅ | 选择器全在 `scripts/zhilian/selectors.py`，多候选；`tests/test_selectors_groups.py` 守组不相交 |
| 8 | ✅ | README、docs/architecture.md、docs/zhilian-site-contract.md、docs/INTERFACES.md、docs/usage-cli.md 齐 |
| 9 | ✅ | 依赖见 `requirements.txt`；`scripts/llm/client.py` 只用 requests |
| 10 | ✅ | 全仓密钥扫描无命中；样例数据均为虚构（张三/示例科技/10000000000） |

## 7. 执行节奏

1. Lead 落 `PLAN.md` + `docs/INTERFACES.md`（契约先行）。
2. Lead `team_task_create` 建 7 个任务，写入 blocked_by 与 write_scopes。
3. Lead 并发 `subagent` 启动 T1/T2（无依赖），随后 T3/T4/T5/T6 在依赖就绪后启动。
4. 队友：`team_task_list(ready)` → `team_task_get` → `team_task_update(claim)` → 实现 → 自测 → `complete`。
5. Lead 写 `pipeline.py` 与 README，跑集成测试，修接口缝隙，最后统一 `pytest` + 冒烟。
6. Lead 汇总交付，`update_goal complete`。

## 7. 评审整改（2026-12-01，按 PR #1 review 执行）

| # | 评审项 | 处理 | 验证 |
|---|--------|------|------|
| 1 | CLI 失效（parse `--output-dir`、模型参数、mode 判定、0 语义） | pipeline 按阶段解析模型并传参；parse 支持 `--run-dir` 别名；merge 缺输入/空池退 2/4；`--count 0`/`--top 0` 明确语义 | `tests/test_pipeline_plan.py`、`test_cli_smoke.py` |
| 2 | 合并门槛可被高分覆盖、空池当成功 | `do_merge` 规则否决优先、deep 否决不回退、无候选抛 `MergeEmptyError` | `tests/test_run_matcher_merge.py` |
| 3 | A/B 回退、状态失真、选择器串组 | 单路径执行、`planned/sent/unverified/applied/blocked` 分账、DELIVERY 组跳过 `[role=` 全页候选，登录失效停机 | `tests/test_apply_plan.py`、`test_selectors_groups.py` |
| 4 | 台账并发/崩溃/损坏/公司名碰撞 | 文件锁 + `pending` 先写 + 损坏 fail-closed + 公司+岗位双键 | `tests/test_apply_guard.py` |
| 5 | 材料按序号匹配、验证不看实际文件、数字子串误判 | `material_index.py` 身份解析 + `meta.job_id`/`job_id.txt`；verify 校验 application.md/PNG；token 级数字 | `test_verify_no_fabrication.py`、`test_materials.py` |
| 6 | 抓取历史挤占名额、参数不校验 | 历史仅去重不占名额；keywords/cities/max_pages/count 启动前校验 | `tests/test_crawler_dryrun.py` |
| 7 | 密钥落 argv/日志、预检未覆盖实际阶段 | `redact_url`、请求头脱敏；`--stages` 预检全部 LLM 阶段 | `test_cli_smoke.py`、`test_llm_config.py` |
| 8 | 字体只认 Windows、图片兜底串岗 | 跨平台字体探测 + 缺失时报错；图片只取身份匹配目录 | `test_materials.py` |
| 9 | 同秒 run 冲突、LATEST 竞态 | `create_run_dir` 后缀循环 + 原子指针；pipeline 使用解析后的 run_dir | `tests/test_paths_versioning.py` |
| 10 | 无真实 CLI 测试、无 CI | `test_cli_smoke.py`；`.github/workflows/zhilian-ci.yml` | CI |

全量回归：`PYTHONPATH=scripts python -m pytest tests/ -q` → **303 passed**（2026-12-01，FINAL VERIFICATION 后）。

补充验收（2026-12-01）：

- **多链接岗位**：`qualified_jobs.json` 的 `links[]` 每个链接单独一行、单独校验与单独台账；`apply.py --sort score` 按岗位分数排优先级。
- **材料一致性**：计划阶段算 `material_digest`（招呼语+简历 sha256），执行前重算；不一致直接 `blocked` 不发送，防止“演练后重渲染/手改”把旧内容投出去。
- **登录态**：`zhilian/login_state.detect_login_state` 四态；`apply.py` 对 `captcha/need_login/unknown` 全部停机退 4（不确定也不放行）。
- **反造假核查**：`verify_no_fabrication.py` 新增 `--material`、`--deliver-cell`、`--no-text`、`--json`，只核落盘文件，缺件即 `ok=false`；显式文件模式不依赖候选池。
- **招呼语事实**：`greeting.st` 接收 `{{facts}}`（JSON，仅允许引用），模板与代码一致。
- **DeepSeek 路由**：provider 识别 deepseek，默认 `api.deepseek.com/v1` + `deepseek-chat`，key 用 `DEEPSEEK_API_KEY`。
- **parse 原子性**：先结构化校验，再原子替换 `resume_text.txt`；失败保留上一版。
- **抓取计划**：`crawl_jobs --dry-run` 报告 `filters/min_count` 并标注“仅计划、未生效”。
- **交付文档**：`岗位信息+招呼语.md` 带材料状态、job_id 与材料摘要前 12 位、生成时间。

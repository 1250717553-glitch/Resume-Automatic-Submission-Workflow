# 智联招聘自动投递工作流（Zhilian Auto Apply Workflow）

从简历出发，采集智联岗位快照并生成匹配报告、招呼语和可选的定制简历长图。快速模式用规则完成评分，深度模式对规则预筛的候选补充大模型分析。流水线结束后，可先演练投递计划，再用 `--yes` 执行站内在线简历申请或文字沟通。生成的 PNG 附件由用户核对并手动发送。

> 本项目移植自 BOSS 直聘版 `Resume-Automatic-Submission-Workflow` 的架构，
> 站点层（URL、选择器、解析器）按智联招聘重写；引擎层（LLM 客户端、配置、路径、提示词）与流水线语义保持一致。

---

## 1. 流水线与独立投递入口

```
parse      简历(pdf/docx/md/txt) → state/profile.json
infer      profile → state/crawl_params.json + state/role_recommendations.json
crawl      智联搜索 → job_data/<ts>.csv + state/crawl_summary.json（本轮快照）
match      规则评分 → state/scored_jobs.json（tier1..tier4）
deep       大模型逐岗语义分析 → intermediate/deep_results.json
merge      合并候选池 → state/qualified_jobs.json（下游唯一入口）
materials  逐岗生成招呼语 + 定制简历 → materials/
verify     反造假校验（材料里的技术名词必须有简历原文出处）
render     简历长图 → deliver/#N-公司-职位/姓名-职位.png
apply      【不在流水线内】浏览器投递，必须手动 --yes
```

同一次工作使用 `runs/<时间戳>/` 保存运行产物。岗位 CSV 写入项目的 `job_data/`，本轮采集摘要保存确切文件路径。

```
runs/2026-12-01_13-00-00/
├── state/          profile.json、crawl_params.json、role_recommendations.json、qualified_jobs.json …
├── intermediate/   deep_candidates.json、deep_results.json、verify_report.json、llm_usage.jsonl、run_logs/
├── materials/      greeting_{i}_{company}.txt、resume_{i}_{company}.json
└── deliver/        #{i}-{company}-{title}/ 岗位信息+招呼语.md、优化建议.md、优化简历.md、{name}-{title}.png
```

---

## 2. 安装

要求 Python **3.12**。使用浏览器采集、扫码登录和投递时还需安装 Chrome 或 Edge。

```bash
cd zhilian
python -m pip install -r requirements.txt
```

必需依赖：`requests`（LLM 直连）、`DrissionPage`（浏览器自动化）、`pymupdf`、`python-docx`、`chardet`、`pillow`、`pytest`。
不需要安装 `openai` / `anthropic` SDK —— LLM 客户端用 `requests` 直连 HTTP 接口。

---

## 3. 配置模型（LLM）

三种方式，优先级：**命令行 > 环境变量 > `config/llm_config.json` > 用户配置**。

方式一，环境变量（最省事）：

```bash
# 任选其一（按你的服务商）
export ZHAOPIN_LLM_API_KEY=sk-xxx          # Windows: set / setx
export ZHAOPIN_LLM_BASE_URL=https://api.deepseek.com/v1
export ZHAOPIN_LLM_MODEL=deepseek-chat
# 也兼容：OPENAI_API_KEY / OPENAI_BASE_URL / ANTHROPIC_API_KEY / LLM_API_KEY …
```

方式二，配置文件：复制 `config/llm_config.example.json` 为 `config/llm_config.json` 后填写。
支持 `protocol`（`openai` 或 `anthropic`）、`model`、`timeout`、`max_retries`、`concurrency`、`temperature`，
以及 `stages` 里给单个阶段指定不同模型（例如解析用便宜模型、简历优化用强模型）。

方式三，命令行临时覆盖：`--model` / `--base-url` / `--api-key`。

**先做一次配置自检，不联网、不花钱：**

```bash
python scripts/stages/llm_check.py --no-call
```

- 配置齐全：打印 provider / base_url / model（key 打码），退出码 0；
- 缺配置：明确指出缺哪个环境变量，退出码 3。

去掉 `--no-call` 才会真正发一次最小请求验证连通性（退出码 1 表示调用失败）。

---

## 4. 四种运行路径

### 路径 A：全流程（推荐先 dry-run 看清命令链）

```bash
python scripts/pipeline.py 简历.pdf --to render --dry-run   # 只打印，不执行
python scripts/pipeline.py 简历.pdf --to render             # 真跑 parse→…→render
```

`--to render` 会依次跑 parse、infer、crawl、match、（quick 模式跳过 deep/merge）、materials、verify、render。
**永远不会自动投递**，结尾会打印 apply 的手动命令。

### 路径 B：分段跑（最常用，便于排错）

`pipeline.py` **默认按 `--from` 运行一个阶段**。深度模式从 `match` 开始时默认续到 `merge`：

```bash
python scripts/pipeline.py 简历.pdf                    # 只解析简历
python scripts/pipeline.py --run-dir runs/2026-12-01_13-00-00 --from infer
python scripts/pipeline.py --run-dir runs/2026-12-01_13-00-00 --from crawl --no-headless
python scripts/pipeline.py --run-dir runs/2026-12-01_13-00-00 --from match --to materials
```

不给 `--run-dir` 时，除 parse 外都从 `runs/LATEST.txt` 取最近一次运行。

### 路径 C：单脚本直调（最细粒度）

每个阶段都是独立 CLI，可以单独喂参数：

```bash
python scripts/stages/parse_resume.py 简历.pdf --output-dir runs/demo
python scripts/stages/infer_params.py runs/demo --city 杭州 --keywords "Python后端"
python scripts/stages/crawl_jobs.py --params runs/demo/state/crawl_params.json --run-dir runs/demo
python scripts/stages/run_matcher.py --mode quick --profile runs/demo/state/profile.json --output-dir runs/demo
```

匹配默认只读取本轮已完成采集的 CSV。需要复用历史数据时，给 `run_matcher.py` 显式传 `--csv 路径`。每轮采集默认重新核对当前岗位，轮内去重；仅增量采集可在采集参数中设置 `dedupe_history: true`。`max_pages` 默认 10，`--count` 限制每个关键词和城市组合实际写入的岗位数。历史投递仍由独立台账去重。

评分优先使用平台提供的学历、经验和薪资字段，缺失时再从 JD 提取有明确依据的要求。地点支持多个期望城市和「全国」，并按现有江苏映射匹配省、地级市和对应县市。

### 路径 D：投递（必须人工确认）

```bash
python scripts/deliver/apply.py runs/2026-12-01_13-00-00           # 只看计划，绝不启动浏览器
python scripts/deliver/apply.py runs/2026-12-01_13-00-00 --check   # 本地检查材料、岗位链接与投递台账
python scripts/deliver/apply.py runs/2026-12-01_13-00-00 --yes     # 真正投递
python scripts/deliver/apply.py runs/2026-12-01_13-00-00 --yes --only 1,3-5
```

在线简历申请有成功提示后，程序才会从「继续沟通」进入会话发送定制文字。若后续出现验证码或登录异常，已确认的申请会保留在台账中，当前批次停止。

`--check` 使用实际投递的本地校验规则，逐岗列出结果。可以配合 `--only` 或 `--company` 检查选中的岗位。如果有旧材料缺少简历版本，请在该简历的运行目录重新执行 `materials`，需要图片时再执行 `render`。预检结果也会出现在运行日志的 `preflight` 阶段。

### 两份简历投不同岗位

在 `zhilian/` 下为每份简历指定自己的运行目录，分别设置方向，再按对应目录预览。

```bash
python scripts/pipeline.py 后端简历.pdf --run-dir runs/backend --to render --keywords "Python后端"
python scripts/pipeline.py 数据简历.pdf --run-dir runs/analytics --to render --keywords "数据分析"
python scripts/deliver/apply.py runs/backend --only 1,3
python scripts/deliver/apply.py runs/analytics --only 2
```

每条招呼语同时参考本份简历、岗位 JD 和采集到的企业信息。使用 `--greeting-mode default --resume-mode skip` 可按岗位用本地规则选取经历、生成招呼语。切换简历或修改简历原文时，使用新的运行目录。续跑时可以再次传入简历路径核对，例：`python scripts/pipeline.py 数据简历.pdf --run-dir runs/analytics --from materials`。旧版运行目录可以继续使用。执行一次 `materials` 会为旧材料补上简历和岗位版本绑定。

智联站内在线申请使用当前登录账号的在线简历。两份本地简历的招呼语和生成的简历长图分别保存在各自运行目录。要向 HR 发送对应长图，可在站内核对后手动发送。

### 查看简历适合的岗位方向

```bash
python scripts/pipeline.py 数据简历.pdf --run-dir runs/analytics --to infer
python scripts/stages/infer_params.py runs/analytics --offline
```

`state/role_recommendations.json` 按相关性给出最多五个岗位方向及各自的检索词、简历证据。建议方向可用于搜索，具体在招岗位和投递条件仍通过 `crawl`、`match` 核对。已有 `profile.json` 时可用第二条命令离线重算。手动传入 `--keywords` 仍优先用于采集。

简历线索不足且没有可用检索词时，`infer` 会清空本轮检索词，提示用 `--keywords` 指定目标岗位后重跑。

---

## 5. 关键安全设计

| 设计 | 说明 |
|---|---|
| **投递确认** | `apply.py` 默认预览，`--check` 做本地预检，`--yes` 执行投递 |
| **投递台账** | `.state/sent_ledger.json` 按智联岗位标识及归一化公司、职位去重，浏览器动作前持锁登记 |
| **招呼语守卫** | 拦截客套词、就业类型（实习/全职/出勤）、未在 JD 出现的学校专业、前 15 字身份标签、反问句、简历里没有出处的数字 |
| **反造假校验** | `verify_no_fabrication` 把材料里出现的每个技术名词与简历原文比对，无出处即列为嫌疑并退出 1 |
| **可追溯** | 每次运行独立目录 + `LATEST.txt` 指针；LLM 调用逐条记 `llm_usage.jsonl`（模型/阶段/token/耗时） |
| **不碰你的隐私** | 仓库不含任何真实 api_key、cookie 或个人信息；`runs/`、`.state/`、`config/llm_config.json` 已在 `.gitignore` |

---

## 6. 故障排查

| 现象 | 处理 |
|---|---|
| `llm_check --no-call` 退出 3 | 按提示设置 API key 环境变量，或写 `config/llm_config.json` |
| crawl 报未登录 | 先跑 `python scripts/zhilian/auth.py`（或 `crawl_jobs.py` 的提示）扫码登录，`runs/chrome_user_data` 会持久化会话 |
| 页面结构变了 / 抓到 0 条 | 用 `--dump-html out.html` 落现场，改 `scripts/zhilian/selectors.py`（每项都有多条候选） |
| 出现验证码 | 采集停止并保存诊断现场。投递在交互终端可等待人工处理，仍无法确认状态时停止本批 |
| 渲染出的图中文变成方块 | 安装微软雅黑/黑体，或改 `scripts/deliver/render.py` 里的字体候选列表 |
| 某阶段产物不想覆盖 | 去掉 `--force`；`qualified_jobs.json` 默认已存在不覆盖 |

### 本地日志检测与 Git 导出

```bash
python scripts/utils/check_run.py --run-dir runs/analytics
python scripts/utils/check_run.py --run-dir runs/analytics --all --export diagnostics/my-run.json
```

流水线执行和投递入口在 `intermediate/run_logs/` 留下分阶段的退出码和耗时。默认检查两个入口各自的最新一次调用，`--all` 查看全部记录。检测退出码 0 表示检查到的调用都成功，1 表示存在失败、未结束或损坏的记录，2 表示找不到日志或无法完成检测。

可以把 `--export` 生成的 JSON 单独提交到 Git。导出只包含入口、阶段、状态、耗时和退出码，原始简历、招呼语、浏览器会话、终端输出和模型凭据留在本地。仓库中的 [离线测试运行日志](diagnostics/offline-smoke.json) 来自模拟模型测试。

---

## 7. 合规与免责

- 本项目仅用于**辅助你本人**整理简历、检索公开岗位、生成投递文案，**不代替你本人做投递决定**。
- 请遵守智联招聘《用户协议》与 robots 规则，控制访问频率（默认逐条 3–5 秒随机间隔），不要用于批量刷投、爬取他人信息或任何商业再分发。
- 自动投递可能触发平台风控（验证码、限流、账号异常），由此产生的后果由使用者自行承担。
- 生成的招呼语与简历仅为草稿，**请务必逐条人工复核后再发送**；`verify` 只能降低、不能消除事实性错误的风险。
- 本项目与智联招聘官方无关，未获其授权或背书。

---

## 8. 目录与文档

```
PLAN.md                    执行方案（架构映射/分工/验收）
README.md                  本文件
docs/INTERFACES.md         模块间数据契约（先于代码）
docs/architecture.md      数据流、模块职责与关键函数
docs/lessons-learned.md   真实数据复核、修复方案与回归用例
docs/zhilian-site-contract.md  智联站点契约（URL/选择器/字段来源/风险清单）
docs/usage-cli.md          完整 CLI 参数与排错
config/*.example.json      配置示例
scripts/pipeline.py        流水线编排
scripts/paths.py           统一路径
scripts/llm/               LLM 客户端与配置
scripts/prompts/           提示词模板
scripts/zhilian/           智联站点层（选择器/解析器/爬虫/登录）
scripts/matcher/           规则评分与深度分析
scripts/stages/            各阶段 CLI
scripts/deliver/           材料落盘、渲染、投递
scripts/verify/            反造假与图片校验
tests/                     离线单测
runs/  .state/  job_data/  运行产物（gitignored）
```

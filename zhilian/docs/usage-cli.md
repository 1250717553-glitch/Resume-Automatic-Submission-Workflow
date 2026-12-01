# CLI 完整参数与排错（usage-cli）

> 所有脚本都在项目根目录下执行，解释器用 `python`（3.12）。
> 模块内 import 以 `scripts/` 为根（`from paths import ...`、`from llm.client import ...`），
> 直接 `python scripts/xxx.py` 运行时 `sys.path[0]` 就是 `scripts/`，无需设置 PYTHONPATH。

---

## 0. 退出码约定

| 退出码 | 含义 |
|---|---|
| 0 | 成功 |
| 1 | 业务失败（阶段报错、材料生成有失败项、反造假有嫌疑、图片可疑、LLM 调用失败） |
| 3 | 配置 / 预检失败（缺 API key、参数区间矛盾、未知阶段）——**还没进入业务逻辑** |
| 130 | 用户 Ctrl+C 中断 |

---

## 1. `scripts/pipeline.py` — 流水线编排

```
python scripts/pipeline.py [简历文件] [选项]
```

| 参数 | 说明 |
|---|---|
| `简历文件`（位置参数，可选） | pdf/docx/md/txt；**只有 parse 阶段需要** |
| `--run-dir DIR` | 指定已有运行目录；省略时 parse 新建 `runs/<时间戳>`，其它阶段取 `runs/LATEST.txt` |
| `--from STAGE` | 起始阶段，默认 `parse` |
| `--to STAGE` | 结束阶段（含）；**省略则只跑 `--from` 这一个阶段** |
| `--dry-run` | 只打印将执行的命令，不执行（预检也跳过实际调用） |
| `--force` | 允许覆盖已有产物（parse / materials） |
| `--match-mode quick\|deep` | 匹配模式；quick 只做规则评分，deep 追加 LLM 逐岗分析 |
| `--top-n N` | deep 模式预筛岗位数（默认 30） |
| `--workers N` | 并发线程数（deep / materials） |
| `--only 1,3-5` | 只处理指定序号（materials / verify / render） |
| `--greeting-mode ai\|default\|skip` | 招呼语生成方式 |
| `--resume-mode ai\|skip` | 定制简历生成方式 |
| `--city 杭州,上海` | 覆盖推断城市（逗号分隔） |
| `--keywords "Python后端,Golang"` | 覆盖推断关键词 |
| `--count N` | 每关键词抓取上限 |
| `--name 张三` | 渲染时姓名（默认取 profile） |
| `--model / --base-url / --api-key` | 临时覆盖 LLM 配置 |
| `--headless / --no-headless` | 爬虫是否隐藏浏览器窗口（默认 headless） |
| `--allow K8s,Redis` | 反造假白名单词（逗号分隔） |

阶段名：`parse infer crawl match deep merge materials verify render`（`apply` 不在流水线内）。

**计划语义（重要）**

- `--from match` 会**隐含**把终点展开到 `merge`：match 的产出必须经 deep/merge 才成为投递候选池。
- 只给 `--from` 不给 `--to` 时，只跑一个阶段。这是刻意的：避免“以为只重跑匹配，结果把爬虫又跑一遍”。
- 任何阶段失败即停，并打印从该阶段续跑的命令。

**自动衔接**

- `materials` 跑完自动调用 `write_application_md.py` 落 Markdown；
- `render` 跑完自动调用 `verify_image.py` 检查图片；
- 只要有 LLM 阶段，开始前先跑 `llm_check --no-call`，缺配置直接退出 3。

---

## 2. `scripts/stages/llm_check.py` — 配置自检

```
python scripts/stages/llm_check.py [--no-call] [--model M] [--base-url U] [--api-key K]
```

- `--no-call`：只解析并校验配置，不联网；缺 key 退出 3，齐全打印（key 打码）退出 0。
- 不带 `--no-call`：发一次最小请求，失败退出 1。

`scripts/utils/llm_check.py` 是同一逻辑的旧入口，行为一致。

---

## 3. `scripts/stages/parse_resume.py` — 简历解析

```
python scripts/stages/parse_resume.py <简历文件> --output-dir <run_dir> [--force]
```

产物：`state/resume_text.txt`、`state/profile.json`（结构见 `docs/INTERFACES.md` 第 2 节）、`state/profile_validation.json`。
不写 null；缺失字段用空串/空数组/0。`--force` 才覆盖已有 `profile.json`。

---

## 4. `scripts/stages/infer_params.py` — 抓取参数推断

```
python scripts/stages/infer_params.py <run_dir> [--city C] [--keywords "a,b"] [--count N]
        [--match-mode quick|deep] [--degree X] [--experience X] [--salary X] [--job-type X] [--scale X]
```

读 `state/profile.json` → 推断关键词/城市/筛选 → 命令行覆盖 → 写 `state/crawl_params.json`。
LLM 不可用时按 profile 的 skills/expected_city 规则兜底，`source` 标 `fallback`。

---

## 5. `scripts/stages/crawl_jobs.py` — 智联岗位抓取

```
python scripts/stages/crawl_jobs.py --params <crawl_params.json> --run-dir <run_dir>
        [--headless|--no-headless] [--count N] [--dry-run] [--dump-html out.html]
```

- 输出 `job_data/<ts>.csv`（UTF-8-SIG，列见 `JOB_FIELDS`）与 `state/crawl_summary.json`。
- `--dry-run`：只解析、不写盘、不启浏览器（可配合 `--dump-html` 用本地样本验证解析器）。
- 未登录：打印登录指引并退出 1（先跑 `python scripts/zhilian/auth.py`）。
- 验证码：暂停并提示人工处理。

---

## 6. `scripts/stages/run_matcher.py` — 评分与候选池

```
python scripts/stages/run_matcher.py --mode quick|deep [--merge]
        --profile <profile.json> --output-dir <run_dir> [--top N]
```

| 用法 | 产物 |
|---|---|
| `--mode quick` | `state/scored_jobs.json`（tier1..tier4 + meta）与 `deliver/matching_report.html` |
| `--mode deep` | `intermediate/deep_candidates.json`（前 N 名） |
| `--mode deep --merge` | 合并 `intermediate/deep_results.json` → `state/qualified_jobs.json` |

`qualified_jobs.json` 是**下游唯一入口**，顺序即 1-based 序号；已存在且未加 `--force` 不覆盖。

---

## 7. `scripts/stages/deep_analyze.py` — LLM 逐岗深析

```
python scripts/stages/deep_analyze.py <run_dir> [--workers N]
```

读 `intermediate/deep_candidates.json` → 逐岗调 LLM → `intermediate/deep_results.json` + `state/match_analysis.json`。
单岗失败不中断，失败项回退规则分并标 `llm_error`。

---

## 8. `scripts/stages/gen_materials.py` — 招呼语与定制简历

```
python scripts/stages/gen_materials.py <run_dir> [--only 1,3-5]
        [--greeting-mode ai|default|skip] [--resume-mode ai|skip] [--force] [--workers N]
```

产物：`materials/greeting_{i}_{company}.txt`、`materials/resume_{i}_{company}.json`
（`{"optimized_resume": {...}, "suggestions": [...]}`）。
定制简历的 `skills` 会强制裁剪为 profile 技能的子集，防止凭空加技能。有失败项则退出 1。

---

## 9. `scripts/deliver/write_application_md.py` — 落 Markdown

```
python scripts/deliver/write_application_md.py <run_dir> [--all | --only 1,3-5]
```

每个岗位生成 `deliver/#{i}-{company}-{title}/` 下：`岗位信息+招呼语.md`、`优化建议.md`、`优化简历.md`。

---

## 10. `scripts/deliver/render.py` — 简历长图

```
python scripts/deliver/render.py <run_dir> [--only 1,3-5] [--name 张三] [--headless]
```

Pillow 纯绘制，宽 1200px 竖版长图 `deliver/#{i}-{company}-{title}/{name}-{title}.png`。
不需要浏览器（`--headless` 仅为参数兼容）。缺 Pillow 退出 1 并给安装提示。
中文字体候选：`msyh.ttc` → `msyhbd.ttc` → `simhei.ttf` → `simsun.ttc`。

---

## 11. `scripts/verify/verify_no_fabrication.py` — 反造假

```
python scripts/verify/verify_no_fabrication.py <run_dir> [--only 1,3-5] [--allow K8s --allow Redis]
```

把材料里的技术名词/指标与 `state/resume_text.txt` 比对；无出处且不在白名单 → 嫌疑。
写 `intermediate/verify_report.json`，**有嫌疑退出 1**（不是警告，是拦）。

---

## 12. `scripts/verify/verify_image.py` — 图片体检

```
python scripts/verify/verify_image.py <deliver_dir> [--all]
```

检查尺寸、文件大小、近全白、异常矮（疑似截断），打印每张的数字；可疑退出 1。

---

## 13. `scripts/deliver/apply.py` — 投递（人工确认）

```
python scripts/deliver/apply.py <run_dir> [--yes] [--only 1,3-5 | --company 公司]
        [--image path] [--greeting text] [--no-image] [--headless]
```

- **不带 `--yes`**：只打印计划（序号/公司/岗位/招呼语前 15 字/图片路径/跳过原因），绝不启动浏览器，退出 0。
- **带 `--yes`**：打开岗位详情 → 点「立即申请/投递简历」→ 若可沟通则进 IM 发招呼语 → 上传简历图（可选）→ 回读校验 → 记账；逐条随机 3-5s；失败继续并记录。
- 去重：`.state/sent_ledger.json` 双重判重（规范化 link + 公司名归一）。
- 验证码：打印提示并暂停。

---

## 14. 常见报错对照

| 报错 / 现象 | 原因 | 处理 |
|---|---|---|
| `缺少 API key：请设置环境变量 ZHAOPIN_LLM_API_KEY` | 没配 key | 设环境变量或 `config/llm_config.json` |
| `[计划错误] --to X 在 --from Y 之前` | 区间反了 | 调换 from/to |
| `parse 阶段需要简历文件路径` | 跑 parse 没给位置参数 | `pipeline.py 简历.pdf` |
| crawl `未登录` | 无有效会话 | `python scripts/zhilian/auth.py` 扫码 |
| crawl 抓到 0 条 | 选择器失效/被风控 | `--dump-html` 落现场，改 `selectors.py` |
| `verify_no_fabrication` 退出 1 | 材料出现简历没有的词 | 看 `intermediate/verify_report.json`，删掉或 `--allow` |
| render 中文方块 | 缺中文字体 | 装雅黑/黑体，或改字体候选列表 |
| `TEAM_TASK_STALE_REVISION`（团队协作时） | 任务 revision 过期 | 重新 `team_task_get` 拿最新 revision |

## 15. 评审整改后的行为变化（2026-12-01）

- **运行目录版本化**：同一秒内多次建目录时自动加 `-1`、`-2` 后缀；`runs/LATEST.txt` 指向最后一次成功创建的目录，相对路径按指针所在目录解析。
- **模型配置按阶段生效**：`--stage-model STAGE=MODEL` 只作用于对应阶段（infer/match/deep/materials/verify），不再被全局 `--model` 覆盖；`llm_check --stages m1,m2` 预检的正是流水线实际会调用的阶段。
- **merge 的失败必须是非零**：缺 `intermediate/deep_results.json` 退 **2**；规则否决/深析否决后没有任何候选退 **4**（不再写空池当成功）。规则否决（`cannot_apply` / `tier4`）优先于 deep 高分；deep 明确"不投"不会被分数阈值救回。
- **dry-run 不造目录**：`run_matcher --dry-run`、`pipeline --dry-run`、`crawl_jobs --dry-run`（无 `--dump-html` 时打印抓取计划）都能在运行目录不存在时给出计划并退 0；`--count 0` 表示只探测不写数据，负数退 2。
- **投递 A/B 单路径**：一键投递（A）失败不会自动回退到 IM（B）；每条动作前写 `pending`，崩溃后该岗位保持阻塞，不会自动重投；台账损坏或锁超时退 **3**，登录缺失/验证码/全部 `blocked` 退 **4**；`--image` 不存在或为空退 **2**。
- **材料按身份归属**：`materials/resume_{i}_*.json` 带 `meta.job_id`，`materials/greeting_{i}_*.txt` 与 `deliver/#i-*/` 目录通过 `job_id.txt` 标记绑定当前候选池身份；筛选/重新合并导致序号变化时，`write_application_md`、`apply`、`verify_no_fabrication` 会按身份找回，找不到或身份不符直接报错，不会把别的岗位简历/图片挂上去。
- **反造假报告**：新增 `missing_materials`、`missing_deliverables`、`deliverable_checked`；`deliver/` 目录存在时，`岗位信息+招呼语.md` 或长图缺失会影响 `ok`（此前只查中间 JSON，空转也能报 ok）。数字按 token 级比对并保留单位（`25%` 不等于 `5%`）。
- **字体**：Windows/macOS/Linux 常见中文字体自动探测（含 `fc-match` 兜底），全部缺失时**报错中止**，不再静默用默认字体产出乱码长图。
- **抓取**：`keywords`/`cities`/`max_pages`/`count_per_keyword` 非法时在启动浏览器前退 2；历史 CSV 仍参与去重，但已去重岗位不占本轮 `--count` 名额；`--dry-run` 无 `--dump-html` 时只打印计划（含 `min_count/filters/unsupported`）。
- **多链接与优先级**：`apply.py` 对 `links[]` 每个链接单独一行、单独台账；`--sort score` 按岗位分数从高到低，默认 `--sort index` 保持候选池顺序。
- **材料摘要**：`apply.py` 计划阶段与执行前各算一次 `material_digest`；计划后材料被重渲染/手改会 `blocked`（不发送）。
- **登录态**：`apply.py` 用 `detect_login_state` 判 `captcha/need_login/logged_in/unknown`；后三态中 `unknown` 同样停机退 4。
- **反造假核查**：`verify_no_fabrication.py` 支持 `--material PATH`（可多次，相对运行目录）、`--deliver-cell N`、`--no-text`、`--json`；只核落盘文件，缺件 `ok=false`；显式文件模式不要求候选池存在。
- **DeepSeek**：`detect_provider` 识别 url/model 含 deepseek；默认 `https://api.deepseek.com/v1` + `deepseek-chat`，key 读 `DEEPSEEK_API_KEY`（也接受 `ZHAOPIN_LLM_API_KEY`）。
- **parse 原子性**：先完成结构化与校验，再原子写 `state/resume_text.txt` 与 `profile.json`。

### 15.9 智联真实投递流程（2026-12 联机验证）

- 详情页「立即投递」会弹「请选择要投递的简历」：默认选中**在线简历**，点「投递简历」即完成申请；若岗位已投递过，会直接弹「已向对方发送简历和招呼语」的成功框。
- 成功框里的「继续沟通」会跳到 `i.zhaopin.com/im`，`apply.py` 随后自动把该岗位的定制招呼语填入 `.im-sender__input`、点 `.im-sender__send-btn`，并用 `.im-message__bubble--me` 回读确认。
- `apply.py` 复用 `state/crawl_params.json` 里的 `user_data_dir`（与抓取同一登录态）；换了抓取 profile 就要同步改这里，否则会以未登录身份启动。
- 弹窗按钮是 `<a>` 且文案为「投递简历」，与详情页「立即投递」不同；两者不可混用（测试 `test_submit_button_differs_from_apply_button` 守住）。

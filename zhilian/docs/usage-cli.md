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
| 2 | 投递参数不可用（例如请求不可用的图片附件流程） |
| 3 | 配置 / 预检失败（缺 API key、参数区间矛盾、未知阶段）——**还没进入业务逻辑** |
| 4 | 投递被安全守卫阻断，或结果无法确认；需人工复核 |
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
| `--csv PATH` | 显式指定历史岗位 CSV，默认使用本轮已完成采集的文件 |
| `--top-n N` | deep 模式预筛岗位数（默认 30） |
| `--workers N` | 并发线程数（deep / materials） |
| `--only 1,3-5` | 只处理指定序号（materials / verify / render） |
| `--greeting-mode ai\|default\|skip` | 招呼语生成方式 |
| `--resume-mode ai\|skip` | 定制简历生成方式 |
| `--city 杭州,上海` | 覆盖推断城市（逗号分隔） |
| `--keywords "Python后端,Golang"` | 覆盖推断关键词 |
| `--count N` | 每个关键词和城市组合实际写入的岗位上限 |
| `--name 张三` | 渲染时姓名（默认取 profile） |
| `--model / --base-url / --api-key` | 临时覆盖 LLM 配置 |
| `--headless / --no-headless` | 爬虫是否隐藏浏览器窗口（默认 headless） |
| `--allow K8s,Redis` | 反造假白名单词（逗号分隔） |

阶段名：`parse infer crawl match deep merge materials verify render`（`apply` 不在流水线内）。

**计划语义（重要）**

- quick 的 `--from match` 只做规则匹配并发布候选池。deep 的 `--from match` 在未指定 `--to` 时追加 deep 和 merge。
- 只给 `--from` 不给 `--to` 时，只跑一个阶段。这是刻意的：避免“以为只重跑匹配，结果把爬虫又跑一遍”。
- 任何阶段失败即停，并打印从该阶段续跑的命令。

**自动衔接**

- `materials` 跑完自动调用 `write_application_md.py` 落 Markdown；
- `render` 在登记图片来源前检查本次渲染的图片；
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
- 每个关键词和城市组合默认最多 10 页，可用 `max_pages` 调整。`--count 0` 取消岗位数上限，仍受页数限制。后页与前页部分重叠时保留新岗位。
- 默认生成本轮采集快照。设置 `dedupe_history: true` 可按历史 CSV 做增量采集。
- 采集遇到验证码会保存诊断页面并退出 1。

---

## 6. `scripts/stages/run_matcher.py` — 评分与候选池

```
python scripts/stages/run_matcher.py --mode quick|deep [--merge]
        --profile <profile.json> --output-dir <run_dir> [--top N] [--csv PATH] [--dry-run]
```

| 用法 | 产物 |
|---|---|
| `--mode quick` | `state/scored_jobs.json`（tier1..tier4 + meta）与 `deliver/matching_report.html` |
| `--mode deep` | `intermediate/deep_candidates.json`（前 N 名） |
| `--mode deep --merge` | 合并 `intermediate/deep_results.json` → `state/qualified_jobs.json` |

普通评分读取本轮已完成的采集。要复用历史 CSV 时传 `--csv PATH`。缺少本轮采集摘要且未指定 CSV 时，评分退出 2。旧档案中含糊的工作年限可用 `--from parse --force` 配合原简历重新解析。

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
python scripts/deliver/apply.py <run_dir> [--check | --yes] [--only 1,3-5 | --company 公司]
        [--image path] [--greeting text] [--no-image] [--headless]
```

- 默认预览列出岗位、招呼语前 15 字、图片和跳过原因。
- `--check` 逐岗核对链接、招呼语、简历和岗位版本，检查计划内图片并读取投递台账。它在本地运行，报告可执行与跳过的条数及需修复的岗位。至少一条可执行且其余条目均已登记时退出 0。材料错误、其他阻塞、超出单批上限或没有可执行条目时返回非零。登录状态和站内送达结果需要在实际投递时核实。
- **带 `--yes`**：核对岗位、登录和当前材料，持锁登记后执行申请或 IM。申请已确认但招呼语仍待核对时记为 `applied`，退出 3。
- `--image` 指定供人工核对的图片，`--no-image` 从计划移除图片。当前投递支持站内简历和文字招呼语。计划包含图片且已完成站内动作时，图片记为 `not_sent`，退出 3，便于继续处理附件。
- 去重：`.state/sent_ledger.json` 按岗位详情标识和公司、职位进行查重，检查和登记共用同一把锁。
- 安全验证和登录异常会阻止后续动作，批次退出 4。在线简历申请已确认、后续沟通遇到安全验证时，台账仍保留 `applied`。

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

## 15. 运行参数与材料兼容说明

- `ZHAOPIN_RUNS_DIR` 可指定运行根目录。`pipeline.py` 创建本轮目录，解析成功后更新 `LATEST.txt`，同一次执行继续使用本轮目录。
- `--stage-model STAGE=MODEL` 支持 `parse`、`infer`、`deep`、`materials`。模型预检按实际调用阶段读取配置。`--api-key` 通过子进程环境传入，推荐直接设置 `ZHAOPIN_LLM_API_KEY`。
- `--count 0` 表示不限制采集数量。`--top-n 0` 表示不选择深度候选。空合并退出 4，并发布空候选池。
- `verify --pre-render` 只检查材料，PNG 由渲染阶段生成和验证。只需要招呼语时可以指定 `--greeting-mode default --resume-mode skip`。
- 旧目录仍可演练。实际执行前，旧材料可按当前岗位重新生成和渲染，也可通过 `--greeting` 明确指定已核对的招呼语。
- `--sort score` 使用候选池保存的分数。`links[]` 中同一岗位的不同详情链接会在台账中合并去重。

### 智联投递与沟通

- 详情页的「立即投递」打开简历弹窗。选择在线简历后，用弹窗中的「投递简历」按钮提交并回读成功提示。
- 回读确认投递成功后，可从成功弹窗的「继续沟通」进入本次打开的 `https://i.zhaopin.com/im` 会话，发送定制招呼语并检查消息气泡。申请结果未确认时停止该岗位流程，保留台账供核对。
- `apply.py` 复用 `state/crawl_params.json` 的 `user_data_dir`。登录态无法确认或触发安全验证时记录受阻，退出 4。

完整数据流和模块职责见 [架构说明](architecture.md)。

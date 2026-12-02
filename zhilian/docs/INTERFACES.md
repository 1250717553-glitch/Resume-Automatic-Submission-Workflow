# 模块间数据契约（先于代码，所有人按此实现）

> 本文件是硬约束。任何模块读写以下文件/调用以下函数签名，都必须与这里一致；
> 需要改动先在本文件改，再改代码，并在完成的团队任务里写明改了哪条。

## 0. 全局约定

- 项目根：`C:/Users/aaa20/Desktop/新建文件夹 (3)/Zhilian-Auto-Apply-Workflow`
- Python：`C:/Users/aaa20/AppData/Local/Programs/Python/Python312/python.exe`（3.12）
- 所有脚本以 `scripts/` 为 `sys.path[0]` 运行（例如 `python scripts/stages/parse_resume.py ...`），
  模块内引用用 `from paths import ...`、`from llm.client import chat_json` 这类**顶层包名**，
  不要写 `from scripts.xxx`。
- 编码：读写文件一律 `encoding='utf-8'`；CSV 用 `utf-8-sig`。
- 时间戳目录格式：`runs/%Y-%m-%d_%H-%M-%S`。
- 禁止把 api_key / cookie / 个人信息写进任何被提交的文件。

## 1. `scripts/paths.py`（T1 提供，所有人 import）

必须导出：

```python
PROJECT_ROOT: str            # 项目根
RUNS_DIR: str                # PROJECT_ROOT/runs
STATE_DIR: str               # PROJECT_ROOT/.state
CONFIG_DIR: str              # PROJECT_ROOT/config

def create_run_dir(base_dir: str | None = None) -> str      # 建 runs/<ts>/ 及子目录，写 LATEST.txt，返回绝对路径
def get_latest_run_dir(base_dir: str | None = None) -> str | None
def latest_pointer() -> str                                  # LATEST.txt 路径

# 运行目录内路径（全部接收 run_dir，返回绝对路径，不保证文件存在）
def profile_path(run_dir) -> str            # state/profile.json
def profile_validation_path(run_dir) -> str # state/profile_validation.json
def crawl_params_path(run_dir) -> str       # state/crawl_params.json
def crawl_summary_path(run_dir) -> str      # state/crawl_summary.json
def scored_jobs_path(run_dir) -> str        # state/scored_jobs.json
def qualified_jobs_path(run_dir) -> str     # state/qualified_jobs.json
def match_analysis_path(run_dir) -> str     # state/match_analysis.json
def apply_log_path(run_dir) -> str          # state/apply_log.json
def resume_text_path(run_dir) -> str        # state/resume_text.txt
def materials_dir(run_dir) -> str           # materials/
def deliver_dir(run_dir) -> str             # deliver/
def intermediate_dir(run_dir) -> str        # intermediate/
def llm_usage_path(run_dir) -> str          # intermediate/llm_usage.jsonl
def job_data_dir() -> str                   # PROJECT_ROOT/job_data   （跨运行累积 CSV）
def sent_ledger_path() -> str               # .state/sent_ledger.json
```

`create_run_dir` 创建的子目录：`state/ materials/ deliver/ intermediate/`，并在 `runs/LATEST.txt` 写入该目录绝对路径。

## 2. `profile.json`（parse_resume.py 产出，下游只读）

```json
{
  "name": "张三", "gender": "男", "age": 24,
  "phone": "", "email": "",
  "degree": "本科", "school": "", "major": "",
  "graduation_year": 2026,
  "experience_years": 2.0,
  "experience_years_known": true,
  "current_title": "后端开发",
  "expected_salary": "15-25K",
  "expected_city": "杭州",
  "skills": ["Python", "Django", "MySQL"],
  "work_experience": [{"company":"", "title":"", "start":"2023-07", "end":"2025-06", "description":""}],
  "projects": [{"name":"", "role":"", "description":"", "highlights":[]}],
  "education": [{"school":"", "major":"", "degree":"本科", "start":"", "end":""}],
  "certificates": [],
  "self_evaluation": ""
}
```

缺失字段用空串、空数组或 0。`experience_years` 为浮点年数。`experience_years_known` 是可选布尔值，标明年限是否有依据。旧档案未标记的零年沿用「未提供」的语义。重新解析可保留原简历中能够明确确认的零年。

## 3. `crawl_params.json`（infer_params.py 产出）

```json
{
  "keywords": ["Python 后端", "Golang"],
  "cities": [{"name": "杭州", "code": "653"}],
  "count_per_keyword": 100,
  "match_mode": "quick",
  "top_n": 15,
  "min_count": 20,
  "filters": {"degree": "", "experience": "", "salary": "", "job_type": "", "scale": ""},
  "source": "infer"
}
```

`match_mode` 支持 `quick|deep`。`count_per_keyword` 为 0 时取消每个关键词和城市组合的岗位数上限。`max_pages` 缺省为 10。`dedupe_history: true` 启用跨文件增量去重。`min_count` 和 `filters` 目前仅在采集计划中展示。

## 4. 岗位 CSV（crawl_jobs.py 写入 `job_data/<ts>.csv`）

固定列（顺序即表头）：`JOB_FIELDS`（在 `scripts/zhilian/parsers.py` 定义并导出）：

```
job_id, title, company, company_url, salary, city, district, degree, experience,
job_type, scale, industry, skills, welfare, hr_name, hr_title, hr_active,
link, detail_jd, company_info, source_keyword, crawled_at
```

- `skills`/`welfare` 用 `|` 连接；`link` 为岗位详情绝对 URL，是去重主键的规范化对象。
- 空值写 `""`，不得写 `None`。
- 去重：先按 `job_id`，再按规范化 link（去 query/fragment、去尾斜杠）。

## 5. `crawl_summary.json`（crawl_jobs.py 结束时写）

```json
{"written": 53, "skipped": 64, "files": ["job_data/2026-12-01_13-00-00.csv"],
 "keywords": ["..."], "cities": ["杭州"], "started_at": "...", "finished_at": "..."}
```

只在**真的跑完一轮爬取后**写；未登录/中断不得写（pipeline 用它判断“这轮真爬到了”）。

## 6. `scored_jobs.json`（run_matcher.py --mode quick 产出）

```json
{
  "tier1": [ {…CSV 字段…, "score": 88, "category": "qualified", "reasons": ["..."], "gaps": ["..."]} ],
  "tier2": [], "tier3": [], "tier4": [],
  "meta": {"profile_name": "", "total": 100, "generated_at": ""}
}
```

`category` ∈ `qualified | need_optimization | cannot_apply`。分档规则：
tier1=qualified 且 score≥80；tier2=qualified/need_opt；tier3=勉强；tier4=不可投递。

## 7. `qualified_jobs.json`（投递候选池；下游唯一入口）

`list[dict]`，每项为 CSV 字段子集（不含评分字段），**顺序即下游 1-based 序号键**。
快速模式由 pipeline 从 tier1+tier2 补写；深度模式由 run_matcher --merge 写。已存在不得覆盖。

## 8. `match_analysis.json`（deep_analyze.py 产出）

`{"<job_id>": {"score": 0-100, "verdict": "投|不投", "reasons": [], "gaps": []}}`

## 9. materials/ 产物命名

- `materials/greeting_{i}_{company}.txt`            —— 纯文本招呼语
- `materials/resume_{i}_{company}.json`             —— `{"optimized_resume": {...同 profile 结构...}, "suggestions": ["..."]}`

`i` 为 1-based，对应 `qualified_jobs.json` 顺序；`company` 做文件名清洗（去 `\/:*?"<>|`，截断 20 字）。

## 10. deliver/ 产物命名

- `deliver/#{i}-{company}-{title}/岗位信息+招呼语.md`
- `deliver/#{i}-{company}-{title}/优化建议.md`
- `deliver/#{i}-{company}-{title}/{name}-{title}.png`

## 11. LLM 客户端公开签名（T1）

```python
from llm.client import chat, chat_json, extract_json, strip_fence, map_concurrent, Outcome, LLMError
from llm.config import resolve, describe, mask_key, LLMConfig, ConfigError

chat(prompt, *, system=None, messages=None, stage=None, run_dir=None, cfg=None, max_tokens=None, **overrides) -> str
chat_json(...同上...) -> Any
map_concurrent(items, fn, *, workers=4, label=None, quiet=False) -> list[Outcome]
```

`stage` 用于分阶段模型与记账；`run_dir` 给了才写 `llm_usage.jsonl`。

## 12. 爬虫公开签名（T3）

```python
# scripts/zhilian/crawler.py
def crawl(params: dict, out_csv: str, *, headless=True, count_limit=None,
          dump_html=None, dry_run=False) -> dict   # 返回 crawl_summary dict
# scripts/zhilian/auth.py
def ensure_login(user_data_dir: str, *, headless=False, timeout=300) -> bool
```

`dry_run=True`：只解析、不写 CSV、不启动浏览器（用于 pipeline --dry-run 语义）。

## 13. 评分公开签名（T4）

```python
# scripts/matcher/scoring.py
def score_job(job: dict, profile: dict, requirements: dict | None = None) -> dict
    # 返回 job 副本 + {"score","category","reasons","gaps"}
def classify(score: int, category: str) -> str   # "tier1".."tier4"
# scripts/matcher/requirements.py
def extract_requirements(detail_jd: str, profile: dict | None = None, *, run_dir=None) -> dict
```

## 14. 投递公开签名（T6）

```python
# scripts/deliver/apply_guard.py
def should_skip(link: str, company: str = "") -> tuple[bool, str]
def record_sent(link, company, position, greeting, status="applied", note="")
def validate_greeting(greeting, resume_text="", facts_text="", jd_text="") -> tuple[bool, list, list]
def fix_greeting(greeting: str) -> str

# scripts/deliver/apply.py
def build_plan(run_dir, jobs, indexes, person, want_image, shared_image=None, shared_greeting=None) -> list[dict]
def main(argv=None) -> int
```

`build_plan` 每项：`{"index", "company", "title", "link", "greeting", "image", "skip", "skip_reason"}`。
`apply.main` 默认预览成功返回 0。`--check` 运行投递前的本地严格校验并记录 `preflight` 日志，检查结果由退出码返回。`--check` 和 `--yes` 互斥。

## 15. pipeline 阶段名（T7）

`parse infer crawl match deep merge materials verify render`（`apply` 不在流水线内）。
`pipeline.py --from X --to Y`，默认只跑一个阶段；`--dry-run` 只打印命令。

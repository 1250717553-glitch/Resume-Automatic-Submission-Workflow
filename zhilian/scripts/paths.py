"""项目路径的唯一权威定义。"""
from datetime import datetime
import os
from pathlib import Path

PROJECT_ROOT = str(Path(__file__).resolve().parents[1])
RUNS_DIR = str(Path(os.environ.get('ZHAOPIN_RUNS_DIR') or Path(PROJECT_ROOT) / 'runs').expanduser().resolve())
STATE_DIR = str(Path(PROJECT_ROOT) / '.state')
CONFIG_DIR = str(Path(PROJECT_ROOT) / 'config')


def create_run_dir(base_dir: str | None = None, *, publish=True) -> str:
    base = Path(base_dir or RUNS_DIR).expanduser().resolve()
    base.mkdir(parents=True, exist_ok=True)
    stem = datetime.now().strftime('%Y-%m-%d_%H-%M-%S')
    root = base / stem
    suffix = 0
    while True:
        try:
            root.mkdir()
            break
        except FileExistsError:
            suffix += 1
            root = base / f'{stem}-{suffix}'
    for name in ('state', 'materials', 'deliver', 'intermediate'):
        (root / name).mkdir()
    if publish:
        from utils.log import write_text
        write_text(base / 'LATEST.txt', str(root))
    return str(root)


def get_latest_run_dir(base_dir: str | None = None) -> str | None:
    pointer = Path(base_dir or RUNS_DIR).expanduser().resolve() / 'LATEST.txt'
    if not pointer.is_file():
        return None
    value = pointer.read_text(encoding='utf-8').strip()
    if not value:
        return None
    target = Path(value)
    if not target.is_absolute():
        target = pointer.parent / target
    return str(target.resolve()) if target.is_dir() else None


def latest_pointer() -> str:
    return str(Path(RUNS_DIR) / 'LATEST.txt')


def profile_path(run_dir): return str(Path(run_dir).resolve() / 'state/profile.json')
def profile_validation_path(run_dir): return str(Path(run_dir).resolve() / 'state/profile_validation.json')
def crawl_params_path(run_dir): return str(Path(run_dir).resolve() / 'state/crawl_params.json')
def role_recommendations_path(run_dir): return str(Path(run_dir).resolve() / 'state/role_recommendations.json')
def crawl_summary_path(run_dir): return str(Path(run_dir).resolve() / 'state/crawl_summary.json')
def scored_jobs_path(run_dir): return str(Path(run_dir).resolve() / 'state/scored_jobs.json')
def qualified_jobs_path(run_dir): return str(Path(run_dir).resolve() / 'state/qualified_jobs.json')
def match_analysis_path(run_dir): return str(Path(run_dir).resolve() / 'state/match_analysis.json')
def apply_log_path(run_dir): return str(Path(run_dir).resolve() / 'state/apply_log.json')
def resume_text_path(run_dir): return str(Path(run_dir).resolve() / 'state/resume_text.txt')
def materials_dir(run_dir): return str(Path(run_dir).resolve() / 'materials')
def deliver_dir(run_dir): return str(Path(run_dir).resolve() / 'deliver')
def intermediate_dir(run_dir): return str(Path(run_dir).resolve() / 'intermediate')
def llm_usage_path(run_dir): return str(Path(intermediate_dir(run_dir)) / 'llm_usage.jsonl')
def job_data_dir(): return str(Path(PROJECT_ROOT) / 'job_data')
def sent_ledger_path(): return str(Path(STATE_DIR) / 'sent_ledger.json')

"""真实 CLI 冒烟：入口可跑、缺密钥预检非零、不创建运行目录。"""
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable


def run(args, **env_extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith('ZHAOPIN_LLM_')}
    for key in ('OPENAI_API_KEY', 'ANTHROPIC_API_KEY'):
        env.pop(key, None)
    env.update(env_extra)
    env['PYTHONPATH'] = str(ROOT / 'scripts')
    env['PYTHONIOENCODING'] = 'utf-8'
    return subprocess.run([PY, *args], cwd=str(ROOT), capture_output=True, text=True, encoding='utf-8', errors='replace', env=env, timeout=90)


@pytest.mark.parametrize('script', ['pipeline.py', 'stages/parse_resume.py', 'stages/run_matcher.py',
                                   'deliver/apply.py', 'stages/crawl_jobs.py'])
def test_help_exits_zero(script):
    result = run([str(ROOT / 'scripts' / script), '--help'])
    assert result.returncode == 0, result.stderr
    assert 'usage' in result.stdout.lower()


def test_pipeline_without_llm_key_prechecks_and_does_not_create_run(tmp_path):
    runs = tmp_path / 'runs'
    before = sorted(p.name for p in runs.iterdir()) if runs.exists() else []
    result = run([str(ROOT / 'scripts' / 'pipeline.py'), 'resume.md', '--to', 'parse'],
                 ZHAOPIN_RUNS_DIR=str(runs), ZHAOPIN_LLM_CONFIG=str(tmp_path / 'no-such-config.json'))
    assert result.returncode == 3, result.stdout + result.stderr
    after = sorted(p.name for p in runs.iterdir()) if runs.exists() else []
    assert before == after

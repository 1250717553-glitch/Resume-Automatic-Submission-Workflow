"""合并门控：规则否决优先、deep 否决不回退、缺输入/空池必须失败。"""
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stages import run_matcher as rm


def _job(job_id, title='岗位'):
    return {'job_id': job_id, 'title': title, 'company': '公司' + job_id,
            'link': f'https://www.zhaopin.com/jobdetail/{job_id}.htm', 'salary': '1-2万'}


def _run_dir(tmp_path):
    run = tmp_path / 'run'
    for name in ('state', 'intermediate'):
        (run / name).mkdir(parents=True)
    return run


def _scored(run, jobs_by_tier):
    payload = {tier: list(jobs) for tier, jobs in jobs_by_tier.items()}
    (run / 'state' / 'scored_jobs.json').write_text(json.dumps(payload, ensure_ascii=False), encoding='utf-8')


def _deep(run, pairs):
    (run / 'intermediate' / 'deep_results.json').write_text(
        json.dumps({str(k): v for k, v in pairs.items()}, ensure_ascii=False), encoding='utf-8')


def test_rule_reject_wins_over_high_deep_score(tmp_path):
    run = _run_dir(tmp_path)
    _scored(run, {'tier4': [_job('A')], 'tier1': [_job('B')]})
    _deep(run, {'A': {'score': 99, 'verdict': '投', 'reasons': [], 'gaps': []},
                'B': {'score': 80, 'verdict': '投', 'reasons': [], 'gaps': []}})
    kept = rm.do_merge(str(run))
    assert [j['job_id'] for j in kept] == ['B']
    analysis = json.loads((run / 'state' / 'match_analysis.json').read_text(encoding='utf-8'))
    assert analysis['A']['verdict'] == '不投'


def test_deep_reject_not_rescued_by_score(tmp_path):
    run = _run_dir(tmp_path)
    _scored(run, {'tier1': [_job('A')]})
    _deep(run, {'A': {'score': 95, 'verdict': '不投'}})
    with pytest.raises(rm.MergeEmptyError):
        rm.do_merge(str(run))
    assert not os.path.exists(run / 'state' / 'qualified_jobs.json')


def test_missing_deep_results_is_not_success(tmp_path):
    run = _run_dir(tmp_path)
    _scored(run, {'tier1': [_job('A')]})
    with pytest.raises(rm.MergeInputError):
        rm.do_merge(str(run))


def test_merge_orders_by_deep_score(tmp_path):
    run = _run_dir(tmp_path)
    _scored(run, {'tier1': [_job('A')], 'tier2': [_job('B')]})
    _deep(run, {'A': {'score': 70, 'verdict': '投'}, 'B': {'score': 88, 'verdict': '投'}})
    kept = rm.do_merge(str(run))
    assert [j['job_id'] for j in kept] == ['B', 'A']

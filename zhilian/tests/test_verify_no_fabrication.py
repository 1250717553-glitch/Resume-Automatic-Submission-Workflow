# -*- coding: utf-8 -*-
"""反造假校验的离线单测：派生年限不误报，编造词仍然要报。"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import verify.verify_no_fabrication as vf  # noqa: E402


def _run_dir(tmp_path, *, greeting="做过 QPS 3200 的订单服务。", experience_years=3.0):
    run = tmp_path / "run"
    for name in ("state", "materials", "intermediate"):
        (run / name).mkdir(parents=True, exist_ok=True)
    (run / "state" / "resume_text.txt").write_text(
        "张三 Python 后端 2021-07 2024-06 订单服务重构 QPS 800 3200 Redis", encoding="utf-8")
    (run / "state" / "qualified_jobs.json").write_text(
        json.dumps([{"title": "后端开发", "company": "示例公司"}], ensure_ascii=False), encoding="utf-8")
    (run / "materials" / "greeting_1_示例公司.txt").write_text(greeting, encoding="utf-8")
    (run / "materials" / "resume_1_示例公司.json").write_text(json.dumps({
        "optimized_resume": {
            "name": "张三",
            "experience_years": experience_years,   # 由日期推导，原文不可能有字面值
            "age": 26,
            "graduation_year": 2021,
            "skills": ["Python", "Redis"],
            "work_experience": [{"description": "订单服务重构，QPS 800→3200"}],
        },
        "suggestions": ["补一行压测数据"],
    }, ensure_ascii=False), encoding="utf-8")
    return run


def test_derived_numbers_are_not_suspects(tmp_path, capsys):
    run = _run_dir(tmp_path)
    rc = vf.main([str(run)])
    report = json.loads((run / "intermediate" / "verify_report.json").read_text(encoding="utf-8"))
    assert rc == 0, report
    assert report["ok"] is True
    assert report["suspects"] == []


def test_fabricated_term_is_reported(tmp_path):
    run = _run_dir(tmp_path, greeting="做过 QPS 3200 的订单服务，熟悉 Kafka，峰值 99999。")
    rc = vf.main([str(run)])
    report = json.loads((run / "intermediate" / "verify_report.json").read_text(encoding="utf-8"))
    assert rc == 1
    terms = {s["term"] for s in report["suspects"]}
    assert "Kafka" in terms
    assert "99999" in terms


def test_allow_whitelists_term(tmp_path):
    run = _run_dir(tmp_path, greeting="做过 QPS 3200 的订单服务，熟悉 Kafka。")
    rc = vf.main([str(run), "--allow", "Kafka"])
    assert rc == 0

def test_deliverable_missing_is_flagged_when_deliver_dir_exists(tmp_path):
    from verify import verify_no_fabrication as module
    run = tmp_path / 'run'
    for name in ('state', 'materials', 'deliver', 'intermediate'):
        (run / name).mkdir(parents=True)
    (run / 'state' / 'resume_text.txt').write_text('Python 后端，QPS 800', encoding='utf-8')
    (run / 'state' / 'qualified_jobs.json').write_text(
        '[{"job_id":"1","title":"后端","company":"示例","link":"https://x/1"}]', encoding='utf-8')
    (run / 'materials' / 'greeting_1_示例.txt').write_text('关注到 后端 岗位，QPS 800。', encoding='utf-8')
    (run / 'materials' / 'resume_1_示例.json').write_text(
        '{"optimized_resume": {}}', encoding='utf-8')
    assert module.main([str(run)]) == 1
    report = __import__('json').loads((run / 'intermediate' / 'verify_report.json').read_text(encoding='utf-8'))
    assert report['deliverable_checked'] is True
    assert {item['missing'] for item in report['missing_deliverables']} == {'application', 'image'}


def test_before_render_does_not_require_png_and_metrics_use_tokens(tmp_path):
    run = _run_dir(tmp_path, greeting='项目成果25%')
    (run / 'deliver').mkdir()
    evidence = run / 'state/resume_text.txt'
    evidence.write_text(evidence.read_text(encoding='utf-8') + '，项目成果25%', encoding='utf-8')
    assert vf.main([str(run), '--pre-render']) == 0
    (run / 'materials/greeting_1_示例公司.txt').write_text('项目成果5%', encoding='utf-8')
    assert vf.main([str(run), '--pre-render']) == 1
    report = json.loads((run / 'intermediate/verify_report.json').read_text(encoding='utf-8'))
    assert {item['term'] for item in report['suspects']} == {'5%'}
    assert report['missing_deliverables'] == []

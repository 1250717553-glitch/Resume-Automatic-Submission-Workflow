# -*- coding: utf-8 -*-
"""pipeline 计划解析与命令拼装的离线单测。

只测"计划和参数语义"，不真正执行子进程。
"""
import argparse
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import pipeline  # noqa: E402


def make_args(**kw):
    base = dict(
        resume=None, run_dir=None, start=None, end=None, dry_run=False, force=False,
        match_mode=None, top_n=None, workers=None, only=None, greeting_mode=None,
        resume_mode=None, city=None, keywords=None, count=None, name=None,
        model=None, base_url=None, api_key=None, headless=True, allow=None,
    )
    base.update(kw)
    return argparse.Namespace(**base)


# ---------------------------------------------------------------- resolve_range
def test_default_is_first_stage_only():
    assert pipeline.resolve_range(None, None) == ["parse"]


def test_from_only_runs_one_stage():
    assert pipeline.resolve_range("infer", None) == ["infer"]
    assert pipeline.resolve_range("crawl", None) == ["crawl"]


def test_from_to_is_closed_interval():
    assert pipeline.resolve_range("infer", "match") == ["infer", "crawl", "match"]


def test_match_respects_mode_and_explicit_stop():
    assert pipeline.resolve_range("match", None) == ["match"]
    assert pipeline.resolve_range("match", "materials") == ["match", "materials"]
    assert pipeline.resolve_range("match", None, "deep") == ["match", "deep", "merge"]
    assert pipeline.resolve_range("match", "match", "deep") == ["match"]


def test_to_before_from_is_error():
    with pytest.raises(pipeline.StagePlanError):
        pipeline.resolve_range("render", "parse")


def test_unknown_stage_is_error():
    with pytest.raises(pipeline.StagePlanError):
        pipeline.resolve_range("nope", None)


def test_llm_stages_selection():
    plan = ["parse", "infer", "crawl", "match", "deep", "merge"]
    assert pipeline.stages_needing_llm(plan) == ["parse", "infer", "deep"]


# ---------------------------------------------------------------- build_stage_cmd
def test_parse_requires_resume():
    with pytest.raises(pipeline.StagePlanError):
        pipeline.build_stage_cmd("parse", make_args(), "/tmp/run")


def test_parse_cmd_contains_output_dir(tmp_path):
    cmd = pipeline.build_stage_cmd("parse", make_args(resume=str(tmp_path / "cv.md")), str(tmp_path))
    assert "parse_resume.py" in cmd[1]
    assert "--output-dir" in cmd


def test_crawl_uses_run_state_params(tmp_path):
    cmd = pipeline.build_stage_cmd("crawl", make_args(), str(tmp_path))
    params = cmd[cmd.index("--params") + 1]
    assert params.endswith(str(Path("state") / "crawl_params.json"))


def test_crawl_headless_flag_matches_namespace(tmp_path):
    """回归：argparse 里只有 headless，没有 no_headless（曾 AttributeError）。"""
    assert "--headless" in pipeline.build_stage_cmd("crawl", make_args(headless=True), str(tmp_path))
    assert "--no-headless" in pipeline.build_stage_cmd("crawl", make_args(headless=False), str(tmp_path))
    real = pipeline.build_parser().parse_args([])
    assert pipeline.build_stage_cmd("crawl", real, str(tmp_path))[-1] == "--headless"


def test_parse_needs_compiler_to_allocate_a_run(tmp_path):
    with pytest.raises(pipeline.StagePlanError, match='运行目录'):
        pipeline.build_stage_cmd("parse", make_args(resume=str(tmp_path / "cv.md")), None)


def test_deep_adds_workers(tmp_path):
    cmd = pipeline.build_stage_cmd("deep", make_args(workers=6), str(tmp_path))
    assert cmd[cmd.index("--workers") + 1] == "6"


def test_verify_allow_split(tmp_path):
    cmd = pipeline.build_stage_cmd("verify", make_args(allow="K8s,Redis"), str(tmp_path))
    allows = [cmd[i + 1] for i, t in enumerate(cmd) if t == "--allow"]
    assert allows == ["K8s", "Redis"]


def test_post_stage_hooks(tmp_path):
    assert "write_application_md.py" in pipeline.post_stage_cmd("materials", make_args(), str(tmp_path))[1]
    assert pipeline.post_stage_cmd("render", make_args(), str(tmp_path)) is None
    assert pipeline.post_stage_cmd("crawl", make_args(), str(tmp_path)) is None


def test_help_exits_zero():
    with pytest.raises(SystemExit) as e:
        pipeline.build_parser().parse_args(["--help"])
    assert e.value.code == 0


def test_dry_run_new_run_dir_uses_placeholder(capsys):
    """回归：dry-run 且 run_dir 尚未创建时，不能打印 `--run-dir ""`。"""
    rc = pipeline.main(["cv.md", "--to", "crawl", "--dry-run"])
    out = capsys.readouterr().out
    assert rc == 0
    assert "<本轮新建运行目录>" in out
    assert '""' not in out


# ---------------------------------------------------------------- 快速模式候选池
def test_ensure_qualified_pool_writes_tier1_tier2(tmp_path):
    import json
    (tmp_path / "state").mkdir()
    scored = {
        "tier1": [{"job_id": "a", "title": "后端", "score": 90, "category": "qualified"}],
        "tier2": [{"job_id": "b", "title": "数据", "score": 70, "category": "qualified"}],
        "tier3": [{"job_id": "c", "title": "运维", "score": 40, "category": "need_optimization"}],
        "tier4": [],
        "meta": {},
    }
    (tmp_path / "state" / "scored_jobs.json").write_text(
        json.dumps(scored, ensure_ascii=False), encoding="utf-8")
    rc = pipeline.ensure_qualified_pool(str(tmp_path))
    assert rc == 0
    rows = json.loads((tmp_path / "state" / "qualified_jobs.json").read_text(encoding="utf-8"))
    assert [r["job_id"] for r in rows] == ["a", "b"]


def test_ensure_qualified_pool_does_not_overwrite(tmp_path):
    import json
    (tmp_path / "state").mkdir()
    pool = tmp_path / "state" / "qualified_jobs.json"
    pool.write_text(json.dumps([{"job_id": "keep"}], ensure_ascii=False), encoding="utf-8")
    (tmp_path / "state" / "scored_jobs.json").write_text(
        json.dumps({"tier1": [{"job_id": "new"}], "tier2": []}, ensure_ascii=False), encoding="utf-8")
    assert pipeline.ensure_qualified_pool(str(tmp_path)) == 0
    assert json.loads(pool.read_text(encoding="utf-8"))[0]["job_id"] == "keep"


def test_stage_model_only_overrides_its_stage():
    parser = pipeline.build_parser()
    args = parser.parse_args(['r.md', '--to', 'materials', '--model', 'global-model',
                              '--stage-model', 'deep=mm', '--stage-model', 'materials=mt'])
    args.stage_models = pipeline.parse_stage_models(args.stage_model)
    assert pipeline.stage_llm_environment(args, 'match') == {}
    assert pipeline.stage_llm_environment(args, 'deep')['ZHAOPIN_LLM_MODEL'] == 'mm'
    assert pipeline.stage_llm_environment(args, 'materials')['ZHAOPIN_LLM_MODEL'] == 'mt'
    assert pipeline.stage_llm_environment(args, 'infer')['ZHAOPIN_LLM_MODEL'] == 'global-model'


def test_stage_model_rejects_unknown_stage():
    with pytest.raises(pipeline.StagePlanError):
        pipeline.parse_stage_models(['nope=model'])


def test_explicit_zero_limits_are_forwarded(tmp_path):
    args = make_args(count=0, top_n=0)
    for stage, flag in [('infer', '--count'), ('crawl', '--count'), ('match', '--top')]:
        cmd = pipeline.build_stage_cmd(stage, args, str(tmp_path))
        assert cmd[cmd.index(flag) + 1] == '0'


def test_resume_argument_is_checked_before_resuming_latest(tmp_path, monkeypatch, capsys):
    run = tmp_path / 'first'
    (run / 'state').mkdir(parents=True)
    (run / 'state/resume_text.txt').write_text('第一份简历', encoding='utf-8')
    second = tmp_path / 'second.md'
    second.write_text('第二份简历', encoding='utf-8')
    monkeypatch.setattr(pipeline, 'get_latest_run_dir', lambda: str(run))
    monkeypatch.setattr(pipeline, 'run_cmd', lambda *a, **k: pytest.fail('简历不一致时不得执行'))
    assert pipeline.main([str(second), '--from', 'materials']) == 1
    assert '简历与运行目录绑定的原文不一致' in capsys.readouterr().err

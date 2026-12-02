#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""智联招聘自动投递 —— 十阶段流水线编排。

设计要点（与 BOSS 版一致，见 PLAN.md）：
- 默认只跑 `--from` 指定的那一个阶段；只有显式给 `--to` 时才连跑区间。
  这样每一段都能独立重跑、独立排错，不会"一键到底"把没验证的东西连起来。
- 每个阶段都是一次子进程调用，失败即停，并打印从失败阶段续跑的命令。
- LLM 阶段前先跑 llm_check --no-call 做配置预检：没配 key 就不要浪费一半流程才报错。
- apply（真正投递）永远不在流水线内：结尾只打印手动命令，投不投由人决定。

退出码：0 正常；1 阶段失败；3 配置/预检失败。
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

from paths import create_run_dir, crawl_params_path, get_latest_run_dir, latest_pointer
from utils.log import write_json, write_text
from utils.run_log import RunLog

HERE = Path(__file__).resolve().parent            # scripts/
PROJECT_ROOT = HERE.parent
PY = sys.executable

STAGES = ["parse", "infer", "crawl", "match", "deep", "merge", "materials", "verify", "render"]
# 这些阶段会调用大模型，跑之前必须先过配置预检
LLM_STAGES = ("parse", "infer", "deep", "materials")


class StagePlanError(Exception):
    """计划解析错误（参数自相矛盾等），调用方按退出码 3 处理。"""


# ---------------------------------------------------------------- 计划解析
def resolve_range(start: str | None, end: str | None, match_mode: str = "quick") -> list[str]:
    """把 --from/--to 解析成要执行的阶段列表。

    - 不给 from 时从第一阶段开始；
    - 只给 from 时只跑这一个（这是默认语义，避免误连跑）；
    - 给 to 时跑 from..to 的闭区间；
    - `--from match` 在 deep 模式下默认执行到 merge。显式 --to 保留指定停点。
    """
    if start is None:
        start = STAGES[0]
    if start not in STAGES:
        raise StagePlanError(f"未知阶段: {start}（可选: {', '.join(STAGES)}）")
    if end is not None and end not in STAGES:
        raise StagePlanError(f"未知阶段: {end}（可选: {', '.join(STAGES)}）")

    i = STAGES.index(start)
    if end is None:
        j = i
    else:
        j = STAGES.index(end)
        if j < i:
            raise StagePlanError(f"--to {end} 在 --from {start} 之前，区间为空")
    if start == "match" and end is None and match_mode == "deep":
        j = STAGES.index("merge")
    plan = STAGES[i:j + 1]
    if "match" in plan and match_mode == "quick":
        plan = [stage for stage in plan if stage not in ("deep", "merge")]
    return plan


def stages_needing_llm(plan: list[str]) -> list[str]:
    return [s for s in plan if s in LLM_STAGES]


# ---------------------------------------------------------------- 命令拼装
def parse_stage_models(values) -> dict[str, str]:
    """--stage-model stage=model（可多次）：只覆盖对应阶段。"""
    mapping: dict[str, str] = {}
    for raw in values or []:
        stage, sep, model = str(raw).partition('=')
        stage, model = stage.strip(), model.strip()
        if not sep or not stage or not model:
            raise StagePlanError(f"--stage-model 需要 STAGE=MODEL，收到：{raw}")
        if stage not in LLM_STAGES:
            raise StagePlanError(f"--stage-model 未知阶段：{stage}（可选 {', '.join(LLM_STAGES)}）")
        mapping[stage] = model
    return mapping


def stage_llm_environment(args: argparse.Namespace, stage: str) -> dict[str, str]:
    """Override the stage subprocess configuration without logging credentials."""
    if stage not in LLM_STAGES:
        return {}
    model = (getattr(args, 'stage_models', None) or {}).get(stage) or args.model
    return {key: value for key, value in (
        ("ZHAOPIN_LLM_MODEL", model),
        ("ZHAOPIN_LLM_BASE_URL", args.base_url),
        ("ZHAOPIN_LLM_API_KEY", args.api_key),
    ) if value is not None}


def build_stage_cmd(stage: str, args: argparse.Namespace, run_dir: str | None) -> list[str]:
    """为单个阶段拼出 argv。所有路径都显式传，避免子进程猜默认值。"""
    py = PY
    scripts = str(PROJECT_ROOT / "scripts")

    def p(name: str) -> str:
        return str(Path(scripts) / name)

    if stage == "parse":
        if not args.resume:
            raise StagePlanError("parse 阶段需要简历文件路径（第一个位置参数）")
        cmd = [py, p("stages/parse_resume.py"), str(Path(args.resume).resolve())]
        if not run_dir:
            raise StagePlanError("parse 阶段缺少本轮运行目录")
        cmd += ["--output-dir", run_dir]
        if args.force:
            cmd.append("--force")
        return cmd

    if stage == "infer":
        cmd = [py, p("stages/infer_params.py"), run_dir or ""]
        if args.city:
            cmd += ["--city", args.city]
        if args.keywords:
            cmd += ["--keywords", args.keywords]
        if args.count is not None:
            cmd += ["--count", str(args.count)]
        if args.match_mode:
            cmd += ["--match-mode", args.match_mode]
        return cmd

    if stage == "crawl":
        params = str(Path(run_dir or "") / "state" / "crawl_params.json")
        cmd = [py, p("stages/crawl_jobs.py"), "--params", params, "--run-dir", run_dir or ""]
        if args.count is not None:
            cmd += ["--count", str(args.count)]
        cmd.append("--headless" if args.headless else "--no-headless")
        return cmd

    if stage == "match":
        profile = str(Path(run_dir or "") / "state" / "profile.json")
        mode = args.match_mode or "quick"
        cmd = [py, p("stages/run_matcher.py"), "--mode", mode,
               "--profile", profile, "--output-dir", run_dir or ""]
        if args.top_n is not None:
            cmd += ["--top", str(args.top_n)]
        if getattr(args, 'csv', None):
            cmd += ["--csv", str(Path(args.csv).resolve())]
        return cmd

    if stage == "deep":
        cmd = [py, p("stages/deep_analyze.py"), run_dir or ""]
        if args.workers:
            cmd += ["--workers", str(args.workers)]
        return cmd

    if stage == "merge":
        profile = str(Path(run_dir or "") / "state" / "profile.json")
        cmd = [py, p("stages/run_matcher.py"), "--mode", "deep", "--merge",
               "--profile", profile, "--output-dir", run_dir or ""]
        if args.force:
            cmd.append("--force")
        return cmd

    if stage == "materials":
        cmd = [py, p("stages/gen_materials.py"), run_dir or ""]
        if args.only:
            cmd += ["--only", args.only]
        if args.greeting_mode:
            cmd += ["--greeting-mode", args.greeting_mode]
        if args.resume_mode:
            cmd += ["--resume-mode", args.resume_mode]
        if args.workers:
            cmd += ["--workers", str(args.workers)]
        if args.force:
            cmd.append("--force")
        return cmd

    if stage == "verify":
        cmd = [py, p("verify/verify_no_fabrication.py"), run_dir or "", "--pre-render"]
        if args.greeting_mode == "skip":
            cmd.append("--skip-greeting")
        if args.resume_mode == "skip":
            cmd.append("--skip-resume")
        if args.only:
            cmd += ["--only", args.only]
        if args.allow:
            for w in str(args.allow).split(","):
                if w.strip():
                    cmd += ["--allow", w.strip()]
        return cmd

    if stage == "render":
        cmd = [py, p("deliver/render.py"), run_dir or ""]
        if args.only:
            cmd += ["--only", args.only]
        if args.name:
            cmd += ["--name", args.name]
        cmd.append("--headless" if args.headless else "")
        return [c for c in cmd if c != ""]

    raise StagePlanError(f"未实现的阶段: {stage}")


def ensure_qualified_pool(run_dir: str, *, dry_run: bool = False, force: bool = False) -> int:
    """快速模式没有 merge 阶段，但下游（materials/apply）只认 qualified_jobs.json。

    这里从 tier1+tier2 直接合成候选池，语义与 run_matcher --merge 一致：
    写入 CSV 字段与匹配分，顺序即下游 1-based 序号。
    """
    scored = Path(run_dir) / "state" / "scored_jobs.json"
    out = Path(run_dir) / "state" / "qualified_jobs.json"
    print(f"\n[快速模式] 从 {scored.name} 的 tier1+tier2 合成 {out.name}")
    if dry_run:
        return 0
    if out.exists() and not force:
        print(f"[跳过] {out.name} 已存在（加 --force 才覆盖）")
        return 0
    if not scored.exists():
        print(f"[失败] 找不到 {scored}", file=sys.stderr)
        return 1
    data = json.loads(scored.read_text(encoding="utf-8"))
    rows: list[dict] = []
    for tier in ("tier1", "tier2"):
        rows.extend(data.get(tier) or [])
    from zhilian.parsers import JOB_FIELDS
    rows = [{k: r.get(k, "") for k in (*JOB_FIELDS, "score")} for r in rows]
    write_json(out, rows)
    print(f"[完成] 候选池 {len(rows)} 条 → {out}")
    return 0


def post_stage_cmd(stage: str, args: argparse.Namespace, run_dir: str | None) -> list[str] | None:
    """材料生成后同步交付 Markdown。"""
    scripts = PROJECT_ROOT / "scripts"
    if stage == "materials":
        cmd = [PY, str(scripts / "deliver" / "write_application_md.py"), run_dir or ""]
        if args.only:
            cmd += ["--only", args.only]
        if args.greeting_mode == "skip":
            cmd.append("--skip-greeting")
        if args.resume_mode == "skip":
            cmd.append("--skip-resume")
        return cmd
    return None


# ---------------------------------------------------------------- 执行
def run_cmd(cmd: list[str], *, dry_run: bool, env_overrides=None) -> int:
    printable = " ".join(shlex.quote(c) if os.name != "nt" else _win_quote(c) for c in cmd)
    print(f"\n$ {printable}")
    if dry_run:
        return 0
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env["PYTHONPATH"] = str(PROJECT_ROOT / "scripts")
    env.update(env_overrides or {})
    try:
        return subprocess.call(cmd, cwd=str(PROJECT_ROOT), env=env)
    except KeyboardInterrupt:
        print("\n[中断] 用户取消")
        return 130


def _win_quote(s: str) -> str:
    if not s:
        return '""'
    return f'"{s}"' if (" " in s or "\t" in s) else s


def precheck_llm(args: argparse.Namespace, *, dry_run: bool, stages) -> int:
    """按阶段预检模型配置：配置错的阶段不能再等到跑一半才暴露。"""
    for stage in stages:
        if stage == "materials":
            targets = []
            if args.greeting_mode in (None, "ai"):
                targets.append("greeting")
            if args.resume_mode in (None, "ai"):
                targets.append("resume")
        else:
            targets = [stage]
        for target in targets:
            cmd = [PY, str(PROJECT_ROOT / "scripts" / "stages" / "llm_check.py"),
                   "--no-call", "--stage", target]
            code = run_cmd(cmd, dry_run=dry_run, env_overrides=stage_llm_environment(args, stage))
            if code != 0:
                return code
    return 0


def check_pipeline_models(args, stages):
    rc = precheck_llm(args, dry_run=args.dry_run, stages=stages)
    if rc:
        print("\n[预检失败] LLM 配置不完整。请设置 ZHAOPIN_LLM_API_KEY 或 ANTHROPIC_API_KEY / "
              "OPENAI_API_KEY，或加 --api-key。流水线未进入任何业务阶段。", file=sys.stderr)
    return 3 if rc else 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="pipeline.py",
        description="智联招聘自动投递 · 十阶段流水线（默认只跑一个阶段，--to 才连跑）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""示例：
  python scripts/pipeline.py 简历.pdf                      # 只跑 parse
  python scripts/pipeline.py --run-dir runs/2026-12-01_13-00-00 --from infer
  python scripts/pipeline.py 简历.pdf --to crawl --city 杭州 --keywords "Python后端"
  python scripts/pipeline.py --run-dir runs/xxx --from match --to materials
  python scripts/pipeline.py --run-dir runs/xxx --from render --dry-run
""",
    )
    ap.add_argument("resume", nargs="?", help="简历文件（pdf/docx/md/txt），parse 阶段必填；续跑时可指定以核对原始简历")
    ap.add_argument("--run-dir", default=None, help="指定已有运行目录；省略则新建 runs/<ts>")
    ap.add_argument("--from", dest="start", default=None, help=f"起始阶段，默认 {STAGES[0]}")
    ap.add_argument("--to", dest="end", default=None, help="结束阶段（含），省略则只跑 from 一个阶段")
    ap.add_argument("--dry-run", action="store_true", help="只打印命令，不执行")
    ap.add_argument("--force", action="store_true", help="允许覆盖已有产物（parse/materials）")
    ap.add_argument("--match-mode", choices=["quick", "deep"], default=None)
    ap.add_argument("--csv", help="匹配阶段使用指定的历史岗位 CSV")
    ap.add_argument("--top-n", type=int, default=None, help="深度模式预筛数量")
    ap.add_argument("--workers", type=int, default=None, help="并发线程数")
    ap.add_argument("--only", default=None, help="只处理某些序号，如 1,3-5")
    ap.add_argument("--greeting-mode", choices=["ai", "default", "skip"], default=None)
    ap.add_argument("--resume-mode", choices=["ai", "skip"], default=None)
    ap.add_argument("--city", default=None, help="覆盖推断出的城市，多个用逗号分隔")
    ap.add_argument("--keywords", default=None, help="覆盖推断出的关键词，多个用逗号分隔")
    ap.add_argument("--count", type=int, default=None, help="每个关键词和城市组合的采集上限")
    ap.add_argument("--name", default=None, help="渲染时使用的姓名（默认取 profile）")
    ap.add_argument("--model", default=None)
    ap.add_argument("--stage-model", dest="stage_model", action="append", default=[],
                    metavar="STAGE=MODEL",
                    help=f"按阶段覆盖模型（可多次），STAGE ∈ {', '.join(LLM_STAGES)}")
    ap.add_argument("--base-url", default=None)
    ap.add_argument("--api-key", default=None)
    ap.add_argument("--headless", dest="headless", action="store_true", default=True)
    ap.add_argument("--no-headless", dest="headless", action="store_false")
    ap.add_argument("--allow", default=None, help="反造假校验白名单词，逗号分隔")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    try:
        args.stage_models = parse_stage_models(args.stage_model)
        start = args.start or "parse"
        run_dir = args.run_dir or (get_latest_run_dir() if start != "parse" else None)
        if run_dir:
            run_dir = str(Path(run_dir).resolve())
        elif start != "parse":
            raise StagePlanError(f"阶段 {start} 需要运行目录，请用 --run-dir 指定或先运行 parse")
        params = {}
        if run_dir and Path(crawl_params_path(run_dir)).is_file():
            params = json.loads(Path(crawl_params_path(run_dir)).read_text(encoding="utf-8"))
            if not isinstance(params, dict):
                raise StagePlanError("crawl_params.json 必须是对象")
        configured_mode = params.get("match_mode")
        args.match_mode = args.match_mode or (configured_mode if configured_mode in ("quick", "deep") else "quick")
        if args.top_n is None and isinstance(params.get("top_n"), int):
            args.top_n = params["top_n"]
        plan = resolve_range(args.start, args.end, args.match_mode)
        if args.resume_mode == "skip":
            plan = [stage for stage in plan if stage != "render"]
        if not plan:
            raise StagePlanError("没有可执行阶段")
        if "parse" in plan and not args.resume:
            raise StagePlanError("parse 阶段需要简历文件路径")
        if not args.dry_run and "parse" not in plan and not Path(run_dir).is_dir():
            raise StagePlanError("运行目录不存在，请检查 --run-dir")
    except (StagePlanError, OSError, ValueError) as exc:
        print(f"[计划错误] {exc}", file=sys.stderr)
        return 3

    print("=" * 72)
    print("智联招聘自动投递 · 流水线")
    print(f"运行目录: {run_dir or '(本轮自动新建)'}")
    print(f"阶段计划: {' -> '.join(plan)}" + ("   [dry-run]" if args.dry_run else ""))
    print("=" * 72)

    llm_stages = stages_needing_llm(plan)
    if args.dry_run:
        return execute_pipeline(args, plan, run_dir, llm_stages)
    new_run = not run_dir
    try:
        if llm_stages and (new_run or not Path(run_dir).is_dir()):
            rc = check_pipeline_models(args, llm_stages)
            if rc:
                return rc
            llm_stages = []
        if new_run:
            run_dir = create_run_dir(publish=False)
            print(f"[本轮] {run_dir}")
        log = RunLog(run_dir, 'pipeline')
        return log.run(execute_pipeline, args, plan, run_dir, llm_stages, new_run, log)
    except (OSError, ValueError) as exc:
        print(f"[失败] {exc}", file=sys.stderr)
        return 1


def execute_pipeline(args, plan, run_dir, llm_stages, new_run=False, log=None):
    def step(name, operation, *values, **kwargs):
        if log:
            return log.step(name, operation, *values, **kwargs)
        return operation(*values, **kwargs)

    if log and args.resume and "parse" not in plan:
        def check_source():
            from stages.parse_resume import check_resume_source, read_resume_source

            check_resume_source(run_dir, read_resume_source(args.resume))
            return 0

        step("check_resume", check_source)

    # LLM 预检：只要有 LLM 阶段就先检查配置
    if llm_stages:
        rc = step("llm_check", check_pipeline_models, args, llm_stages)
        if rc != 0:
            return rc

    for stage in plan:
        try:
            # dry-run 且本轮的 run_dir 还没建出来时，用占位符展示，
            # 免得打印出 `--run-dir ""` 这种看起来像 bug 的命令。
            stage_dir = run_dir or ("<本轮新建运行目录>" if args.dry_run else None)
            cmd = build_stage_cmd(stage, args, stage_dir)
        except StagePlanError as e:
            print(f"[计划错误] {e}", file=sys.stderr)
            return 3

        if stage == "merge" and "match" in plan and "--force" not in cmd:
            cmd.append("--force")
        rc = step(stage, run_cmd, cmd, dry_run=args.dry_run, env_overrides=stage_llm_environment(args, stage))
        if rc != 0:
            print(f"\n[失败] 阶段 {stage} 退出码 {rc}", file=sys.stderr)
            print(f"续跑命令: python scripts/pipeline.py --run-dir \"{run_dir}\" --from {stage}",
                  file=sys.stderr)
            return 130 if rc == 130 else 1

        if stage == "parse" and new_run:
            def publish_latest():
                write_text(latest_pointer(), run_dir)
                return 0

            step("publish_latest", publish_latest)

        extra = post_stage_cmd(stage, args, stage_dir)
        if extra:
            rc = step("write_application_md", run_cmd, extra, dry_run=args.dry_run)
            if rc != 0:
                print(f"\n[失败] {stage} 的后处理退出码 {rc}", file=sys.stderr)
                return 1

        # 快速模式：没有 merge 也要给下游一份候选池
        if stage == "match" and args.match_mode == "quick":
            rc = step("build_qualified_pool", ensure_qualified_pool, stage_dir, dry_run=args.dry_run, force=True)
            if rc != 0:
                return 1

    print("\n" + "=" * 72)
    print("流水线完成。")
    if run_dir:
        print(f"产物目录: {run_dir}")
        print("\n下一步（投递需手动确认，程序不会自动投）：")
        print(f'  python scripts/deliver/apply.py "{run_dir}"            # 只看计划')
        print(f'  python scripts/deliver/apply.py "{run_dir}" --yes    # 真正投递')
    print("=" * 72)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

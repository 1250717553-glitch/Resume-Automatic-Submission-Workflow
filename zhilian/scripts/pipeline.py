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
import os
import shlex
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent            # scripts/
PROJECT_ROOT = HERE.parent
PY = sys.executable

STAGES = ["parse", "infer", "crawl", "match", "deep", "merge", "materials", "verify", "render"]
# 这些阶段会调用大模型，跑之前必须先过配置预检
LLM_STAGES = ["parse", "infer", "match", "deep", "materials"]


class StagePlanError(Exception):
    """计划解析错误（参数自相矛盾等），调用方按退出码 3 处理。"""


# ---------------------------------------------------------------- 计划解析
def resolve_range(start: str | None, end: str | None) -> list[str]:
    """把 --from/--to 解析成要执行的阶段列表。

    - 不给 from 时从第一阶段开始；
    - 只给 from 时只跑这一个（这是默认语义，避免误连跑）；
    - 给 to 时跑 from..to 的闭区间；
    - `--from match` 隐含把终点展开到 merge，否则 match 产出的中间态没人消费。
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
    # match 的隐含终点
    if start == "match" and STAGES.index("merge") > j:
        j = STAGES.index("merge")
    return STAGES[i:j + 1]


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


def stage_llm_flags(args: argparse.Namespace, stage: str) -> list[str]:
    """该阶段真正生效的 LLM 参数：阶段模型 > 全局模型。"""
    flags: list[str] = []
    model = (getattr(args, 'stage_models', None) or {}).get(stage) or args.model
    if model:
        flags += ["--model", model]
    if args.base_url:
        flags += ["--base-url", args.base_url]
    if args.api_key:
        flags += ["--api-key", args.api_key]
    return flags


def build_stage_cmd(stage: str, args: argparse.Namespace, run_dir: str | None) -> list[str]:
    """为单个阶段拼出 argv。所有路径都显式传，避免子进程猜默认值。"""
    py = PY
    scripts = str(PROJECT_ROOT / "scripts")

    def p(name: str) -> str:
        return str(Path(scripts) / name)

    common_llm: list[str] = stage_llm_flags(args, stage)

    if stage == "parse":
        if not args.resume:
            raise StagePlanError("parse 阶段需要简历文件路径（第一个位置参数）")
        cmd = [py, p("stages/parse_resume.py"), str(Path(args.resume).resolve())]
        if run_dir:
            # 不传 --output-dir 时 parse_resume 自己建 runs/<ts>
            cmd += ["--output-dir", run_dir]
        if args.force:
            cmd.append("--force")
        return cmd + common_llm

    if stage == "infer":
        cmd = [py, p("stages/infer_params.py"), run_dir or ""]
        if args.city:
            cmd += ["--city", args.city]
        if args.keywords:
            cmd += ["--keywords", args.keywords]
        if args.count:
            cmd += ["--count", str(args.count)]
        if args.match_mode:
            cmd += ["--match-mode", args.match_mode]
        return cmd + common_llm

    if stage == "crawl":
        params = str(Path(run_dir or "") / "state" / "crawl_params.json")
        cmd = [py, p("stages/crawl_jobs.py"), "--params", params, "--run-dir", run_dir or ""]
        if args.count:
            cmd += ["--count", str(args.count)]
        cmd.append("--headless" if args.headless else "--no-headless")
        return cmd

    if stage == "match":
        profile = str(Path(run_dir or "") / "state" / "profile.json")
        mode = args.match_mode or "quick"
        cmd = [py, p("stages/run_matcher.py"), "--mode", mode,
               "--profile", profile, "--output-dir", run_dir or ""]
        if args.top_n:
            cmd += ["--top", str(args.top_n)]
        return cmd + common_llm

    if stage == "deep":
        cmd = [py, p("stages/deep_analyze.py"), run_dir or ""]
        if args.workers:
            cmd += ["--workers", str(args.workers)]
        return cmd + common_llm

    if stage == "merge":
        profile = str(Path(run_dir or "") / "state" / "profile.json")
        cmd = [py, p("stages/run_matcher.py"), "--mode", "deep", "--merge",
               "--profile", profile, "--output-dir", run_dir or ""]
        if args.top_n:
            cmd += ["--top", str(args.top_n)]
        return cmd + common_llm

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
        return cmd + common_llm

    if stage == "verify":
        cmd = [py, p("verify/verify_no_fabrication.py"), run_dir or ""]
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
    只保留纯 CSV 字段，顺序即下游 1-based 序号；已存在且未 --force 不覆盖。
    """
    import json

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
    try:
        sys.path.insert(0, str(PROJECT_ROOT / "scripts"))
        from zhilian.parsers import JOB_FIELDS  # type: ignore
        fields = list(JOB_FIELDS)
    except Exception:
        fields = None
    if fields:
        rows = [{k: r.get(k, "") for k in fields} for r in rows]
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[完成] 候选池 {len(rows)} 条 → {out}")
    return 0


def post_stage_cmd(stage: str, args: argparse.Namespace, run_dir: str | None) -> list[str] | None:
    """某些阶段天然带一个"顺手"的后处理：materials→写 md，render→验图。"""
    scripts = PROJECT_ROOT / "scripts"
    if stage == "materials":
        cmd = [PY, str(scripts / "deliver" / "write_application_md.py"), run_dir or ""]
        if args.only:
            cmd += ["--only", args.only]
        return cmd
    if stage == "render":
        return [PY, str(scripts / "verify" / "verify_image.py"), str(Path(run_dir or "") / "deliver"),
                "--all"]
    return None


# ---------------------------------------------------------------- 执行
def run_cmd(cmd: list[str], *, dry_run: bool) -> int:
    printable = " ".join(shlex.quote(c) if os.name != "nt" else _win_quote(c) for c in cmd)
    print(f"\n$ {printable}")
    if dry_run:
        return 0
    env = dict(os.environ)
    env.setdefault("PYTHONIOENCODING", "utf-8")
    env["PYTHONPATH"] = str(PROJECT_ROOT / "scripts")
    try:
        return subprocess.call(cmd, cwd=str(PROJECT_ROOT), env=env)
    except KeyboardInterrupt:
        print("\n[中断] 用户取消")
        return 130


def _win_quote(s: str) -> str:
    if not s:
        return '""'
    return f'"{s}"' if (" " in s or "\t" in s) else s


def precheck_llm(args: argparse.Namespace, *, dry_run: bool, stages=None) -> int:
    """按阶段预检模型配置：配置错的阶段不能再等到跑一半才暴露。"""
    targets = list(stages or LLM_STAGES)
    checked: set[tuple] = set()
    for stage in targets:
        flags = stage_llm_flags(args, stage)
        signature = tuple(flags)
        if signature in checked:
            continue
        checked.add(signature)
        cmd = [PY, str(PROJECT_ROOT / "scripts" / "stages" / "llm_check.py"),
               "--no-call", "--stage", stage] + flags
        code = run_cmd(cmd, dry_run=dry_run)
        if code != 0:
            return code
    return 0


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
    ap.add_argument("resume", nargs="?", help="简历文件（pdf/docx/md/txt），parse 阶段需要")
    ap.add_argument("--run-dir", default=None, help="指定已有运行目录；省略则新建 runs/<ts>")
    ap.add_argument("--from", dest="start", default=None, help=f"起始阶段，默认 {STAGES[0]}")
    ap.add_argument("--to", dest="end", default=None, help="结束阶段（含），省略则只跑 from 一个阶段")
    ap.add_argument("--dry-run", action="store_true", help="只打印命令，不执行")
    ap.add_argument("--force", action="store_true", help="允许覆盖已有产物（parse/materials）")
    ap.add_argument("--match-mode", choices=["quick", "deep"], default=None)
    ap.add_argument("--top-n", type=int, default=None, help="深度模式预筛数量")
    ap.add_argument("--workers", type=int, default=None, help="并发线程数")
    ap.add_argument("--only", default=None, help="只处理某些序号，如 1,3-5")
    ap.add_argument("--greeting-mode", choices=["ai", "default", "skip"], default=None)
    ap.add_argument("--resume-mode", choices=["ai", "skip"], default=None)
    ap.add_argument("--city", default=None, help="覆盖推断出的城市，多个用逗号分隔")
    ap.add_argument("--keywords", default=None, help="覆盖推断出的关键词，多个用逗号分隔")
    ap.add_argument("--count", type=int, default=None, help="每个关键词抓取数量上限")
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
        plan = resolve_range(args.start, args.end)
        args.stage_models = parse_stage_models(args.stage_model)
    except StagePlanError as e:
        print(f"[计划错误] {e}", file=sys.stderr)
        return 3

    # 运行目录：parse 负责新建；其他阶段必须显式给或从 LATEST 取
    run_dir = args.run_dir
    if not run_dir:
        try:
            sys.path.insert(0, str(PROJECT_ROOT / "scripts"))
            import paths  # type: ignore
            if plan[0] == "parse":
                run_dir = None  # 交给 parse_resume 建
            else:
                run_dir = paths.get_latest_run_dir()
        except Exception:
            run_dir = None
    if run_dir:
        run_dir = str(Path(run_dir).resolve())
    elif plan[0] != "parse":
        print(f"[计划错误] 阶段 {plan[0]} 需要运行目录：请用 --run-dir 指定，"
              f"或先运行 parse 阶段生成 runs/<ts>。", file=sys.stderr)
        return 3

    print("=" * 72)
    print("智联招聘自动投递 · 流水线")
    print(f"运行目录: {run_dir or '(parse 阶段自动新建)'}")
    print(f"阶段计划: {' -> '.join(plan)}" + ("   [dry-run]" if args.dry_run else ""))
    print("=" * 72)

    # LLM 预检：只要有 LLM 阶段就先检查配置
    if stages_needing_llm(plan):
        rc = precheck_llm(args, dry_run=args.dry_run)
        if rc != 0:
            print("\n[预检失败] LLM 配置不完整。请设置 ZHAOPIN_LLM_API_KEY 或 ANTHROPIC_API_KEY / "
                  "OPENAI_API_KEY，或加 --api-key。流水线未进入任何业务阶段。", file=sys.stderr)
            return 3

    for stage in plan:
        try:
            # dry-run 且本轮的 run_dir 还没建出来时，用占位符展示，
            # 免得打印出 `--run-dir ""` 这种看起来像 bug 的命令。
            stage_dir = run_dir or ("<本轮新建运行目录>" if args.dry_run else None)
            cmd = build_stage_cmd(stage, args, stage_dir)
        except StagePlanError as e:
            print(f"[计划错误] {e}", file=sys.stderr)
            return 3

        rc = run_cmd(cmd, dry_run=args.dry_run)
        if rc != 0:
            print(f"\n[失败] 阶段 {stage} 退出码 {rc}", file=sys.stderr)
            print(f"续跑命令: python scripts/pipeline.py --run-dir \"{run_dir}\" --from {stage}",
                  file=sys.stderr)
            return 1

        # parse 阶段会新建 runs/<ts>：把它取回来，后续阶段（同一次 --to 连跑）必须用它
        if stage == "parse" and not run_dir and not args.dry_run:
            try:
                sys.path.insert(0, str(PROJECT_ROOT / "scripts"))
                import paths  # type: ignore
                run_dir = str(Path(paths.get_latest_run_dir()).resolve())
                print(f"运行目录: {run_dir}")
            except Exception as e:
                print(f"[计划错误] parse 完成但取不到运行目录：{e}", file=sys.stderr)
                return 1

        extra = post_stage_cmd(stage, args, stage_dir)
        if extra:
            rc = run_cmd(extra, dry_run=args.dry_run)
            if rc != 0:
                print(f"\n[失败] {stage} 的后处理退出码 {rc}", file=sys.stderr)
                return 1

        # 快速模式：没有 merge 也要给下游一份候选池
        if stage == "match" and "merge" not in plan and run_dir:
            rc = ensure_qualified_pool(run_dir, dry_run=args.dry_run, force=args.force)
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

"""深度分析阶段 CLI：读 deep 候选，逐岗调 LLM，写 deep_results 与 match_analysis。

用法::

    python scripts/stages/deep_analyze.py <run_dir> [--workers 4]

- 输入：``intermediate/deep_candidates.json``（run_matcher --mode deep 产出）+ ``state/profile.json``
- 输出：
    * ``intermediate/deep_results.json``  —— ``{job_id: {score, verdict, reasons, gaps, suggestions}}``
    * ``state/match_analysis.json``       —— ``{job_id: {score, verdict, reasons, gaps}}``（第 8 节）

单岗失败由 deep.deep_analyze_one 内部回退到规则分数并标 ``llm_error``，不中断整批。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from paths import (  # noqa: E402
    profile_path,
    match_analysis_path,
    intermediate_dir,
)
from matcher.deep import deep_analyze_many  # noqa: E402


def _read_json(path: str):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def _write_json(path: str, data) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description='深度分析：逐岗位 LLM 语义匹配')
    parser.add_argument('run_dir', help='运行目录')
    parser.add_argument('--workers', type=int, default=4, help='并发数（默认 4）')
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    run_dir = str(Path(args.run_dir).resolve())

    cand_path = Path(intermediate_dir(run_dir)) / 'deep_candidates.json'
    if not cand_path.exists():
        print(f'[deep] 未找到候选文件 {cand_path}，请先跑 run_matcher --mode deep')
        return 1
    candidates = _read_json(str(cand_path))
    if not candidates:
        _write_json(str(Path(intermediate_dir(run_dir)) / 'deep_results.json'), {})
        _write_json(match_analysis_path(run_dir), {})
        print('[deep] 候选为空，已写本轮空结果')
        return 0

    prof_path = profile_path(run_dir)
    profile = _read_json(prof_path) if Path(prof_path).exists() else {}

    print(f'[deep] 读取 {len(candidates)} 个候选，并发 {args.workers} …')
    results = deep_analyze_many(candidates, profile, workers=args.workers, run_dir=run_dir)

    results_path = Path(intermediate_dir(run_dir)) / 'deep_results.json'
    _write_json(str(results_path), results)

    # match_analysis.json 只保留第 8 节四个字段
    analysis = {
        jid: {
            'score': int(item.get('score') or 0),
            'verdict': str(item.get('verdict') or '不投'),
            'reasons': list(item.get('reasons') or []),
            'gaps': list(item.get('gaps') or []),
        }
        for jid, item in results.items()
    }
    _write_json(match_analysis_path(run_dir), analysis)

    errors = sum(1 for item in results.values() if item.get('llm_error'))
    print(f'[deep] 完成 {len(results)} 条（LLM 回退 {errors} 条）→ {results_path}')
    print(f'[deep] 写入 match_analysis → {match_analysis_path(run_dir)}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

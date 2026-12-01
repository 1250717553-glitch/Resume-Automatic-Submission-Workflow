"""匹配阶段 CLI：规则评分（quick）/ 深度预筛（deep）/ 合并候选池（--merge）。

用法::

    python scripts/stages/run_matcher.py --mode quick --profile state/profile.json --output-dir runs/<ts>
    python scripts/stages/run_matcher.py --mode deep  --profile state/profile.json --output-dir runs/<ts> [--top 30]
    python scripts/stages/run_matcher.py --merge --profile state/profile.json --output-dir runs/<ts> [--force]

读写约定（INTERFACES 第 6/7/8 节）：
- quick: 全部评分 → state/scored_jobs.json（含 meta）
- deep : 评分后按分数取 top-N → intermediate/deep_candidates.json（并顺带写 scored_jobs.json
         供 --merge 建立 job_id→岗位字段索引）
- --merge: 读 intermediate/deep_results.json + state/scored_jobs.json，保留 verdict=="投"
         或 score≥阈值的岗位 → state/qualified_jobs.json（list[dict]，CSV 字段子集，顺序即
         下游 1-based 序号）；已存在且非 --force 不覆盖。deep 结果同时写 state/match_analysis.json。
- 结束时统一调 report.write_matching_report 生成 deliver/matching_report.html。
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import os
import sys
from datetime import datetime
from pathlib import Path

# 让 `from paths / from matcher / from llm` 生效：scripts 加入 sys.path[0]
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from paths import (  # noqa: E402
    scored_jobs_path,
    qualified_jobs_path,
    match_analysis_path,
    intermediate_dir,
    deliver_dir,
    job_data_dir,
)
from matcher.requirements import extract_requirements  # noqa: E402
from matcher.scoring import score_job, classify  # noqa: E402
from matcher.report import write_matching_report  # noqa: E402

# 岗位 CSV 固定列（与 zhilian/parsers.JOB_FIELDS 对齐的兜底副本；
# 若 zhilian 模块已就绪则以它为准，这里只在离线条件下使用）。
CSV_FIELDS = [
    'job_id', 'title', 'company', 'company_url', 'salary', 'city', 'district',
    'degree', 'experience', 'job_type', 'scale', 'industry', 'skills', 'welfare',
    'hr_name', 'hr_title', 'hr_active', 'link', 'detail_jd', 'company_info',
    'source_keyword', 'crawled_at',
]

# merge 保留阈值：deep verdict 不是"投"时，score≥此值仍视为值得投递
MERGE_SCORE_THRESHOLD = 70

TIERS = ('tier1', 'tier2', 'tier3', 'tier4')


# ---------------------------------------------------------------------------
# 读取岗位数据
# ---------------------------------------------------------------------------

def _normalize_link(url: str) -> str:
    """规范化 link：去 fragment、去 query、去尾斜杠（与爬虫去重语义一致）。"""
    s = str(url or '').strip()
    if not s:
        return ''
    s = s.split('#', 1)[0].split('?', 1)[0]
    return s.rstrip('/')


def _dedupe_key(job: dict) -> str:
    """去重键：先 job_id，再规范化 link。"""
    jid = str(job.get('job_id') or '').strip()
    if jid:
        return 'id:' + jid
    return 'link:' + _normalize_link(job.get('link'))


def _fill_fields(job: dict) -> dict:
    """补齐 CSV 字段，空值写 ''（不写 None），并保留其它已有键。"""
    out = dict(job)
    for field in CSV_FIELDS:
        out.setdefault(field, '')
        if out[field] is None:
            out[field] = ''
    return out


def _load_csv_fallback(path: str) -> list[dict]:
    """标准库 CSV 读取兜底（zhilian.data_loader 尚不可用时使用）。

    保持同一去重语义：按 job_id 优先、规范化 link 次之；空行跳过。
    """
    rows: list[dict] = []
    seen: set[str] = set()
    with open(path, 'r', encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        for raw in reader:
            job = _fill_fields({k: (v or '') for k, v in raw.items() if k is not None})
            if not (job.get('title') or job.get('job_id') or job.get('link')):
                continue
            key = _dedupe_key(job)
            if key in seen:
                continue
            seen.add(key)
            rows.append(job)
    return rows


def load_latest_jobs() -> tuple[list[dict], str]:
    """读取 job_data/ 下最新的一个 CSV。返回 (jobs, csv_path)。

    优先用 scripts/zhilian/data_loader.load_job_data（T2 产出）；不可用时退回标准库
    CSV 读取，两套保持相同的去重语义。
    """
    files = sorted(glob.glob(os.path.join(job_data_dir(), '*.csv')))
    if not files:
        return [], ''
    latest = files[-1]
    try:
        from zhilian.data_loader import load_job_data  # type: ignore
        jobs = load_job_data([latest])
        return [_fill_fields(j) for j in jobs], latest
    except Exception:
        # zhilian.data_loader 尚不存在或导入失败 → 标准库兜底
        return _load_csv_fallback(latest), latest


# ---------------------------------------------------------------------------
# 评分与落盘
# ---------------------------------------------------------------------------

def _score_all(jobs: list[dict], profile: dict) -> list[dict]:
    """对全部岗位做规则评分（quick 路径不调 LLM，requirements 用纯规则抽取）。"""
    scored: list[dict] = []
    for job in jobs:
        req = extract_requirements(job.get('detail_jd') or '', profile, run_dir=None)
        scored.append(score_job(job, profile, req))
    return scored


def _to_tier_dict(scored: list[dict], profile: dict, total: int) -> dict:
    """把评分列表按 tier 分组，产出 scored_jobs.json 结构（第 6 节）。"""
    buckets: dict[str, list[dict]] = {tier: [] for tier in TIERS}
    for job in scored:
        tier = classify(int(job.get('score') or 0), str(job.get('category') or 'need_optimization'))
        buckets[tier].append(job)
    for tier in TIERS:
        buckets[tier].sort(key=lambda j: int(j.get('score') or 0), reverse=True)
    buckets['meta'] = {
        'profile_name': str(profile.get('name') or ''),
        'total': total,
        'generated_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
    }
    return buckets


def _write_json(path: str, data) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')


def _read_json(path: str):
    return json.loads(Path(path).read_text(encoding='utf-8'))


# ---------------------------------------------------------------------------
# merge
# ---------------------------------------------------------------------------

def _strip_to_csv_fields(job: dict) -> dict:
    """只保留 CSV 字段子集（不含评分字段），并维持 CSV_FIELDS 的键顺序。"""
    return {field: job.get(field, '') if job.get(field) is not None else ''
            for field in CSV_FIELDS if field in job}


def do_merge(run_dir: str, force: bool = False) -> list[dict] | None:
    """合并 deep 结果与 quick 评分 → qualified_jobs.json。

    返回写入的岗位列表；因已存在被跳过时返回 None。
    """
    qpath = qualified_jobs_path(run_dir)
    if os.path.exists(qpath) and not force:
        print(f'[merge] {qpath} 已存在，跳过（用 --force 覆盖）')
        return None

    deep_results_file = os.path.join(intermediate_dir(run_dir), 'deep_results.json')
    if not os.path.exists(deep_results_file):
        print(f'[merge] 未找到 {deep_results_file}，请先跑 deep_analyze.py')
        return None

    deep = _read_json(deep_results_file)

    # 建立 job_id / link → 原始岗位字段 的索引（来自 scored_jobs.json）
    job_index: dict[str, dict] = {}
    scored_file = scored_jobs_path(run_dir)
    if os.path.exists(scored_file):
        scored = _read_json(scored_file)
        for tier in TIERS:
            for job in scored.get(tier, []) or []:
                for key in (str(job.get('job_id') or ''), _normalize_link(job.get('link'))):
                    if key:
                        job_index[key] = job

    # deep 结果可能是 {job_id: item} 或 [item,...]
    if isinstance(deep, dict):
        pairs = list(deep.items())
    else:
        pairs = [(str(item.get('job_id') or i), item) for i, item in enumerate(deep or [])]

    kept: list[tuple[float, dict]] = []
    analysis: dict[str, dict] = {}
    for jid, item in pairs:
        if not isinstance(item, dict):
            continue
        score = float(item.get('score') or 0)
        verdict = str(item.get('verdict') or '')
        # match_analysis.json 只需要 score/verdict/reasons/gaps 四项
        analysis[str(jid)] = {
            'score': int(score),
            'verdict': verdict or ('投' if score >= MERGE_SCORE_THRESHOLD else '不投'),
            'reasons': list(item.get('reasons') or []),
            'gaps': list(item.get('gaps') or []),
        }
        if verdict == '投' or score >= MERGE_SCORE_THRESHOLD:
            job = job_index.get(str(jid)) or job_index.get(_normalize_link(jid)) or item.get('job') or {}
            kept.append((score, job))

    # 顺序即下游序号：按 deep 分数从高到低
    kept.sort(key=lambda pair: pair[0], reverse=True)
    qualified = [_strip_to_csv_fields(job) for _, job in kept]

    _write_json(qpath, qualified)
    _write_json(match_analysis_path(run_dir), analysis)
    print(f'[merge] 写入 {len(qualified)} 个候选 → {qpath}')
    print(f'[merge] 写入 match_analysis（{len(analysis)} 条）→ {match_analysis_path(run_dir)}')
    return qualified


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------

def _ensure_dirs(run_dir: str) -> None:
    for name in ('state', 'intermediate', 'deliver'):
        (Path(run_dir) / name).mkdir(parents=True, exist_ok=True)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description='规则评分 / 深度预筛 / 合并投递候选池',
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument('--mode', choices=['quick', 'deep'], default='quick',
                        help='quick=全部规则评分；deep=评分后取 top-N 作为深度候选')
    parser.add_argument('--merge', action='store_true',
                        help='合并 deep_results + scored_jobs 写出 qualified_jobs.json')
    parser.add_argument('--force', action='store_true',
                        help='merge 时覆盖已存在的 qualified_jobs.json')
    parser.add_argument('--profile', required=True, help='profile.json 路径')
    parser.add_argument('--output-dir', required=True, help='运行目录（run_dir）')
    parser.add_argument('--top', type=int, default=30, help='deep 模式取前 N 个岗位（默认 30）')
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    run_dir = str(Path(args.output_dir).resolve())
    _ensure_dirs(run_dir)

    profile: dict = {}
    if os.path.exists(args.profile):
        profile = _read_json(args.profile)
    elif not args.merge:
        print(f'[matcher] 找不到 profile: {args.profile}')
        return 1

    # ---- 仅合并 ----
    if args.merge:
        qualified = do_merge(run_dir, force=args.force)
        scored_file = scored_jobs_path(run_dir)
        scored_view = _read_json(scored_file) if os.path.exists(scored_file) else (qualified or [])
        report = write_matching_report(run_dir, scored_view)
        print(f'[matcher] 报告 → {report}')
        return 0

    # ---- 读取岗位 ----
    jobs, csv_path = load_latest_jobs()
    if not jobs:
        print('[matcher] job_data/ 下没有可用的岗位 CSV，请先跑 crawl 阶段')
        return 1
    print(f'[matcher] 读取 {len(jobs)} 个岗位 ← {csv_path}')

    # ---- 评分 ----
    scored = _score_all(jobs, profile)
    tier_dict = _to_tier_dict(scored, profile, len(jobs))
    _write_json(scored_jobs_path(run_dir), tier_dict)
    counts = ', '.join(f'{tier}={len(tier_dict[tier])}' for tier in TIERS)
    print(f'[matcher] 评分完成：{counts} → {scored_jobs_path(run_dir)}')

    # ---- deep：取 top-N 候选 ----
    if args.mode == 'deep':
        ranked = sorted(scored, key=lambda j: int(j.get('score') or 0), reverse=True)
        top_jobs = [_fill_fields(j) for j in ranked[:max(0, args.top)]]
        cand_path = os.path.join(intermediate_dir(run_dir), 'deep_candidates.json')
        _write_json(cand_path, top_jobs)
        print(f'[matcher] 深度候选 {len(top_jobs)} 个 → {cand_path}')

    # ---- 报告 ----
    report = write_matching_report(run_dir, tier_dict)
    print(f'[matcher] 报告 → {report}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

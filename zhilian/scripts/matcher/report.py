"""生成匹配报告 ``deliver/matching_report.html``（自包含、无外链、中文）。

对外签名（任务 4）::

    write_matching_report(run_dir, scored) -> str   # 返回生成的 html 绝对路径

``scored`` 既可以是 ``scored_jobs.json`` 的 dict（含 tier1..tier4 四个键），
也可以是评分后的 ``list[dict]``——后者会按 ``classify`` 现算分档，方便临时调用。
"""
from __future__ import annotations

import html
from pathlib import Path
from typing import Any

from matcher.scoring import classify
from zhilian.parsers import safe_job_link

# tier → 展示标题/颜色/说明
_TIER_META = {
    'tier1': ('第一梯队 · 优先投递', '#0a7d32', '匹配度高，建议优先处理'),
    'tier2': ('第二梯队 · 可投递/需优化', '#1f6feb', '基本匹配，稍微优化后即可投递'),
    'tier3': ('第三梯队 · 勉强可投', '#b58105', '差距较大，作为备选'),
    'tier4': ('第四梯队 · 不可投递', '#a1261b', '命中硬门槛，不建议投递'),
}


def _deliver_dir(run_dir: str) -> Path:
    """优先用 paths.deliver_dir；导入失败时退回 run_dir/deliver。"""
    try:
        from paths import deliver_dir  # 延迟导入，避免离线单测强依赖
        return Path(deliver_dir(run_dir))
    except Exception:
        return Path(run_dir) / 'deliver'


def _group(scored: Any) -> dict[str, list[dict]]:
    """把 scored 归一为 {tier: [job,...]}。"""
    if isinstance(scored, dict) and any(k in scored for k in _TIER_META):
        return {tier: list(scored.get(tier) or []) for tier in _TIER_META}
    groups: dict[str, list[dict]] = {tier: [] for tier in _TIER_META}
    for job in (scored or []):
        if not isinstance(job, dict):
            continue
        tier = classify(int(job.get('score') or 0), str(job.get('category') or 'need_optimization'))
        groups[tier].append(job)
    return groups


def _esc(value: Any) -> str:
    return html.escape(str(value if value is not None else ''))


def _card(job: dict) -> str:
    score = int(job.get('score') or 0)
    title = _esc(job.get('title') or '（未命名岗位）')
    company = _esc(job.get('company') or '（未知公司）')
    city = _esc(job.get('city') or '')
    salary = _esc(job.get('salary') or '面议')
    category = _esc(job.get('category') or '')

    reasons = job.get('reasons') or []
    gaps = job.get('gaps') or []
    reason_html = ''.join(f'<li>{_esc(r)}</li>' for r in reasons) or '<li class="muted">（无）</li>'
    gap_html = ''.join(f'<li>{_esc(g)}</li>' for g in gaps) or '<li class="muted">（无）</li>'

    meta_bits = []
    if city:
        meta_bits.append(f'📍 {city}')
    meta_bits.append(f'💰 {salary}')
    if category:
        meta_bits.append(f'🏷️ {category}')
    link = safe_job_link(str(job.get('link') or ''))
    link_html = f'<a href="{_esc(link)}" target="_blank" rel="noopener">查看岗位</a>' if link else ''

    return f'''
    <div class="card">
      <div class="card-head">
        <div class="titles">
          <div class="title">{title}</div>
          <div class="company">{company}</div>
        </div>
        <div class="score"><span>{score}</span><small>分</small></div>
      </div>
      <div class="meta">{' · '.join(meta_bits)} {link_html}</div>
      <div class="cols">
        <div><h4>匹配理由</h4><ul>{reason_html}</ul></div>
        <div><h4>差距 / 缺口</h4><ul>{gap_html}</ul></div>
      </div>
    </div>'''


def write_matching_report(run_dir: str, scored: Any) -> str:
    """把评分结果写成自包含 HTML 报告，返回路径。"""
    groups = _group(scored)
    total = sum(len(v) for v in groups.values())

    sections = []
    for tier, (label, color, desc) in _TIER_META.items():
        jobs = groups.get(tier) or []
        if not jobs:
            continue
        cards = ''.join(_card(j) for j in jobs)
        sections.append(f'''
        <section class="tier">
          <h2 style="border-color:{color};color:{color}">{_esc(label)}
            <span class="count">{len(jobs)} 个</span>
            <span class="desc">{_esc(desc)}</span>
          </h2>
          {cards}
        </section>''')

    if not sections:
        sections.append('<p class="muted">没有可展示的岗位评分结果。</p>')

    doc = f'''<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>岗位匹配报告</title>
<style>
  :root {{ --bg:#f5f6f8; --card:#fff; --line:#e3e6ea; --text:#1f2328; --muted:#8a929c; }}
  * {{ box-sizing: border-box; }}
  body {{ margin:0; padding:24px; background:var(--bg); color:var(--text);
         font-family:-apple-system,"Segoe UI","Microsoft YaHei",sans-serif; line-height:1.55; }}
  h1 {{ font-size:22px; margin:0 0 4px; }}
  .summary {{ color:var(--muted); margin-bottom:20px; font-size:14px; }}
  .tier {{ margin-bottom:28px; }}
  .tier h2 {{ font-size:17px; border-left:5px solid; padding-left:10px; margin:0 0 12px; }}
  .count {{ font-size:13px; color:var(--muted); margin-left:8px; }}
  .desc {{ font-size:12px; color:var(--muted); margin-left:8px; font-weight:400; }}
  .card {{ background:var(--card); border:1px solid var(--line); border-radius:10px;
           padding:14px 16px; margin-bottom:12px; box-shadow:0 1px 2px rgba(0,0,0,.03); }}
  .card-head {{ display:flex; justify-content:space-between; align-items:flex-start; gap:12px; }}
  .title {{ font-size:16px; font-weight:600; }}
  .company {{ font-size:13px; color:var(--muted); margin-top:2px; }}
  .score {{ font-size:26px; font-weight:700; color:#0a7d32; white-space:nowrap; }}
  .score small {{ font-size:12px; color:var(--muted); margin-left:2px; font-weight:400; }}
  .meta {{ font-size:12.5px; color:#57606a; margin:8px 0 10px; }}
  .meta a {{ color:#1f6feb; text-decoration:none; margin-left:8px; }}
  .cols {{ display:grid; grid-template-columns:1fr 1fr; gap:16px; }}
  .cols h4 {{ margin:0 0 4px; font-size:13px; color:#57606a; }}
  .cols ul {{ margin:0; padding-left:18px; font-size:13px; }}
  .cols li {{ margin:2px 0; }}
  .muted {{ color:var(--muted); }}
  @media (max-width:640px) {{ .cols {{ grid-template-columns:1fr; }} }}
</style>
</head>
<body>
  <h1>岗位匹配报告</h1>
  <div class="summary">共 {total} 个岗位 · 按梯队分组 · 分数越高越值得优先投递</div>
  {''.join(sections)}
</body>
</html>'''

    out_dir = _deliver_dir(run_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / 'matching_report.html'
    out_path.write_text(doc, encoding='utf-8')
    return str(out_path)

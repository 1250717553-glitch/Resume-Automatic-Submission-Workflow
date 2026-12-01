"""深度匹配分析：逐岗位调 LLM 做语义匹配（stage="deep"）。

对外签名（任务 4）::

    deep_analyze_one(job, profile, *, run_dir=None) -> dict
        # {score, verdict, reasons, gaps, suggestions}
    deep_analyze_many(jobs, profile, *, workers=4, run_dir=None) -> dict[job_id, item]

约定：
- 提示词用 ``prompts/match_analysis.st``；模板里的 ``{{profile}}`` / ``{{job}}`` 用
  逐变量 ``str.replace`` 注入，**不要** ``str.format`` 整个 JSON（花括号会被当占位符）。
- 单岗解析失败 / LLM 报错一律回退到规则分数，并在结果里标记 ``"llm_error": true``，
  绝不向上抛异常——一个岗位的模型抖动不该让整批 deep 分析失败。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

try:  # 离线导入：未装 requests / 未配置时仍可 import 本模块
    from llm.client import chat_json, map_concurrent
except Exception:  # pragma: no cover - 仅离线兜底
    chat_json = None
    map_concurrent = None

from matcher.scoring import score_job

_TEMPLATE_PATH = Path(__file__).resolve().parents[1] / 'prompts' / 'match_analysis.st'
_TEMPLATE_CACHE: Optional[str] = None

# 只有这两个 verdict 是合法值；其余由 score 推导。
_VALID_VERDICTS = ('投', '不投')


def _load_template() -> str:
    global _TEMPLATE_CACHE
    if _TEMPLATE_CACHE is None:
        _TEMPLATE_CACHE = _TEMPLATE_PATH.read_text(encoding='utf-8')
    return _TEMPLATE_CACHE


def _render_prompt(job: dict, profile: dict) -> str:
    """逐变量 replace 注入，避免 str.format 撞上 JSON 的花括号。"""
    template = _load_template()
    profile_json = json.dumps(profile or {}, ensure_ascii=False, indent=2)
    job_json = json.dumps(job or {}, ensure_ascii=False, indent=2)
    return template.replace('{{profile}}', profile_json).replace('{{job}}', job_json)


def _job_id(job: dict) -> str:
    """岗位唯一键：优先 job_id，其次 link，最后退化为标题哈希。"""
    jid = str(job.get('job_id') or '').strip()
    if jid:
        return jid
    link = str(job.get('link') or '').strip()
    if link:
        return link
    return str(abs(hash(str(job.get('title', '')) + str(job.get('company', '')))))


def _normalize_item(data: Any) -> dict:
    """把 LLM 返回的原始 JSON 归一为 {score, verdict, reasons, gaps, suggestions}。"""
    data = data if isinstance(data, dict) else {}
    try:
        score = int(float(data.get('score') or 0))
    except (TypeError, ValueError):
        score = 0
    score = max(0, min(100, score))

    verdict = str(data.get('verdict') or '').strip()
    if verdict not in _VALID_VERDICTS:
        verdict = '投' if score >= 60 else '不投'

    def _as_list(key: str) -> list[str]:
        value = data.get(key)
        if isinstance(value, list):
            return [str(v).strip() for v in value if str(v).strip()]
        if isinstance(value, str) and value.strip():
            return [value.strip()]
        return []

    return {
        'score': score,
        'verdict': verdict,
        'reasons': _as_list('reasons'),
        'gaps': _as_list('gaps'),
        'suggestions': _as_list('suggestions'),
    }


def _rule_fallback(job: dict, profile: dict, *, error: str = '') -> dict:
    """规则分数兜底：用 score_job 的结果构造一个 match_analysis 项。"""
    try:
        scored = score_job(job, profile)
        score = int(scored.get('score') or 0)
        category = scored.get('category') or 'need_optimization'
        reasons = list(scored.get('reasons') or [])
        gaps = list(scored.get('gaps') or [])
    except Exception:  # 连规则都失败时的最后兜底
        score, category, reasons, gaps = 0, 'need_optimization', [], ['规则评分失败']
    verdict = '投' if category in ('qualified', 'need_optimization') else '不投'
    return {
        'score': score,
        'verdict': verdict,
        'reasons': reasons,
        'gaps': gaps,
        'suggestions': [],
        'llm_error': True,
        **({'llm_error_detail': error[:200]} if error else {}),
    }


def deep_analyze_one(job: dict, profile: dict, *, run_dir: Optional[str] = None) -> dict:
    """单岗位深度分析。解析失败回退规则分数并标 ``llm_error``，不抛异常。"""
    if chat_json is None:
        return _rule_fallback(job, profile, error='llm.client 不可用')
    try:
        prompt = _render_prompt(job, profile)
        data = chat_json(prompt, stage='deep', run_dir=run_dir)
        return _normalize_item(data)
    except Exception as exc:  # 网络/解析/配置任何问题都回退
        return _rule_fallback(job, profile, error=f'{type(exc).__name__}: {exc}')


def deep_analyze_many(jobs: list[dict], profile: dict, *, workers: int = 4,
                      run_dir: Optional[str] = None) -> dict[str, dict]:
    """批量深度分析，并发执行；返回 ``{job_id: item}``，单条失败不带崩整批。"""
    items = [dict(j) for j in (jobs or [])]
    if not items:
        return {}

    def _label(job: dict, index: int) -> str:
        return _job_id(job) or f'#{index + 1}'

    if map_concurrent is None:
        return {_job_id(j): deep_analyze_one(j, profile, run_dir=run_dir) for j in items}

    def _run(job: dict) -> dict:
        item = deep_analyze_one(job, profile, run_dir=run_dir)
        item['job_id'] = _job_id(job)
        return item

    outcomes = map_concurrent(items, _run, workers=workers, label=_label)
    result: dict[str, dict] = {}
    for outcome in outcomes:
        job = outcome.item
        jid = _job_id(job)
        if outcome.ok and isinstance(outcome.value, dict):
            result[jid] = outcome.value
        else:
            result[jid] = _rule_fallback(job, profile, error=outcome.error)
            result[jid]['job_id'] = jid
    return result

"""材料归属解析：按岗位身份（job_id → link → 标题+公司），不依赖脆弱的序号前缀。

序号只在「当前 qualified_jobs.json 的顺序」里有意义；筛选/重新合并后序号会变，
因此先由身份求回 canonical index，再用它拼材料文件名，并对带 meta 的材料做身份校验。
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import unicodedata

from paths import materials_dir, deliver_dir, qualified_jobs_path
from zhilian.parsers import normalize_link


class MaterialMismatch(ValueError):
    """材料 meta 与目标岗位身份不一致（序号漂移/错配），必须重新生成。"""


def _fold(value) -> str:
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(value or ''))).casefold()


def _link(value) -> str:
    return normalize_link(str(value or ''))


def _identity(job: dict) -> tuple[str, str, str, str]:
    return (
        str(job.get('job_id') or '').strip(),
        _link(job.get('link')),
        _fold(job.get('title')),
        _fold(job.get('company')),
    )


def _same(a: dict, b: dict) -> bool:
    a_id, a_link, a_title, a_company = _identity(a)
    b_id, b_link, b_title, b_company = _identity(b)
    if a_id and b_id:
        return a_id == b_id
    if a_link and b_link:
        return a_link == b_link
    return bool(a_title and a_company and (a_title, a_company) == (b_title, b_company))


def canonical_index(run_dir, job: dict) -> int | None:
    """在 qualified_jobs.json 中按身份找回 1-based 序号。"""
    path = Path(qualified_jobs_path(run_dir))
    if not path.is_file():
        return None
    try:
        jobs = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if not isinstance(jobs, list):
        return None
    for index, candidate in enumerate(jobs, 1):
        if isinstance(candidate, dict) and _same(job, candidate):
            return index
    return None


def _material_files(run_dir, kind: str, index: int):
    suffix = {'resume': '.json', 'greeting': '.txt'}[kind]
    folder = Path(materials_dir(run_dir))
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir()
                  if p.name.startswith(f'{kind}_{index}_') and p.suffix == suffix)


def resolve_material(run_dir, job: dict, kind: str, index: int | None = None) -> Path | None:
    """返回该岗位的 resume/greeting 材料；序号漂移或有歧义时明确报错。

    index 仅作为旧数据兜底：只有 qualified_jobs.json 不存在时才允许按调用方给的
    序号取材料；池子里查不到该岗位，视为真正的错配，必须重新生成。
    """
    if kind not in ('resume', 'greeting'):
        raise ValueError(f'未知材料类型：{kind}')
    canonical = canonical_index(run_dir, job)
    if canonical is None:
        if Path(qualified_jobs_path(run_dir)).is_file():
            raise MaterialMismatch(f'岗位不在当前 qualified_jobs.json 中：{job.get("title") or ""}')
        if index is None:
            raise MaterialMismatch('缺少 qualified_jobs.json，无法按身份定位材料；请先跑 matcher --merge')
        index = index
    else:
        index = canonical
    matches = _material_files(run_dir, kind, index)
    if len(matches) > 1:
        raise MaterialMismatch(f'#{index} 存在重复 {kind} 材料，请先清理：{matches}')
    path = matches[0] if matches else None
    if path is None or kind != 'resume':
        return path
    # resume 带 meta：身份不符说明材料是按旧序号生成的，宁可报错也不挂错简历。
    try:
        bundle = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return path
    meta = bundle.get('meta') if isinstance(bundle, dict) else None
    if isinstance(meta, dict) and str(meta.get('job_id') or '').strip():
        target = str(job.get('job_id') or '').strip()
        if target and str(meta['job_id']).strip() != target:
            raise MaterialMismatch(
                f'{path.name} 属于 job_id={meta["job_id"]}，与目标 {target} 不一致；请重新 gen_materials --force')
    return path


def material_digest(run_dir, job: dict, index: int | None = None) -> str:
    """本次将发送材料的内容摘要（招呼语 + 简历材料）；缺件也纳入摘要。"""
    parts = []
    for kind in ('greeting', 'resume'):
        path = resolve_material(run_dir, job, kind, index=index)
        if path is None or not Path(path).is_file():
            parts.append(f'{kind}:missing')
            continue
        parts.append(f'{kind}:{hashlib.sha256(Path(path).read_bytes()).hexdigest()}')
    return hashlib.sha256('|'.join(parts).encode('utf-8')).hexdigest()


def write_job_marker(run_dir, index: int, job: dict) -> Path:
    """在岗位投递目录写下身份标记与材料摘要，供投递端在动作前核对。"""
    from deliver.write_application_md import job_directory
    folder = Path(job_directory(run_dir, index, job))
    folder.mkdir(parents=True, exist_ok=True)
    marker = folder / 'job_id.txt'
    marker.write_text(str(job.get('job_id') or '') + '\n' + _link(job.get('link')) + '\n'
                      + str(job.get('title') or '') + '\n' + str(job.get('company') or '') + '\n'
                      + material_digest(run_dir, job, index=index) + '\n',
                      encoding='utf-8')
    return marker


def marker_digest(folder) -> str:
    marker = Path(folder) / 'job_id.txt'
    if not marker.is_file():
        return ''
    lines = marker.read_text(encoding='utf-8').splitlines()
    return lines[4].strip() if len(lines) >= 5 else ''


def marker_matches(folder: Path, job: dict) -> bool:
    """目录身份标记与目标岗位一致；无标记时返回 False（不猜测）。"""
    marker = Path(folder) / 'job_id.txt'
    if not marker.is_file():
        return False
    lines = marker.read_text(encoding='utf-8').splitlines()
    marker_job = {'job_id': lines[0] if lines else '', 'link': lines[1] if len(lines) > 1 else '',
                  'title': lines[2] if len(lines) > 2 else '', 'company': lines[3] if len(lines) > 3 else ''}
    return _same(job, marker_job)

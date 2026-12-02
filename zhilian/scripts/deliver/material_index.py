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

from paths import materials_dir, deliver_dir, profile_path, qualified_jobs_path, resume_text_path
from zhilian.parsers import JOB_FIELDS, normalize_link
from utils.log import write_json, write_text


class MaterialMismatch(ValueError):
    """材料 meta 与目标岗位身份不一致（序号漂移/错配），必须重新生成。"""


class StaleMaterial(MaterialMismatch):
    """同岗位的材料使用了不同版本的简历或岗位资料。"""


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


def job_metadata(job: dict) -> dict:
    return {key: str(job.get(key) or '') for key in ('job_id', 'link', 'title', 'company')}


def file_digest(path: Path) -> str:
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def resume_revision(run_dir) -> tuple[str | None, str | None]:
    profile, original = Path(profile_path(run_dir)), Path(resume_text_path(run_dir))
    return (file_digest(profile) if profile.is_file() else None,
            file_digest(original) if original.is_file() else None)


def material_revision(job: dict, resume: tuple) -> str:
    fields = {key: job.get(key) or '' for key in JOB_FIELDS if key not in ('crawled_at', 'source_keyword')}
    data = json.dumps([resume, fields], sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(data.encode('utf-8')).hexdigest()


def mark_generated_file(path: Path, job: dict, *, source_digest: str | None = None,
                        input_revision: str | None = None, mode: str | None = None) -> None:
    write_json(path.with_suffix(path.suffix + '.meta.json'), {
        'job': job_metadata(job), 'sha256': file_digest(path), 'source_digest': source_digest,
        'input_revision': input_revision, 'mode': mode,
    })


def _file_metadata(path: Path) -> dict | None:
    sidecar = path.with_suffix(path.suffix + '.meta.json')
    if not sidecar.is_file():
        return None
    value = json.loads(sidecar.read_text(encoding='utf-8'))
    if not isinstance(value, dict) or not isinstance(value.get('job'), dict):
        raise MaterialMismatch(f'{sidecar.name} 的材料标记无效')
    return value


def image_matches(path: Path, job: dict, source: Path | None) -> bool:
    meta = _file_metadata(path)
    return bool(meta and source is not None and _same(meta['job'], job)
                and meta.get('source_digest') == file_digest(source)
                and meta.get('sha256') == file_digest(path))


def _material_metadata(path: Path, kind: str) -> dict:
    if kind == 'greeting':
        return _file_metadata(path) or {}
    bundle = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(bundle, dict):
        raise MaterialMismatch(f'{path.name} 的简历结构无效')
    return {'job': bundle.get('meta'), 'input_revision': bundle.get('input_revision')}


def material_is_current(path: Path, kind: str, job: dict, revision: str, *, mode=None) -> bool:
    try:
        if not path.is_file() or not path.stat().st_size:
            return False
        meta = _material_metadata(path, kind)
    except (OSError, ValueError):
        return False
    identity = meta.get('job')
    return (isinstance(identity, dict) and _same(identity, job)
            and meta.get('input_revision') == revision and meta.get('mode') == mode)


def resolve_material(run_dir, job: dict, kind: str, index: int | None = None, *, require_identity=False) -> Path | None:
    """When several filenames share a display index, select by verified job identity."""
    if kind not in ('resume', 'greeting'):
        raise ValueError(f'未知材料类型：{kind}')
    canonical = canonical_index(run_dir, job)
    if canonical is None:
        if Path(qualified_jobs_path(run_dir)).is_file():
            raise MaterialMismatch(f'岗位不在当前 qualified_jobs.json 中：{job.get("title") or ""}')
        if index is None:
            raise MaterialMismatch('缺少 qualified_jobs.json，无法按身份定位材料；请先跑 matcher')
    else:
        index = canonical
    paths = _material_files(run_dir, kind, index)
    matched, legacy = [], []
    for path in paths:
        meta = _material_metadata(path, kind)
        identity = meta.get('job')
        if not isinstance(identity, dict) or not any(_identity(identity)):
            legacy.append(path)
        elif _same(identity, job):
            matched.append((path, meta.get('input_revision')))
    if any(revision is not None for _, revision in matched):
        current = material_revision(job, resume_revision(run_dir))
        fresh = [path for path, revision in matched if revision == current]
        if len(fresh) == 1:
            return fresh[0]
        if not fresh:
            raise StaleMaterial(f'#{index} 的 {kind} 对应的简历或岗位已变更，请重新生成材料')
    elif len(matched) == 1:
        if require_identity:
            raise StaleMaterial(f'#{index} 的 {kind} 旧材料缺少简历版本，请重新生成材料')
        return matched[0][0]
    elif not require_identity and len(paths) == 1 and legacy:
        return legacy[0]
    if paths:
        raise MaterialMismatch(f'#{index} 的 {kind} 材料缺少唯一岗位身份，请重新生成或明确指定已核对的材料')
    return None


def material_digest(run_dir, job: dict, index: int | None = None) -> str:
    """本次将发送材料的内容摘要（招呼语 + 简历材料）；缺件也纳入摘要。"""
    parts = []
    for kind in ('greeting', 'resume'):
        try:
            path = resolve_material(run_dir, job, kind, index=index)
        except StaleMaterial:
            # 仅用此摘要时，已失效的材料等同缺件；读取某种材料时仍须单独核验。
            path = None
        if path is None or not Path(path).is_file():
            parts.append(f'{kind}:missing')
            continue
        parts.append(f'{kind}:{file_digest(Path(path))}')
    return hashlib.sha256('|'.join(parts).encode('utf-8')).hexdigest()


def write_job_marker(run_dir, index: int, job: dict, *, digest=None) -> Path:
    """在岗位投递目录写下身份标记与材料摘要，供投递端在动作前核对。"""
    from deliver.write_application_md import job_directory
    folder = Path(job_directory(run_dir, index, job))
    folder.mkdir(parents=True, exist_ok=True)
    marker = folder / 'job_id.txt'
    write_text(marker, str(job.get('job_id') or '') + '\n' + _link(job.get('link')) + '\n'
                      + str(job.get('title') or '') + '\n' + str(job.get('company') or '') + '\n'
                      + (digest or material_digest(run_dir, job, index=index)) + '\n')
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

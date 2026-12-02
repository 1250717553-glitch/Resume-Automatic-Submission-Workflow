"""抽取简历文本并生成严格、无空值的结构化档案。"""
import argparse
from datetime import date
import json
import math
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from paths import (PROJECT_ROOT, create_run_dir, latest_pointer, profile_path,
                   profile_validation_path, resume_text_path)
from llm.client import chat_json
from utils.log import write_json, write_text

STRINGS = 'name gender phone email degree school major current_title expected_salary expected_city self_evaluation'.split()
NESTED = {
    'work_experience': 'company title start end description'.split(),
    'projects': 'name role description'.split(),
    'education': 'school major degree start end'.split(),
}


def normalize_profile(data):
    if not isinstance(data, dict):
        raise ValueError('profile 必须是 JSON 对象')
    out = {k: data[k] if isinstance(data.get(k), str) else '' for k in STRINGS}
    for key in ('age', 'graduation_year', 'experience_years'):
        try:
            number = float(data.get(key) or 0)
            number = number if math.isfinite(number) and number >= 0 else 0
        except (ValueError, TypeError):
            number = 0
        out[key] = float(number) if key == 'experience_years' else int(number)
    for key in ('skills', 'certificates'):
        out[key] = [x for x in data.get(key, []) if isinstance(x, str)] if isinstance(data.get(key), list) else []
    for key, fields in NESTED.items():
        out[key] = []
        for entry in data.get(key, []) if isinstance(data.get(key), list) else []:
            if not isinstance(entry, dict):
                continue
            item = {k: entry[k] if isinstance(entry.get(k), str) else '' for k in fields}
            if key == 'projects':
                item['highlights'] = [x for x in entry.get('highlights', []) if isinstance(x, str)] if isinstance(entry.get('highlights'), list) else []
            out[key].append(item)
    return out


def prompt_template(name, **values):
    text = (Path(PROJECT_ROOT) / 'scripts/prompts' / name).read_text(encoding='utf-8')
    encoded = {key: value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
               for key, value in values.items()}
    return re.sub(r'\{\{(\w+)\}\}', lambda match: encoded.get(match[1], match[0]), text)


def extract_text(path):
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == '.pdf':
        try:
            import fitz
            with fitz.open(path) as doc:
                text = '\n'.join(page.get_text() for page in doc)
            if text.strip():
                return text
        except Exception:
            pass
        try:
            from PyPDF2 import PdfReader
            return '\n'.join(page.extract_text() or '' for page in PdfReader(str(path)).pages)
        except ImportError as exc:
            raise ValueError('PDF 抽取失败，请安装 pymupdf 或 PyPDF2；扫描件需先 OCR') from exc
    if suffix == '.docx':
        from docx import Document
        doc = Document(path)
        return '\n'.join([p.text for p in doc.paragraphs] + [' '.join(c.text for c in row.cells) for t in doc.tables for row in t.rows])
    if suffix in ('.txt', '.md', '.markdown'):
        raw = path.read_bytes()
        try:
            return raw.decode('utf-8-sig')
        except UnicodeDecodeError:
            import chardet
            return raw.decode(chardet.detect(raw).get('encoding') or 'utf-8')
    raise ValueError('只支持 pdf/docx/md/txt 简历')


def read_resume_source(path):
    text = extract_text(path).replace('\r\n', '\n').replace('\r', '\n')
    if not text.strip():
        raise ValueError('简历文本为空，扫描件请先 OCR')
    return text


def check_resume_source(run_dir, text, *, allow_new=False):
    original = Path(resume_text_path(run_dir))
    if original.is_file():
        if original.read_text(encoding='utf-8') == text:
            return
        raise ValueError('简历与运行目录绑定的原文不一致，请为这份简历指定独立的 --run-dir')
    if not allow_new or Path(profile_path(run_dir)).exists():
        raise ValueError('运行目录缺少简历原文，无法确认这份简历，请指定新的 --run-dir')


def validate_profile(profile):
    issues = ['缺失必填项：' + k for k in ('name', 'phone', 'email', 'degree', 'skills') if not profile[k]]
    warnings = []
    year = profile['graduation_year']
    if year and not 1950 <= year <= date.today().year + 8:
        warnings.append('毕业年份可疑')
    if profile['experience_years'] > 0 and not profile['work_experience']:
        warnings.append('experience_years 非零但无工作经历')
    intervals = []
    for item in profile['work_experience']:
        dates = []
        for field in ('start', 'end'):
            match = re.search(r'(\d{4})[-./年](\d{1,2})', item[field])
            if match and 1 <= int(match[2]) <= 12:
                dates.append(int(match[1]) * 12 + int(match[2]))
            elif field == 'end' and item[field] in ('至今', '现在', 'present'):
                dates.append(date.today().year * 12 + date.today().month)
        if len(dates) == 2:
            if dates[1] < dates[0]:
                warnings.append('工作经历日期倒置：' + item['company'])
            else:
                intervals.append(dates)
    months = set()
    for start, end in intervals:
        months.update(range(start, end))
    if intervals and abs(len(months) / 12 - profile['experience_years']) > 1:
        warnings.append('experience_years 与工作经历日期矛盾')
    return {'ok': not issues and not warnings, 'issues': issues, 'warnings': warnings}


def main(argv=None):
    parser = argparse.ArgumentParser(description='解析简历为 profile.json（禁止编造）')
    parser.add_argument('resume_file')
    parser.add_argument('--output-dir', '--run-dir', dest='output_dir',
                        help='运行目录；省略时自动新建 runs/<ts> 并写 LATEST')
    parser.add_argument('--force', action='store_true')
    args = parser.parse_args(argv)
    try:
        text = read_resume_source(args.resume_file)
        new_run = not args.output_dir
        if new_run:
            args.output_dir = create_run_dir(publish=False)
            print(f'运行目录: {args.output_dir}')
        path = Path(resume_text_path(args.output_dir))
        path.parent.mkdir(parents=True, exist_ok=True)
        lock = path.parent / '.parse.lock'
        try:
            lock.touch(exist_ok=False)
        except FileExistsError as exc:
            raise ValueError('此运行目录正在解析简历（若上次异常退出，确认进程结束后可移除 state/.parse.lock）') from exc
        try:
            check_resume_source(args.output_dir, text, allow_new=True)
            if Path(profile_path(args.output_dir)).exists() and not args.force:
                print('profile.json 已存在；使用 --force 才覆盖')
                return 0
            parsed = chat_json(prompt_template('resume_parse.st', resume_text=text),
                               stage='parse', run_dir=args.output_dir, max_retries=1)
            profile = normalize_profile(parsed)
            profile['experience_years_known'] = profile['experience_years'] > 0 or (
                parsed.get('experience_years_known') is True and parsed.get('experience_years') == 0
            )
            report = validate_profile(profile)
            if not path.exists():
                write_text(path, text)
            write_json(profile_validation_path(args.output_dir), report)
            write_json(profile_path(args.output_dir), profile)
        finally:
            lock.unlink()
        if new_run:
            write_text(latest_pointer(), args.output_dir)
        print('已写 profile.json / profile_validation.json')
        return 0
    except Exception as exc:
        print(f'解析失败：{exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())

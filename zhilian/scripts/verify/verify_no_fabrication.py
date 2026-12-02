"""离线词项溯源：只读落盘文件（材料 / 交付格子），不读 message / 对话状态。

核查对象是“实际会发送的文件”，而不是生成过程或模型输出：
- 默认：materials/ 下该岗位的 greeting/resume，且交付目录存在时要求 md/png 落盘；`--pre-render` 只核查文本材料；
- `--material PATH`：只核查显式文件（.md/.txt/.json），文件缺失直接失败；
- `--deliver-cell N`：只核查该岗位交付目录里的 `岗位信息+招呼语.md` 与 `*.png`；
- `--no-text`：跳过文本词项扫描，只核对文件存在与图片可读；
- `--json`：stdout 输出单行 JSON，便于 CI 断言。
"""
import argparse
import json
from pathlib import Path
import re
import sys
import unicodedata

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from paths import resume_text_path, intermediate_dir, deliver_dir
from stages.gen_materials import load_jobs, parse_only, spaced
from stages.parse_resume import write_json
from deliver.material_index import MaterialMismatch, resolve_material
from deliver.write_application_md import job_directory

CHINESE_TECH = ('机器学习', '深度学习', '大模型', '人工智能', '计算机视觉', '自然语言处理', '数据分析', '数据仓库', '微服务', '分布式', '容器化', '云原生', '自动化测试', '持续集成', '负载均衡', '消息队列', '向量数据库', '爬虫', '多线程', '多进程', '高并发', '高可用', '推荐系统', '强化学习', '神经网络', '量化交易', '知识图谱')


def normalize(text):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(text))).casefold()


def terms(text):
    found = re.findall(r'(?<![A-Za-z])[A-Za-z][A-Za-z0-9+#]*(?:[./-][A-Za-z][A-Za-z0-9+#]*)*', text)
    found += re.findall(r'(?<![A-Za-z0-9])\d+(?:\.\d+)?\s*(?:%|％|倍|万|亿|年|个月|人|个|次|ms|秒|分钟|小时|K|k)?', text)
    found += [word for word in CHINESE_TECH if word in text]
    return sorted(set(x.strip() for x in found if x.strip()))


DERIVED_KEYS = {'experience_years', 'age', 'graduation_year'}


def walk_values(value, key=None):
    if isinstance(value, dict):
        for child_key, child in value.items():
            if child_key in DERIVED_KEYS:
                continue
            yield from walk_values(child, child_key)
    elif isinstance(value, list):
        for child in value:
            yield from walk_values(child, key)
    elif value is not None and value != '' and not (isinstance(value, (int, float)) and value == 0):
        yield str(value)


def _text_of(path: Path) -> str:
    text = path.read_text(encoding='utf-8')
    if path.suffix != '.json':
        return text
    bundle = json.loads(text)
    if not isinstance(bundle, dict) or not isinstance(bundle.get('optimized_resume'), dict):
        raise ValueError(f'{path.name} 缺少 optimized_resume')
    return '\n'.join(walk_values(bundle['optimized_resume']))


def main(argv=None):
    parser = argparse.ArgumentParser(description='离线核查将发送文件的技术词/数字来源')
    parser.add_argument('run_dir')
    parser.add_argument('--only')
    parser.add_argument('--allow', action='append', default=[])
    parser.add_argument('--material', action='append', default=[],
                        help='显式核查文件（可多次）；相对路径按 run_dir 解析')
    parser.add_argument('--deliver-cell', type=int, help='只核查该序号岗位交付目录里的 md 与 png')
    parser.add_argument('--pre-render', action='store_true', help='渲染前只核查文本材料')
    parser.add_argument('--skip-greeting', action='store_true', help='本轮不要求招呼语材料')
    parser.add_argument('--skip-resume', action='store_true', help='本轮不要求定制简历与图片')
    parser.add_argument('--no-text', action='store_true', help='跳过文本词项扫描，只核对文件')
    parser.add_argument('--json', action='store_true', help='单行 JSON 输出')
    args = parser.parse_args(argv)
    report = {'ok': False, 'suspects': [], 'missing_materials': [], 'missing_deliverables': [],
              'checked': 0, 'deliverable_checked': False, 'mode': 'materials'}
    try:
        evidence = set()
        if not args.no_text:
            original = Path(resume_text_path(args.run_dir)).read_text(encoding='utf-8')
            if not original.strip():
                raise ValueError('原简历文本为空，无法核查')
            evidence = {normalize(term) for term in terms(original)}
        allowed = {normalize(x) for group in args.allow for x in re.split('[,，]', group) if x.strip()}
        # 显式文件模式只核文件，不要求候选池/岗位目录存在。
        jobs = [] if args.material else load_jobs(args.run_dir)
        deliverable_checked = not args.pre_render and Path(deliver_dir(args.run_dir)).is_dir()
        targets = []  # [(index, label, Path)]
        if args.material:
            report['mode'] = 'material'
            for raw in args.material:
                path = Path(raw)
                if not path.is_absolute():
                    path = Path(args.run_dir) / path
                label = 'greeting' if path.suffix == '.txt' else 'resume' if path.suffix == '.json' else 'application'
                targets.append((0, label, path))
            deliverable_checked = False
        elif args.deliver_cell is not None:
            report['mode'] = 'deliver-cell'
            index = args.deliver_cell
            if not 1 <= index <= len(jobs):
                raise ValueError(f'--deliver-cell 序号超出范围：{index}')
            folder = Path(job_directory(args.run_dir, index, jobs[index - 1]))
            targets.append((index, 'application', folder / '岗位信息+招呼语.md'))
            pngs = sorted(folder.glob('*.png')) if folder.is_dir() else []
            if not pngs:
                report['missing_deliverables'].append({'index': index, 'missing': 'image'})
            targets.extend((index, 'image', png) for png in pngs)
        else:
            for index in parse_only(args.only, len(jobs)):
                job = jobs[index - 1]
                for label, skip in (('greeting', args.skip_greeting), ('resume', args.skip_resume)):
                    if skip:
                        continue
                    path = resolve_material(args.run_dir, job, label, index=index)
                    if path is None or not Path(path).is_file() or Path(path).stat().st_size == 0:
                        report['missing_materials'].append({'index': index, 'company': job.get('company', ''), 'missing': label})
                    else:
                        targets.append((index, label, Path(path)))
                if deliverable_checked:
                    folder = Path(job_directory(args.run_dir, index, job))
                    md = folder / '岗位信息+招呼语.md'
                    if not md.is_file() or md.stat().st_size == 0:
                        report['missing_deliverables'].append({'index': index, 'company': job.get('company', ''), 'missing': 'application'})
                    elif not args.skip_greeting:
                        targets.append((index, 'application', md))
                    if not args.skip_resume:
                        pngs = sorted(folder.glob('*.png')) if folder.is_dir() else []
                        if not pngs:
                            report['missing_deliverables'].append({'index': index, 'company': job.get('company', ''), 'missing': 'image'})
                        targets.extend((index, 'image', png) for png in pngs)
        report['deliverable_checked'] = deliverable_checked
        for index, label, path in targets:
            path = Path(path)
            if label == 'image':
                try:
                    from PIL import Image
                    with Image.open(path, formats=['PNG']) as image:
                        image.verify()
                except (OSError, SyntaxError, ValueError):
                    report['missing_deliverables'].append({'index': index, 'missing': 'readable image', 'file': path.name})
                else:
                    report['checked'] += 1
                continue
            if not path.is_file() or path.stat().st_size == 0:
                bucket = 'missing_materials' if label in ('greeting', 'resume') else 'missing_deliverables'
                report[bucket].append({'index': index, 'missing': label, 'file': path.name})
                continue
            if args.no_text:
                report['checked'] += 1
                continue
            text = _text_of(path)
            if label == 'application' and index:
                greeting = re.search(r'^##\s*招呼语[^\n]*\n(.*?)(?=^##\s|\Z)', text, flags=re.M | re.S)
                if not greeting or not greeting[1].strip() or greeting[1].strip() == '（未生成）':
                    report['missing_deliverables'].append({'index': index, 'missing': 'greeting', 'file': path.name})
                    continue
                text = greeting[1]
            if index and label in ('greeting', 'application'):
                job = jobs[index - 1]
                company, title = spaced(job.get('company')), spaced(job.get('title'))
                target = f'{company} 的 {title}' if company and title else company or title
                # 开头明确引用已知公司与岗位时，名称里的词不属于求职者的个人经历。
                if target:
                    opening = r'\s*'.join(re.escape(part) for part in f'关注到 {target} 岗位'.split())
                    text = re.sub(r'^\s*' + opening + r'\s*[,，]', '', text, count=1, flags=re.I)
            report['checked'] += 1
            for term in terms(text):
                word = normalize(term)
                if word not in evidence and word not in allowed:
                    report['suspects'].append({'index': index, 'term': term, 'where': path.name})
        # 交付格子模式：png 已单独核对；文本疑点/缺件共同决定 ok。
        report['ok'] = (not report['suspects'] and not report['missing_materials']
                        and not report['missing_deliverables']
                        and (report['checked'] > 0 or (args.pre_render and args.skip_greeting and args.skip_resume)))
        write_json(Path(intermediate_dir(args.run_dir)) / 'verify_report.json', report)
        print(json.dumps(report, ensure_ascii=False, indent=None if args.json else 2))
        return 0 if report['ok'] else 1
    except Exception as exc:
        report['error'] = str(exc)
        if args.json:
            print(json.dumps(report, ensure_ascii=False))
        else:
            print(f'反造假核查失败：{exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())

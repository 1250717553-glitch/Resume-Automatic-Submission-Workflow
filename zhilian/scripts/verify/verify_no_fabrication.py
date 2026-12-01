"""离线词项溯源：技术名词、工具和数字仅标记嫌疑，供人工复核。"""
import argparse
import json
from pathlib import Path
import re
import sys
import unicodedata

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from paths import resume_text_path, intermediate_dir, deliver_dir
from stages.gen_materials import load_jobs, parse_only
from stages.parse_resume import write_json
from deliver.material_index import MaterialMismatch, resolve_material
from deliver.write_application_md import job_directory

CHINESE_TECH = ('机器学习', '深度学习', '大模型', '人工智能', '计算机视觉', '自然语言处理', '数据分析', '数据仓库', '微服务', '分布式', '容器化', '云原生', '自动化测试', '持续集成', '负载均衡', '消息队列', '向量数据库', '爬虫', '多线程', '多进程', '高并发', '高可用', '推荐系统', '强化学习', '神经网络', '量化交易', '知识图谱')


def normalize(text):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(text))).casefold()


def terms(text):
    found = re.findall(r'(?<![A-Za-z])[A-Za-z][A-Za-z0-9+#]*(?:[./-][A-Za-z][A-Za-z0-9+#]*)*', text)
    # 保留单位，避免把 30% 与原文 30 个项目当作相同指标。
    found += re.findall(r'(?<![A-Za-z0-9])\d+(?:\.\d+)?\s*(?:%|％|倍|万|亿|年|个月|人|个|次|ms|秒|分钟|小时|K|k)?', text)
    found += [word for word in CHINESE_TECH if word in text]
    return sorted(set(x.strip() for x in found if x.strip()))


# 由简历日期/生日推导出来的结构字段，不是"写进简历的事实句"：
# - experience_years 是从工作起止日期算出来的（原文只有 "2021-07 ~ 2024-06"，
#   不可能出现字面 "3.0"），拿它逐字比对必然误报；
# - age / graduation_year 同理，来自生日与学制。
# 因此只跳过这几个键，其它数字（如 "QPS 3200"）仍然逐字核查。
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
        # 契约中的缺失数字用 0，占位值不属于履历指标。
        yield str(value)


def main(argv=None):
    parser = argparse.ArgumentParser(description='离线核查生成材料的技术词和数字来源')
    parser.add_argument('run_dir')
    parser.add_argument('--only')
    parser.add_argument('--allow', action='append', default=[])
    args = parser.parse_args(argv)
    try:
        original = normalize(Path(resume_text_path(args.run_dir)).read_text(encoding='utf-8'))
        if not original:
            raise ValueError('原简历文本为空，无法核查')
        allowed = {normalize(x) for group in args.allow for x in re.split('[,，]', group) if x.strip()}
        jobs = load_jobs(args.run_dir)
        suspects, checked, missing_materials, missing_deliverables = [], 0, [], []
        # 交付目录存在时，才要求 application.md/PNG 真实落盘（materials 阶段之后即应生成）；
        # 只有材料的中间态不把"还没渲染"当作造假/失败。
        deliverable_checked = Path(deliver_dir(args.run_dir)).is_dir()
        for index in parse_only(args.only, len(jobs)):
            job = jobs[index - 1]
            for label, path in (('greeting', resolve_material(args.run_dir, job, 'greeting', index=index)),
                                ('resume', resolve_material(args.run_dir, job, 'resume', index=index))):
                if path is None or not Path(path).is_file() or Path(path).stat().st_size == 0:
                    missing_materials.append({'index': index, 'company': job.get('company', ''), 'missing': label})
            if deliverable_checked:
                folder = Path(job_directory(args.run_dir, index, job))
                md = folder / '岗位信息+招呼语.md'
                if not md.is_file() or md.stat().st_size == 0:
                    missing_deliverables.append({'index': index, 'company': job.get('company', ''), 'missing': 'application'})
                if not folder.is_dir() or not sorted(folder.glob('*.png')):
                    missing_deliverables.append({'index': index, 'company': job.get('company', ''), 'missing': 'image'})
            for kind, suffix in (('greeting', '.txt'), ('resume', '.json')):
                try:
                    source = resolve_material(args.run_dir, job, kind, index=index)
                except MaterialMismatch:
                    raise
                if source is None:
                    continue
                text = source.read_text(encoding='utf-8')
                if kind == 'resume':
                    bundle = json.loads(text)
                    if not isinstance(bundle.get('optimized_resume'), dict):
                        raise ValueError(f'{source.name} 缺少 optimized_resume')
                    # 建议不是已具备的事实，不能混入待投递简历文本。
                    text = '\n'.join(walk_values(bundle['optimized_resume']))
                checked += 1
                for term in terms(text):
                    word = normalize(term)
                    if word not in original and word not in allowed:
                        suspects.append({'index': index, 'company': jobs[index - 1].get('company', ''), 'term': term, 'where': source.name})
        report = {'ok': not suspects and not missing_deliverables and checked > 0, 'suspects': suspects,
                  'missing_materials': missing_materials, 'missing_deliverables': missing_deliverables,
                  'checked': checked, 'deliverable_checked': deliverable_checked}
        write_json(Path(intermediate_dir(args.run_dir)) / 'verify_report.json', report)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report['ok'] else 1
    except Exception as exc:
        print(f'反造假核查失败：{exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())

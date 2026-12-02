"""将岗位和生成材料整理为可读 Markdown。"""
import argparse
from datetime import datetime
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from paths import materials_dir, deliver_dir
from stages.gen_materials import load_jobs, parse_only, safe_name
from deliver.material_index import material_digest, resolve_material, write_job_marker
from utils.log import write_text


def job_directory(run_dir, index, job):
    return Path(deliver_dir(run_dir)) / f'#{index}-{safe_name(job.get("company"))}-{safe_name(job.get("title"))}'


def find_material(run_dir, kind, index, suffix):
    # 不把公司名插入 glob，避免方括号等合法字符被当成模式。
    folder = Path(materials_dir(run_dir))
    paths = sorted(p for p in folder.iterdir() if p.name.startswith(f'{kind}_{index}_') and p.suffix == suffix) if folder.exists() else []
    if len(paths) > 1:
        raise ValueError(f'#{index} 存在重复 {kind} 材料，请先清理')
    return paths[0] if paths else None


def resume_markdown(profile):
    lines = ['# ' + (profile.get('name') or '简历'), '', '## 联系方式',
             ' | '.join(str(profile.get(k) or '') for k in ('phone', 'email', 'expected_city')), '',
             '## 个人概况', ' | '.join(str(profile.get(k) or '') for k in ('current_title', 'degree', 'school', 'major')),
             '', '## 技能', '、'.join(profile.get('skills') or []), '', '## 工作经历']
    for item in profile.get('work_experience') or []:
        lines.extend(['### ' + ' · '.join(item.get(k, '') for k in ('company', 'title')), item.get('start', '') + ' — ' + item.get('end', ''), item.get('description', ''), ''])
    lines.append('## 项目经历')
    for item in profile.get('projects') or []:
        lines.extend(['### ' + item.get('name', ''), item.get('role', ''), item.get('description', '')])
        lines.extend('- ' + str(x) for x in item.get('highlights') or [])
    lines.extend(['', '## 教育经历'])
    for item in profile.get('education') or []:
        lines.append(' | '.join(item.get(k, '') for k in ('school', 'major', 'degree', 'start', 'end')))
    lines.extend(['', '## 证书', '、'.join(profile.get('certificates') or []), '', '## 自我评价', profile.get('self_evaluation', '')])
    return '\n'.join(lines) + '\n'


def main(argv=None):
    parser = argparse.ArgumentParser(description='为候选岗位输出三份 Markdown 材料')
    parser.add_argument('run_dir')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--all', action='store_true')
    group.add_argument('--only')
    parser.add_argument('--skip-greeting', action='store_true')
    parser.add_argument('--skip-resume', action='store_true')
    args = parser.parse_args(argv)
    try:
        jobs = load_jobs(args.run_dir)
        for index in parse_only(args.only, len(jobs)):
            job = jobs[index - 1]
            folder = job_directory(args.run_dir, index, job)
            folder.mkdir(parents=True, exist_ok=True)
            # 材料按岗位身份解析；序号只作为当前候选池里的展示顺序。
            digest = material_digest(args.run_dir, job, index=index)
            greeting = None if args.skip_greeting else resolve_material(args.run_dir, job, 'greeting', index=index)
            resume = None if args.skip_resume else resolve_material(args.run_dir, job, 'resume', index=index)
            bundle = json.loads(resume.read_text(encoding='utf-8')) if resume else {}
            details = ['# 岗位信息', ''] + [f'- {label}：{job.get(key) or ""}' for label, key in [('公司', 'company'), ('岗位', 'title'), ('薪资', 'salary'), ('地点', 'city'), ('链接', 'link')]]
            status = ' | '.join([f'招呼语{"已生成" if greeting else "缺失"}', f'简历{"已生成" if resume else "缺失"}',
                                 f'job_id={job.get("job_id") or "未知"}', f'材料摘要={digest[:12]}'])
            details += ['', '材料状态：' + status, '生成时间：' + datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                        '', '## JD 摘要', str(job.get('detail_jd') or '')[:2000], '', '## 招呼语', greeting.read_text(encoding='utf-8') if greeting else '（未生成）']
            write_text(folder / '岗位信息+招呼语.md', '\n'.join(details) + '\n')
            write_text(folder / '优化建议.md', '# 优化建议\n\n' + '\n'.join('- ' + str(x) for x in bundle.get('suggestions', [])) + '\n')
            write_text(folder / '优化简历.md', resume_markdown(bundle['optimized_resume']) if bundle.get('optimized_resume') else '# 优化简历\n\n（未生成）\n')
            if digest != material_digest(args.run_dir, job, index=index):
                raise ValueError(f'#{index} 材料在整理期间发生变化，请重新生成交付文件')
            write_job_marker(args.run_dir, index, job, digest=digest)
            print(folder)
        return 0
    except Exception as exc:
        print(f'Markdown 输出失败：{exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())

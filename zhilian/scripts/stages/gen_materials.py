"""按候选池固定序号并发生成投递材料。"""
import argparse
import json
import logging
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from paths import profile_path, qualified_jobs_path, resume_text_path, materials_dir
from llm.client import chat_json, map_concurrent
from stages.parse_resume import normalize_profile, prompt_template, write_json

RULE = '只能重排/精简/关键词对齐，不得新增原文没有的经历、技能、数字。'


def safe_name(text, limit=20):
    value = re.sub(r'[\\/:*?"<>|\x00-\x1f]', '', str(text or '')).strip().rstrip('.')[:limit].rstrip(' .')
    if value.upper().split('.')[0] in {'CON', 'PRN', 'AUX', 'NUL', *[f'COM{i}' for i in range(1, 10)], *[f'LPT{i}' for i in range(1, 10)]}:
        value = '_' + value
    return value or 'unknown'


def parse_only(spec, total):
    if not spec:
        return list(range(1, total + 1))
    result = set()
    for chunk in spec.split(','):
        if not re.fullmatch(r'\s*\d+(?:-\d+)?\s*', chunk):
            raise ValueError('--only 只接受 1,3-5 格式')
        ends = [int(x) for x in chunk.strip().split('-')]
        start, end = ends[0], ends[-1]
        if start < 1 or end < start or end > total:
            raise ValueError('--only 序号越界或范围倒置')
        result.update(range(start, end + 1))
    return sorted(result)


def load_jobs(run_dir):
    jobs = json.loads(Path(qualified_jobs_path(run_dir)).read_text(encoding='utf-8'))
    if not isinstance(jobs, list) or any(not isinstance(x, dict) for x in jobs):
        raise ValueError('qualified_jobs.json 必须为岗位对象数组')
    return jobs


def clip_skills(optimized, profile):
    allowed = set(profile.get('skills') or [])
    removed = [x for x in optimized['skills'] if x not in allowed]
    optimized['skills'] = [x for x in optimized['skills'] if x in allowed]
    return removed


def main(argv=None):
    parser = argparse.ArgumentParser(description='按岗位生成招呼语和定制简历')
    parser.add_argument('run_dir')
    parser.add_argument('--only')
    parser.add_argument('--greeting-mode', choices=('ai', 'default', 'skip'), default='ai')
    parser.add_argument('--resume-mode', choices=('ai', 'skip'), default='ai')
    parser.add_argument('--force', action='store_true')
    parser.add_argument('--workers', type=int, default=4)
    args = parser.parse_args(argv)
    try:
        jobs = load_jobs(args.run_dir)
        indexes = parse_only(args.only, len(jobs))
        profile = normalize_profile(json.loads(Path(profile_path(args.run_dir)).read_text(encoding='utf-8')))
        raw_path = Path(resume_text_path(args.run_dir))
        raw = raw_path.read_text(encoding='utf-8') if raw_path.exists() else json.dumps(profile, ensure_ascii=False)
        folder = Path(materials_dir(args.run_dir))
        folder.mkdir(parents=True, exist_ok=True)

        def generate(index):
            job = jobs[index - 1]
            company = safe_name(job.get('company'))
            failures = []
            greeting = folder / f'greeting_{index}_{company}.txt'
            resume = folder / f'resume_{index}_{company}.json'
            # 两种材料各自尝试，单种失败不丢掉另一种成果。
            fact_sentences = [item.get('description', '') for item in profile['work_experience']]
            for item in profile['projects']:
                fact_sentences.extend([item.get('description', ''), *item.get('highlights', [])])
            fact_sentences = [part.strip() for fact in fact_sentences for part in re.split(r'[。；;\n]', fact) if part.strip()]
            if args.greeting_mode != 'skip' and (args.force or not greeting.exists()):
                try:
                    if args.greeting_mode == 'default':
                        def spaced(value):
                            value = re.sub(r'([\u4e00-\u9fff])([A-Za-z0-9])', r'\1 \2', str(value or ''))
                            return re.sub(r'([A-Za-z0-9])([\u4e00-\u9fff])', r'\1 \2', value).strip()

                        facts = [item.get('description', '') for item in profile['work_experience']]
                        for item in profile['projects']:
                            facts.extend([item.get('description', ''), *item.get('highlights', [])])
                        candidates = [spaced(sentence) for fact in facts for sentence in re.split(r'[。；;\n]', fact) if re.search(r'\d', sentence)]
                        # 优先完整保留一条数字事实，不能为了凑字数新增指标。
                        fact = next((value for value in candidates if len(value) <= 55), '')
                        if not fact:
                            fact = next((spaced(value) for value in facts if value and len(spaced(value)) <= 55), '')
                        title = spaced(job.get('title', ''))
                        opening = f'关注到 {title} 岗位，'
                        evidence = f'简历中的相关经历：{fact}。' if fact else '相关经历已整理在简历中。'
                        skills = [spaced(value) for value in profile['skills'][:3]]
                        ending = '可以进一步沟通岗位需求。'
                        while True:
                            skill_text = '相关技能包括 ' + '、'.join(skills) + '。' if skills else ''
                            text = opening + evidence + skill_text + ending
                            if len(text) <= 110 or not skills:
                                break
                            skills.pop()
                        if len(text) < 60:
                            text += '也可以结合简历中的具体工作和项目经历展开交流。'
                    else:
                        prompt = prompt_template('greeting.st', profile=profile, job=job, resume_text=raw, facts=fact_sentences)
                        value = chat_json(prompt + '\n' + RULE + '\n请使用 JSON 对象 {"greeting":"招呼语全文"} 返回。', stage='greeting', run_dir=args.run_dir)
                        text = value.get('greeting') if isinstance(value, dict) else value
                        if not isinstance(text, str) or not text.strip():
                            raise ValueError('招呼语为空或结构无效')
                    greeting.write_text(text.strip(), encoding='utf-8')
                except Exception as exc:
                    failures.append('greeting: ' + str(exc))
            if args.resume_mode == 'ai' and (args.force or not resume.exists()):
                try:
                    value = chat_json(prompt_template('resume_optimize.st', profile=profile, job=job, resume_text=raw) + '\n' + RULE, stage='resume', run_dir=args.run_dir)
                    if not isinstance(value, dict) or not isinstance(value.get('optimized_resume'), dict) or not isinstance(value.get('suggestions'), list):
                        raise ValueError('定制简历结构无效')
                    optimized = normalize_profile(value['optimized_resume'])
                    removed = clip_skills(optimized, profile)
                    suggestions = [x for x in value['suggestions'] if isinstance(x, str)]
                    if removed:
                        warning = 'warning：已裁掉原档案没有的技能：' + '、'.join(removed)
                        logging.warning('#%s %s', index, warning)
                        suggestions.append(warning)
                    write_json(resume, {
                        'meta': {'job_id': str(job.get('job_id') or ''), 'title': str(job.get('title') or ''),
                                 'company': str(job.get('company') or ''), 'link': str(job.get('link') or '')},
                        'optimized_resume': optimized, 'suggestions': suggestions,
                    })
                except Exception as exc:
                    failures.append('resume: ' + str(exc))
            if failures:
                raise ValueError('; '.join(failures))
            return index

        outcomes = map_concurrent(indexes, generate, workers=args.workers)
        failed = [o.item for o in outcomes if not o.ok]
        print(f'材料完成 {len(indexes) - len(failed)}/{len(indexes)}；失败序号：{failed}')
        return 1 if failed else 0
    except Exception as exc:
        print(f'材料生成失败：{exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())

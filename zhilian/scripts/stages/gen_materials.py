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
from deliver.material_index import (job_metadata, mark_generated_file, material_is_current,
                                    material_revision, resume_revision)
from matcher.requirements import _skill_in_text
from utils.log import write_text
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


def greeting_context(job):
    return {key: job[key] for key in ('title', 'company', 'detail_jd', 'skills', 'industry', 'company_info', 'scale')
            if job.get(key)}


def experience_facts(profile):
    facts = [item['description'] for item in profile['work_experience']]
    for item in profile['projects']:
        facts.extend([item['description'], *item['highlights']])
    return [part.strip() for fact in facts for part in re.split(r'[。；;\n]', fact) if part.strip()]


def spaced(value):
    value = re.sub(r'([\u4e00-\u9fff])([A-Za-z0-9])', r'\1 \2', str(value or ''))
    return re.sub(r'([A-Za-z0-9])([\u4e00-\u9fff])', r'\1 \2', value).strip()


def default_greeting(job, skills, facts):
    skills = list(dict.fromkeys(skill.strip() for skill in skills if skill.strip()))
    job_text = ' '.join(str(value) for value in job.values()).casefold()
    relevant = [skill for skill in skills if _skill_in_text(skill, job_text)]
    chinese_terms = set(re.findall(r'(?=([\u4e00-\u9fff]{2}))', job_text))

    def relevance(fact):
        # 技能命中优先，其次才比较中文描述重合的片段和可核对的数字。
        return (sum(_skill_in_text(skill, fact.casefold()) for skill in relevant),
                len(chinese_terms.intersection(re.findall(r'(?=([\u4e00-\u9fff]{2}))', fact))),
                bool(re.search(r'\d', fact)))

    candidates = [fact for fact in map(spaced, facts) if len(fact) <= 55]
    fact = max(candidates, key=relevance, default='')
    title = spaced(job.get('title'))
    company = spaced(job.get('company'))
    target = f'{company} 的 {title}' if company and title else company or title
    opening = f'关注到 {target} 岗位，' if target and len(target) <= 40 else '关注到这个岗位，'
    evidence = f'我的相关经历包括{fact}。' if fact else '相关经历已整理在简历中。'
    chosen = [spaced(skill) for skill in (relevant or skills)[:3]]
    ending = '可以进一步沟通岗位需求。'
    for count in range(len(chosen), -1, -1):
        skill_text = '相关技能包括 ' + '、'.join(chosen[:count]) + '。' if count else ''
        text = opening + evidence + skill_text + ending
        if len(text) <= 110:
            return text if len(text) >= 60 else text + '也可以结合简历中的项目经历展开交流。'
    return '关注到这个岗位，' + evidence + ending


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
        revision = resume_revision(args.run_dir)
        profile = normalize_profile(json.loads(Path(profile_path(args.run_dir)).read_text(encoding='utf-8')))
        raw_path = Path(resume_text_path(args.run_dir))
        raw = raw_path.read_text(encoding='utf-8') if raw_path.exists() else json.dumps(profile, ensure_ascii=False)
        if revision != resume_revision(args.run_dir):
            raise ValueError('读取时简历发生变化，请重新运行材料生成')
        facts = experience_facts(profile)
        folder = Path(materials_dir(args.run_dir))
        folder.mkdir(parents=True, exist_ok=True)

        def generate(index):
            job = jobs[index - 1]
            company = safe_name(job.get('company'))
            failures = []
            greeting = folder / f'greeting_{index}_{company}.txt'
            resume = folder / f'resume_{index}_{company}.json'
            inputs = material_revision(job, revision)
            # 两种材料各自尝试，单种失败不丢掉另一种成果。
            if args.greeting_mode != 'skip' and (args.force or not material_is_current(
                    greeting, 'greeting', job, inputs, mode=args.greeting_mode)):
                try:
                    context = greeting_context(job)
                    if args.greeting_mode == 'default':
                        text = default_greeting(context, profile['skills'], facts)
                    else:
                        prompt = prompt_template('greeting.st', profile=profile, job=context, resume_text=raw, facts=facts)
                        value = chat_json(prompt + '\n' + RULE + '\n请使用 JSON 对象 {"greeting":"招呼语全文"} 返回。', stage='greeting', run_dir=args.run_dir)
                        text = value.get('greeting') if isinstance(value, dict) else value
                        if not isinstance(text, str) or not text.strip():
                            raise ValueError('招呼语为空或结构无效')
                    write_text(greeting, text.strip())
                    mark_generated_file(greeting, job, input_revision=inputs, mode=args.greeting_mode)
                except Exception as exc:
                    failures.append('greeting: ' + str(exc))
            if args.resume_mode == 'ai' and (args.force or not material_is_current(resume, 'resume', job, inputs)):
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
                        'meta': job_metadata(job), 'input_revision': inputs,
                        'optimized_resume': optimized, 'suggestions': suggestions,
                    })
                except Exception as exc:
                    failures.append('resume: ' + str(exc))
            if failures:
                raise ValueError('; '.join(failures))
            return index

        outcomes = map_concurrent(indexes, generate, workers=args.workers, label=lambda item, _: f'#{item}')
        failed = [o.item for o in outcomes if not o.ok]
        print(f'材料完成 {len(indexes) - len(failed)}/{len(indexes)}；失败序号：{failed}')
        return 1 if failed else 0
    except Exception as exc:
        print(f'材料生成失败：{exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())

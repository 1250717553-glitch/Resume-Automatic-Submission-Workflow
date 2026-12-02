"""根据档案推断检索条件，显式命令行参数优先。"""
import argparse
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from paths import profile_path, crawl_params_path, role_recommendations_path
from llm.client import chat_json
from stages.parse_resume import normalize_profile, prompt_template, write_json
from matcher.requirements import _skill_in_text


def split_values(value):
    return [x.strip() for x in re.split('[,，、]', str(value or '')) if x.strip()]


def city_entry(value):
    raw_name = value.get('name', '') if isinstance(value, dict) else value
    name = raw_name.strip() if isinstance(raw_name, str) else ''
    code = ''
    try:
        from zhilian.city_codes import resolve_city
        resolved = resolve_city(name)
        code = resolved.get('code', '') if isinstance(resolved, dict) else str(resolved or '')
    except (ImportError, ValueError, KeyError, TypeError):
        pass
    return {'name': name, 'code': code}


def nonnegative(value, default):
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return default


def role_evidence(profile):
    facts = [profile['current_title'], *profile['skills'], *profile['certificates']]
    for item in profile['work_experience']:
        facts.extend((item['title'], item['description']))
    for item in profile['projects']:
        facts.extend((item['role'], item['description'], *item['highlights']))
    return dict(enumerate(dict.fromkeys(fact.strip() for fact in facts if fact.strip()), 1))


def ranked_roles(rows, evidence):
    result = []
    seen = set()
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict) or not isinstance(row.get('title'), str):
            continue
        title = row['title'].strip()
        ids = row.get('evidence_ids')
        if not isinstance(ids, list):
            continue
        facts = list(dict.fromkeys(evidence[i] for i in ids if type(i) is int and i in evidence))
        if not title or title.casefold() in seen or not facts:
            continue
        keywords = row.get('keywords')
        keywords = [word.strip() for word in keywords if isinstance(word, str) and word.strip()] if isinstance(keywords, list) else []
        seen.add(title.casefold())
        result.append({'title': title, 'keywords': list(dict.fromkeys(keywords)) or [title], 'evidence': facts})
        if len(result) == 5:
            break
    return result


def rule_roles(profile, evidence):
    titles = [profile['current_title'], *(item['title'] for item in profile['work_experience'])]
    rows = [{'title': title, 'evidence_ids': [i for i, fact in evidence.items() if fact == title.strip()]}
            for title in titles if title.strip()]
    signals = {
        'Python 后端开发': ('Python', 'FastAPI', 'Django', 'Flask'),
        'Java 后端开发': ('Java', 'Spring', 'MyBatis'),
        '前端开发': ('JavaScript', 'TypeScript', 'Vue', 'React', '前端开发'),
        '数据分析': ('SQL', '数据分析', 'Power BI', 'Tableau', '数据可视化'),
        '软件测试': ('自动化测试', '测试用例', 'Selenium', 'pytest', '接口测试'),
        '产品运营': ('用户运营', '活动运营', '留存分析', '内容运营'),
    }
    skills = {skill.strip() for skill in profile['skills']}
    skill_facts = {i: text.casefold() for i, text in evidence.items() if text in skills}
    for title, terms in signals.items():
        matches = {term: [i for i, fact in skill_facts.items() if _skill_in_text(term, fact)]
                   for term in terms}
        matches = {term: ids for term, ids in matches.items() if ids}
        if len(matches) >= 2 and (terms[0] not in ('Python', 'Java') or terms[0] in matches):
            ids = [i for hits in matches.values() for i in hits]
            rows.append({'title': title, 'keywords': [title, *matches], 'evidence_ids': ids})
    return ranked_roles(rows, evidence)


def main(argv=None):
    parser = argparse.ArgumentParser(description='推断智联检索参数，LLM 不可用时规则兜底')
    parser.add_argument('run_dir')
    for key in ('city', 'keywords', 'degree', 'experience', 'salary', 'job-type', 'scale'):
        parser.add_argument('--' + key)
    parser.add_argument('--count', type=int)
    parser.add_argument('--match-mode', choices=('quick', 'deep'))
    parser.add_argument('--offline', action='store_true', help='只用本地规则推荐岗位，不调用模型')
    args = parser.parse_args(argv)
    if args.count is not None and args.count < 0:
        parser.error('--count 必须大于等于 0')
    try:
        profile = normalize_profile(json.loads(Path(profile_path(args.run_dir)).read_text(encoding='utf-8')))
        evidence = role_evidence(profile)
        inferred, source = {}, 'fallback'
        if not args.offline:
            try:
                result = chat_json(prompt_template('crawl_params.st', profile=profile, preferences={},
                                                   evidence=evidence), stage='infer', run_dir=args.run_dir)
                if not isinstance(result, dict):
                    raise ValueError('推断结果必须为对象')
                inferred, source = result, 'infer'
            except Exception as exc:
                print(f'推断失败，使用规则兜底：{exc}', file=sys.stderr)
        roles = ranked_roles(inferred.get('roles'), evidence)
        role_source = 'llm' if roles else 'rules'
        if not roles:
            roles = rule_roles(profile, evidence)
        keywords = inferred.get('keywords') if evidence else []
        if not isinstance(keywords, list) or not any(isinstance(x, str) and x.strip() for x in keywords):
            keywords = [role['keywords'][0] for role in roles[:3]] or profile['skills'][:3]
        cities = inferred.get('cities')
        if not isinstance(cities, list) or not cities:
            cities = split_values(profile.get('expected_city')) or ['全国']
        filters = inferred.get('filters') if isinstance(inferred.get('filters'), dict) else {}
        out = {
            'keywords': [x.strip() for x in keywords if isinstance(x, str) and x.strip()],
            'cities': [city_entry(x) for x in cities if isinstance(x, (str, dict))],
            'count_per_keyword': nonnegative(inferred.get('count_per_keyword'), 100),
            'match_mode': inferred.get('match_mode') if inferred.get('match_mode') in ('quick', 'deep') else 'quick',
            'top_n': nonnegative(inferred.get('top_n'), 15),
            'min_count': nonnegative(inferred.get('min_count'), 20),
            'filters': {k: filters.get(k) if isinstance(filters.get(k), str) else '' for k in ('degree', 'experience', 'salary', 'job_type', 'scale')},
            'source': source,
        }
        if args.city is not None:
            out['cities'] = [city_entry(x) for x in split_values(args.city)]
        if args.keywords is not None:
            out['keywords'] = split_values(args.keywords)
        if args.count is not None:
            out['count_per_keyword'] = args.count
        if args.match_mode:
            out['match_mode'] = args.match_mode
        for key in out['filters']:
            if getattr(args, key) is not None:
                out['filters'][key] = getattr(args, key)
        write_json(crawl_params_path(args.run_dir), out)
        write_json(role_recommendations_path(args.run_dir), {'source': role_source, 'roles': roles})
        print('已写 crawl_params.json；source=' + source)
        print('可检索岗位方向：' + ('、'.join(role['title'] for role in roles) or '简历中可用于推荐的证据不足'))
        if not out['keywords']:
            print('缺少岗位检索词。请补充简历经历或使用 --keywords 指定目标岗位后重跑 infer。', file=sys.stderr)
            return 1
        return 0
    except Exception as exc:
        print(f'参数推断失败：{exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())

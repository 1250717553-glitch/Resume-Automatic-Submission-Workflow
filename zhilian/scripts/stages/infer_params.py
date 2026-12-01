"""根据档案推断检索条件，显式命令行参数优先。"""
import argparse
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from paths import profile_path, crawl_params_path
from llm.client import chat_json
from stages.parse_resume import prompt_template, write_json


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


def main(argv=None):
    parser = argparse.ArgumentParser(description='推断智联检索参数，LLM 不可用时规则兜底')
    parser.add_argument('run_dir')
    for key in ('city', 'keywords', 'degree', 'experience', 'salary', 'job-type', 'scale'):
        parser.add_argument('--' + key)
    parser.add_argument('--count', type=int)
    parser.add_argument('--match-mode', choices=('quick', 'deep'))
    args = parser.parse_args(argv)
    if args.count is not None and args.count < 0:
        parser.error('--count 必须大于等于 0')
    try:
        profile = json.loads(Path(profile_path(args.run_dir)).read_text(encoding='utf-8'))
        source = 'infer'
        try:
            inferred = chat_json(prompt_template('crawl_params.st', profile=profile, preferences={}), stage='infer', run_dir=args.run_dir)
            if not isinstance(inferred, dict):
                raise ValueError('推断结果必须为对象')
        except Exception as exc:
            print(f'推断失败，使用规则兜底：{exc}', file=sys.stderr)
            inferred, source = {}, 'fallback'
        keywords = inferred.get('keywords')
        if not isinstance(keywords, list) or not any(isinstance(x, str) and x.strip() for x in keywords):
            keywords = profile.get('skills', [])[:3] or [profile.get('current_title') or '开发']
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
        print('已写 crawl_params.json；source=' + source)
        return 0
    except Exception as exc:
        print(f'参数推断失败：{exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())

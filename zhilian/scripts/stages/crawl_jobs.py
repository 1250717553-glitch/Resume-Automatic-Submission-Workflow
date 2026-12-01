"""智联招聘采集阶段 CLI。"""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from paths import crawl_summary_path, job_data_dir
from utils.log import write_json
from zhilian.crawler import CrawlBlocked, crawl


def main(argv=None):
    parser = argparse.ArgumentParser(description='智联岗位爬取；dry-run 只解析本地 HTML，不写盘')
    parser.add_argument('--params', required=True, help='crawl_params.json 路径')
    parser.add_argument('--run-dir', required=True, help='本轮运行目录')
    parser.add_argument('--headless', action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument('--count', type=int, default=None,
                        help='每个关键词/城市的岗位上限；0=不限；缺省读取 crawl_params.json')
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--dump-html', help='dry-run 时读取；真实抓取时保存列表 HTML')
    args = parser.parse_args(argv)
    if args.count is not None and args.count < 0:
        print(f'--count 不能为负数：{args.count}', file=sys.stderr)
        return 2
    try:
        params = json.loads(Path(args.params).read_text(encoding='utf-8-sig'))
        if args.dry_run and not args.dump_html:
            # plan-only：不启动浏览器、不要求登录态、不写盘。
            print(json.dumps({
                'dry_run': True,
                'keywords': params.get('keywords') or [],
                'cities': params.get('cities') or [],
                'count_limit': args.count if args.count is not None else params.get('count_per_keyword'),
                'max_pages': params.get('max_pages'),
                'min_count': params.get('min_count'),
                'filters': params.get('filters') or {},
                'unsupported': [key for key in ('filters', 'min_count') if params.get(key)] or [],
                'note': '不会启动浏览器；真实抓取需要登录态，提供 --dump-html 可离线解析；'
                        'filters/min_count 当前仅报告，未在服务端搜索生效',
            }, ensure_ascii=False, indent=2))
            return 0
        params['run_dir'] = str(Path(args.run_dir).resolve())
        from datetime import datetime
        output = Path(job_data_dir()) / (datetime.now().strftime('%Y-%m-%d_%H-%M-%S_%f') + '.csv')
        target = crawl_summary_path(args.run_dir)
        if not args.dry_run:
            write_json(target, {'status': 'incomplete', 'files': []})
        summary = crawl(params, str(output), headless=args.headless, count_limit=args.count,
                        dump_html=args.dump_html, dry_run=args.dry_run)
        if not args.dry_run:
            write_json(target, {**summary, 'status': 'completed'})
        # summary 由 crawler.crawl 统一打印（含 dry-run），这里不再重复输出。
        return 0
    except CrawlBlocked as exc:
        print(str(exc), file=sys.stderr)
        print('请先运行：python scripts/zhilian/auth.py （人工扫码/处理验证码后重新采集）', file=sys.stderr)
        return 1
    except (OSError, ValueError, RuntimeError) as exc:
        print(f'爬取失败：{exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())

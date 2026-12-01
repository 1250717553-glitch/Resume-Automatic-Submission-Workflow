"""智联招聘采集阶段 CLI。"""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from paths import crawl_summary_path, job_data_dir
from zhilian.crawler import CrawlBlocked, crawl


def main(argv=None):
    parser = argparse.ArgumentParser(description='智联岗位爬取；dry-run 只解析本地 HTML，不写盘')
    parser.add_argument('--params', required=True, help='crawl_params.json 路径')
    parser.add_argument('--run-dir', required=True, help='本轮运行目录')
    parser.add_argument('--headless', action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument('--count', type=int, default=None, help='每个关键词/城市的岗位上限；0 不限')
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--dump-html', help='dry-run 时读取；真实抓取时保存列表 HTML')
    args = parser.parse_args(argv)
    try:
        params = json.loads(Path(args.params).read_text(encoding='utf-8-sig'))
        params['run_dir'] = str(Path(args.run_dir).resolve())
        from datetime import datetime
        output = Path(job_data_dir()) / (datetime.now().strftime('%Y-%m-%d_%H-%M-%S_%f') + '.csv')
        summary = crawl(params, str(output), headless=args.headless, count_limit=args.count,
                        dump_html=args.dump_html, dry_run=args.dry_run)
        if not args.dry_run:
            target = Path(crawl_summary_path(args.run_dir))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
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

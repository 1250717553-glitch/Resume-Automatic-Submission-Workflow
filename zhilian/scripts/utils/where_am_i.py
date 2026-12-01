"""根据最新运行产物提示续跑阶段。"""
from pathlib import Path
import argparse
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from paths import get_latest_run_dir


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_dir', nargs='?')
    args = parser.parse_args(argv)
    value = args.run_dir or get_latest_run_dir()
    if not value:
        print('没有最近运行，请先执行 parse。')
        return 3
    root = Path(value).resolve()
    if not root.is_dir():
        print(f'运行目录不存在：{root}')
        return 3
    stages = [('state/profile.json', 'parse'), ('state/crawl_params.json', 'infer'), ('state/crawl_summary.json', 'crawl'), ('state/scored_jobs.json', 'match'), ('state/qualified_jobs.json', 'merge')]
    missing = next((stage for name, stage in stages if not (root / name).is_file()), None)
    print(f'运行目录：{root}')
    print(f'建议检查/续跑：{missing or "materials verify render（请检查逐岗产物）"}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

"""清理指定运行目录中可重建的 intermediate 产物。"""
from pathlib import Path
import argparse
import shutil


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_dir')
    args = parser.parse_args(argv)
    root = Path(args.run_dir).expanduser().resolve()
    if not root.is_dir():
        parser.error(f'运行目录不存在：{root}')
    target = root / 'intermediate'
    if target.is_symlink():
        parser.error('拒绝清理符号链接 intermediate')
    if target.is_dir():
        shutil.rmtree(target)
    target.mkdir(exist_ok=True)
    print(f'已清理：{target}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

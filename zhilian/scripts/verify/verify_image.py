"""使用采样像素检查 PNG 空白和异常尺寸。"""
import argparse
from pathlib import Path
import sys


def inspect_image(path):
    from PIL import Image, ImageStat
    with Image.open(path) as image:
        width, height = image.size
        sample = image.convert('L')
        sample.thumbnail((240, 1000))
        stats = ImageStat.Stat(sample)
        pixels = list(sample.get_flattened_data() if hasattr(sample, 'get_flattened_data') else sample.getdata())
        ink_ratio = sum(x < 240 for x in pixels) / len(pixels)
        variance = stats.var[0]
        issues = []
        if width != 1200:
            issues.append('宽度不是1200px')
        if height < 400:
            issues.append(f'高度异常小，疑似截断（高度 {height}px < 400px）')
        if variance < 2 or ink_ratio < 0.001:
            issues.append('近全白或纯色图')
        return {'width': width, 'height': height, 'bytes': path.stat().st_size, 'variance': round(variance, 2), 'ink_ratio': round(ink_ratio, 5), 'issues': issues}


def main(argv=None):
    parser = argparse.ArgumentParser(description='检查简历 PNG 尺寸、大小与空白情况')
    parser.add_argument('deliver_dir')
    parser.add_argument('--all', action='store_true')
    args = parser.parse_args(argv)
    try:
        from PIL import Image
    except ImportError:
        print('缺少 Pillow，请运行 python -m pip install Pillow', file=sys.stderr)
        return 1
    root = Path(args.deliver_dir)
    files = [root] if root.is_file() else sorted(root.rglob('*.png'))
    if not files:
        print('没有 PNG 可检查', file=sys.stderr)
        return 1
    bad = False
    for path in files:
        try:
            result = inspect_image(path)
            print(f'{path.name}: {result}')
            bad |= bool(result['issues'])
        except Exception as exc:
            print(f'{path}: 图片不可读：{exc}', file=sys.stderr)
            bad = True
    return int(bad)


if __name__ == '__main__':
    raise SystemExit(main())

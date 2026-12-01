"""用 Pillow 纯绘制中文简历长图，不需要浏览器。"""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stages.gen_materials import load_jobs, parse_only, safe_name
from deliver.write_application_md import job_directory, find_material


FONT_CANDIDATES = (
    'C:/Windows/Fonts/msyh.ttc', 'C:/Windows/Fonts/msyhbd.ttc',
    'C:/Windows/Fonts/simhei.ttf', 'C:/Windows/Fonts/simsun.ttc',
    'C:/Windows/Fonts/Deng.ttf', 'C:/Windows/Fonts/DengXian.ttf',
    '/System/Library/Fonts/PingFang.ttc', '/System/Library/Fonts/Hiragino Sans GB.ttc',
    '/System/Library/Fonts/STHeiti Medium.ttc',
    '/usr/share/fonts/truetype/wqy/wqy-microhei.ttc', '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc',
    '/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc', '/usr/share/fonts/truetype/noto/NotoSerifCJK-Regular.ttc',
    '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
)


def _find_font() -> str:
    for candidate in FONT_CANDIDATES:
        if Path(candidate).is_file():
            return candidate
    # 免安装字体探测（fontconfig），没有就直接失败，避免产出不可读的长图。
    import subprocess
    for family in ('Noto Sans CJK SC', 'WenQuanYi Micro Hei', 'Microsoft YaHei', 'PingFang SC'):
        try:
            out = subprocess.run(['fc-match', '-f', '%{file}', family], capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.SubprocessError):
            break
        if out.returncode == 0 and out.stdout.strip() and Path(out.stdout.strip()).is_file():
            return out.stdout.strip()
    raise RuntimeError('未找到可用的中文字体（尝试 msyh/PingFang/Noto/WQY）；'
                       '请安装中文字体或把字体文件放到系统字体目录，渲染已中止以免生成不可读长图。')


def load_fonts():
    from PIL import ImageFont
    path = _find_font()
    try:
        return {size: ImageFont.truetype(path, size) for size in (30, 36, 52)}
    except OSError as exc:
        raise RuntimeError(f'字体文件无法加载：{path}（{exc}）') from exc


def render_profile(profile, target):
    from PIL import Image, ImageDraw
    fonts = load_fonts()
    probe = ImageDraw.Draw(Image.new('RGB', (1, 1)))
    rows = []
    y = 48
    bottom = y

    def add_text(text, size=30):
        nonlocal y, bottom
        color = '#17395c' if size > 30 else '#242c34'
        for paragraph in str(text or '').splitlines():
            wrapped = ''
            for char in paragraph.strip():
                if wrapped and probe.textlength(wrapped + char, font=fonts[size]) > 1072:
                    add_row(wrapped, size, color)
                    wrapped = ''
                wrapped += char
            if wrapped:
                add_row(wrapped, size, color)

    def add_row(text, size, color):
        nonlocal y, bottom
        # 以字形实际边界布局，最后一行下方只保留固定 padding。
        bbox = probe.textbbox((0, 0), text, font=fonts[size])
        rows.append((y - bbox[1], text, size, color))
        bottom = y + bbox[3] - bbox[1]
        y = bottom + 14

    def join_fields(item, keys, separator=' | '):
        return separator.join(str(item.get(k) or '').strip() for k in keys if str(item.get(k) or '').strip())

    def section(title, content):
        nonlocal y
        content = [str(x).strip() for x in content if str(x or '').strip()]
        if not content:
            return
        y += 18
        add_text(title, 36)
        for text in content:
            add_text(text)

    add_text(profile.get('name') or '简历', 52)
    section('联系方式', [join_fields(profile, ('phone', 'email', 'expected_city'))])
    section('个人概况', [join_fields(profile, ('current_title', 'degree', 'school', 'major'))])
    section('技能', ['、'.join(profile.get('skills') or [])])
    work = []
    for item in profile.get('work_experience') or []:
        work.extend([join_fields(item, ('company', 'title'), ' · '), join_fields(item, ('start', 'end'), ' — '), item.get('description')])
    section('工作经历', work)
    projects = []
    for item in profile.get('projects') or []:
        projects.extend([item.get('name'), item.get('role'), item.get('description')])
        projects.extend('• ' + str(x).strip() for x in item.get('highlights') or [] if str(x or '').strip())
    section('项目经历', projects)
    section('教育经历', [join_fields(item, ('school', 'major', 'degree', 'start', 'end')) for item in profile.get('education') or []])
    section('证书', ['、'.join(profile.get('certificates') or [])])
    section('自我评价', [profile.get('self_evaluation')])
    # 内容高度随排版增长，不设置最小画布高度；底边留白固定为48px。
    image = Image.new('RGB', (1200, bottom + 48), 'white')
    draw = ImageDraw.Draw(image)
    for top, text, size, color in rows:
        draw.text((64, top), text, font=fonts[size], fill=color)
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    image.save(target, 'PNG')
    return image.size


def main(argv=None):
    parser = argparse.ArgumentParser(description='把定制简历渲染为宽1200px中文长图')
    parser.add_argument('run_dir')
    parser.add_argument('--only')
    parser.add_argument('--name')
    # 保留流水线参数兼容性；纯 Pillow 绘制无需浏览器或显示环境。
    parser.add_argument('--headless', action='store_true')
    args = parser.parse_args(argv)
    try:
        import PIL
    except ImportError:
        print('缺少 Pillow，请运行 python -m pip install Pillow', file=sys.stderr)
        return 1
    try:
        jobs = load_jobs(args.run_dir)
        count, failed = 0, []
        for index in parse_only(args.only, len(jobs)):
            source = find_material(args.run_dir, 'resume', index, '.json')
            if source is None:
                if args.only:
                    failed.append(index)
                continue
            try:
                profile = json.loads(source.read_text(encoding='utf-8'))['optimized_resume']
                name = args.name or profile.get('name')
                if not name:
                    raise ValueError('缺少姓名，请传 --name')
                job = jobs[index - 1]
                target = job_directory(args.run_dir, index, job) / f'{safe_name(name)}-{safe_name(job.get("title"))}.png'
                size = render_profile(profile, target)
                print(f'{target} {size[0]}x{size[1]}')
                count += 1
            except Exception as exc:
                print(f'#{index} 渲染失败：{exc}', file=sys.stderr)
                failed.append(index)
        if count == 0:
            print('没有可渲染的定制简历', file=sys.stderr)
        return 1 if failed or count == 0 else 0
    except Exception as exc:
        print(f'渲染失败：{exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())

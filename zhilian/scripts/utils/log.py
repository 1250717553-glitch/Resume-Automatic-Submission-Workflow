"""日志与 UTF-8 原子文件读写。"""
import json
import logging
import os
from pathlib import Path
import sys
import tempfile


def get_logger(name):
    logger = logging.getLogger(name)
    if not logging.getLogger().handlers:
        logging.basicConfig(level=logging.INFO, format='%(levelname)s %(name)s: %(message)s')
    return logger


def _print(text, color):
    colored = sys.stdout.isatty() and os.environ.get('TERM') != 'dumb' and not os.environ.get('NO_COLOR')
    print(f'\033[{color}m{text}\033[0m' if colored else text)


def banner(text='智联招聘工作流'): _print(f'=== {text} ===', '36')
def hr(): print('-' * 60)
def ok(text): _print(f'[OK] {text}', '32')
def warn(text): _print(f'[WARN] {text}', '33')
def err(text): _print(f'[ERROR] {text}', '31')


def write_text(path, text):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        # 临时文件与目标同目录，确保替换不跨文件系统。
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', newline='', dir=target.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def read_text(path):
    return Path(path).read_text(encoding='utf-8')


def write_json(path, obj):
    write_text(path, json.dumps(obj, ensure_ascii=False, indent=2) + '\n')


def read_json(path):
    return json.loads(read_text(path))

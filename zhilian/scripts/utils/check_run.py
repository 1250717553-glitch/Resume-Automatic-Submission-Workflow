"""本地检查运行阶段，按固定字段导出可提交到 Git 的 JSON。"""
import argparse
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from paths import get_latest_run_dir
from utils.log import read_json, write_json
from utils.run_log import STEPS, run_log_dir

LOG_NAME = re.compile(r'(pipeline|apply)-(\d{1,20})-[0-9a-f]{32}\.json')


def valid_exit(value):
    return value is None or (type(value) is int and -2**31 <= value < 2**32)


def summarize(path, entrypoint):
    invalid = {'entrypoint': entrypoint, 'status': 'invalid', 'exit_code': None, 'steps': []}
    try:
        data = read_json(path)
    except (OSError, ValueError):
        return invalid
    if not isinstance(data, dict) or data.get('entrypoint') != entrypoint:
        return invalid
    code, steps = data.get('exit_code'), data.get('steps')
    if 'exit_code' not in data or not valid_exit(code) or not isinstance(steps, list):
        return invalid
    safe_steps = []
    for index, step in enumerate(steps):
        if not isinstance(step, dict) or not {'stage', 'duration_ms', 'exit_code'} <= step.keys():
            return invalid
        stage, duration, step_code = step['stage'], step['duration_ms'], step['exit_code']
        if not isinstance(stage, str) or stage not in STEPS[entrypoint] or not valid_exit(step_code):
            return invalid
        if step_code is None:
            if duration is not None or index != len(steps) - 1 or code is not None:
                return invalid
        elif type(duration) is not int or not 0 <= duration < 2**63:
            return invalid
        safe_steps.append({'stage': stage, 'duration_ms': duration, 'exit_code': step_code})
    if code == 0 and (not safe_steps or any(step['exit_code'] != 0 for step in safe_steps)):
        return invalid
    status = 'incomplete' if code is None else 'ok' if code == 0 else 'failed'
    return {'entrypoint': entrypoint, 'status': status, 'exit_code': code, 'steps': safe_steps}


def main(argv=None):
    parser = argparse.ArgumentParser(description='检测智联运行日志，可导出不含个人信息的诊断报告')
    parser.add_argument('--run-dir', help='默认读取最近一次运行目录')
    parser.add_argument('--all', action='store_true', help='检查所有调用记录，默认只检查各入口的最新一条')
    parser.add_argument('--export', type=Path, help='将诊断 JSON 写入文件，如 diagnostics/my-run.json')
    args = parser.parse_args(argv)
    try:
        root = args.run_dir or get_latest_run_dir()
        logs = []
        if root:
            for path in run_log_dir(root).glob('*.json'):
                if match := LOG_NAME.fullmatch(path.name):
                    logs.append((int(match[2]), path, match[1]))
        if not logs:
            print('没有运行日志，请指定有日志的 --run-dir', file=sys.stderr)
            return 2
        logs.sort()
        if not args.all:
            latest = {entrypoint: (timestamp, path, entrypoint) for timestamp, path, entrypoint in logs}
            logs = sorted(latest.values())
        report = {'version': 1, 'invocations': [summarize(path, source) for _, path, source in logs]}
        if args.export:
            write_json(args.export, report)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return int(any(item['status'] != 'ok' for item in report['invocations']))
    except (OSError, ValueError) as exc:
        print(f'日志检测失败：{exc}', file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())

"""记录流水线阶段与投递入口的退出状态，可导出不含业务数据的日志。"""
from pathlib import Path
import sys
import time
from uuid import uuid4

from paths import intermediate_dir
from utils.log import write_json

STEPS = {
    'pipeline': frozenset(('check_resume', 'llm_check', 'parse', 'infer', 'crawl', 'match', 'deep', 'merge',
                           'materials', 'verify', 'render', 'publish_latest', 'write_application_md',
                           'build_qualified_pool')),
    'apply': frozenset(('preview', 'preflight', 'delivery')),
}


def run_log_dir(run_dir):
    return Path(intermediate_dir(run_dir)) / 'run_logs'


class RunLog:
    def __init__(self, run_dir, entrypoint):
        self.path = run_log_dir(run_dir) / f'{entrypoint}-{time.time_ns()}-{uuid4().hex}.json'
        self.data = {'entrypoint': entrypoint, 'exit_code': None, 'steps': []}

    def _save(self):
        try:
            write_json(self.path, self.data)
        except OSError:
            print('[日志] 无法写入运行诊断文件，请检查运行目录权限和磁盘空间', file=sys.stderr)

    def step(self, name, operation, *args, **kwargs):
        if name not in STEPS[self.data['entrypoint']]:
            raise ValueError('未知日志阶段')
        entry = {'stage': name, 'duration_ms': None, 'exit_code': None}
        self.data['steps'].append(entry)
        self._save()
        started = time.monotonic()
        try:
            entry['exit_code'] = operation(*args, **kwargs)
            return entry['exit_code']
        except KeyboardInterrupt:
            entry['exit_code'] = 130
            raise
        except Exception:
            entry['exit_code'] = 1
            raise
        finally:
            entry['duration_ms'] = round((time.monotonic() - started) * 1000)
            self._save()

    def run(self, operation, *args):
        self._save()
        try:
            self.data['exit_code'] = operation(*args)
            return self.data['exit_code']
        except KeyboardInterrupt:
            print('[中断] 用户取消', file=sys.stderr)
            self.data['exit_code'] = 130
            return 130
        except Exception:
            self.data['exit_code'] = 1
            raise
        finally:
            self._save()

"""检查生效配置，可选择执行最小请求。"""
from pathlib import Path
import argparse
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from llm.config import ConfigError, resolve, describe
from llm.client import check_config


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--no-call', action='store_true')
    parser.add_argument('--stage', default=None, help='按阶段读取 config.stages 覆盖')
    for name in ('model', 'base-url', 'api-key', 'config-path', 'protocol'):
        parser.add_argument('--' + name)
    args = parser.parse_args(argv)
    try:
        cfg = resolve(stage=args.stage, model=args.model, base_url=args.base_url, api_key=args.api_key, config_path=args.config_path, protocol=args.protocol)
        print(describe(cfg))
        result = check_config(cfg, make_call=not args.no_call)
    except ConfigError as exc:
        print(f'配置错误：{exc}')
        return 3
    print(result['message'])
    return 0 if result['ok'] else 3 if result.get('kind') == 'config' else 1


if __name__ == '__main__':
    raise SystemExit(main())

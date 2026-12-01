"""保留工具目录的预检入口。"""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stages.llm_check import main

if __name__ == '__main__':
    raise SystemExit(main())

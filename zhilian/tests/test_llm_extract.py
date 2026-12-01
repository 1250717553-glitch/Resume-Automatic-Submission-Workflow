"""兼容任务板中旧验收文件名。"""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from llm.client import extract_json, strip_fence


def test_extract_entry():
    assert extract_json('结果：```json\n{"ok":true}\n```') == {'ok': True}
    assert strip_fence('```text\n内容\n```') == '内容'

from pathlib import Path
import importlib.util
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import paths
from utils.log import read_json, write_json, read_text, write_text


def test_run_dirs(tmp_path):
    base = tmp_path / '中文 空格'
    first = Path(paths.create_run_dir(str(base)))
    second = Path(paths.create_run_dir(str(base)))
    assert first != second
    assert first.is_absolute()
    assert {p.name for p in first.iterdir()} == {'state', 'materials', 'deliver', 'intermediate'}
    assert paths.get_latest_run_dir(str(base)) == str(second)
    assert paths.get_latest_run_dir(str(tmp_path / 'missing')) is None
    assert Path(paths.profile_path(first)) == first / 'state/profile.json'
    assert Path(paths.llm_usage_path(first)) == first / 'intermediate/llm_usage.jsonl'
    for name in ('profile_validation', 'crawl_params', 'crawl_summary', 'scored_jobs', 'qualified_jobs', 'match_analysis', 'apply_log'):
        assert Path(getattr(paths, name + '_path')(first)) == first / 'state' / (name + '.json')
    for name in ('materials', 'deliver', 'intermediate'):
        assert Path(getattr(paths, name + '_dir')(first)) == first / name
    assert Path(paths.resume_text_path(first)) == first / 'state/resume_text.txt'
    assert Path(paths.sent_ledger_path()) == Path(paths.STATE_DIR) / 'sent_ledger.json'


def test_atomic_unicode(tmp_path):
    file = tmp_path / '中文 目录' / '文件.json'
    write_json(file, {'姓名': '张三'})
    assert read_json(file) == {'姓名': '张三'}
    write_text(file, '新内容')
    assert read_text(file) == '新内容'
    assert [p.name for p in file.parent.iterdir()] == ['文件.json']

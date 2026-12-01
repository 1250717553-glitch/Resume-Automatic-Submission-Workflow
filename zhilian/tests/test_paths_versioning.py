"""run 目录版本化与 LATEST 指针。"""
import datetime as _dt
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import paths


class _FrozenDatetime(_dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, 1, 10, 0, 0)


def test_same_second_runs_get_distinct_dirs_and_pointer(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, 'datetime', _FrozenDatetime)
    first = paths.create_run_dir(str(tmp_path))
    second = paths.create_run_dir(str(tmp_path))
    assert first != second
    assert Path(second).name.endswith('-1')
    for name in ('state', 'materials', 'deliver', 'intermediate'):
        assert (Path(second) / name).is_dir()
    pointer = Path(tmp_path) / 'LATEST.txt'
    assert pointer.read_text(encoding='utf-8').strip() == second
    assert paths.get_latest_run_dir(str(tmp_path)) == second


def test_missing_or_broken_pointer_falls_back(tmp_path):
    assert paths.get_latest_run_dir(str(tmp_path)) is None
    (tmp_path / 'LATEST.txt').write_text('', encoding='utf-8')
    assert paths.get_latest_run_dir(str(tmp_path)) is None
    (tmp_path / 'LATEST.txt').write_text(str(tmp_path / 'nope'), encoding='utf-8')
    assert paths.get_latest_run_dir(str(tmp_path)) is None

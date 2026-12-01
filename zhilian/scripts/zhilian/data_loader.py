"""job_data/*.csv 的读取与去重（离线，纯标准库）。

上游 ``crawl`` 阶段把每次抓取写成 ``job_data/zhilian_<关键词>_<时间>.csv``（见 PLAN.md 第 4 节），
下游 ``match`` / ``deep`` 阶段需要把它们合成一份内存里的职位表。这个模块就是那层胶水：

- 只用 ``csv`` + ``pathlib``，不联网、不依赖 ``scripts.paths``；
- 表头按 ``JOB_FIELDS`` 对齐：**缺列补空串、多列忽略**（旧 CSV 也能读）；
- 按 ``parsers.dedupe_key`` 去重，**保留首次出现的顺序**；
- 坏文件 / 坏行 / 缺文件一律 warn + 跳过，绝不抛异常 —— 半份数据也比崩掉强。
"""

from __future__ import annotations

import csv
import os
import warnings
from pathlib import Path

from .parsers import JOB_FIELDS, dedupe_key

__all__ = [
    "DATA_DIR",
    "load_job_data",
    "list_available_job_files",
    "read_job_csv",
]

#: 项目根（``scripts/zhilian/data_loader.py`` → 上三级）。
PROJECT_ROOT = Path(__file__).resolve().parents[2]

#: 默认职位数据目录；可用 ``ZHILIAN_JOB_DATA_DIR`` 环境变量覆盖（测试用）。
DATA_DIR = PROJECT_ROOT / "job_data"

_CSV_ENCODINGS = ("utf-8-sig", "utf-8", "gb18030")


def _warn(message: str) -> None:
    warnings.warn(message, RuntimeWarning, stacklevel=3)


def _data_dir() -> Path:
    override = os.environ.get("ZHILIAN_JOB_DATA_DIR")
    return Path(override) if override else DATA_DIR


def _read_text_rows(path: Path) -> tuple[list[str], list[dict]]:
    """读一个 CSV，返回 ``(表头, 行列表)``；编码逐个回退。"""
    last_error: Exception | None = None
    for encoding in _CSV_ENCODINGS:
        try:
            with path.open("r", encoding=encoding, newline="") as handle:
                reader = csv.DictReader(handle)
                header = list(reader.fieldnames or [])
                rows = [dict(row) for row in reader]
            return header, rows
        except UnicodeDecodeError as exc:  # 换下一个编码再试
            last_error = exc
            continue
        except csv.Error as exc:
            _warn("CSV 解析失败，已跳过 %s：%s" % (path, exc))
            return [], []
        except OSError as exc:
            _warn("读不到 %s：%s" % (path, exc))
            return [], []
    _warn("无法解码 %s（试过 %s）：%s" % (path, "/".join(_CSV_ENCODINGS), last_error))
    return [], []


def _normalize_row(row: dict, *, path: Path, lineno: int) -> dict | None:
    """按 ``JOB_FIELDS`` 补空串；整行空白的直接丢掉。"""
    clean = {}
    for field in JOB_FIELDS:
        value = row.get(field)
        clean[field] = "" if value is None else str(value).strip()
    if not any(clean.values()):
        return None
    missing = [f for f in JOB_FIELDS if f not in row]
    if missing and lineno == 1:
        _warn(
            "%s 缺少列 %s，已按空串补齐（旧格式 CSV？）"
            % (path.name, ",".join(missing))
        )
    return clean


def read_job_csv(path) -> list[dict]:
    """读单个 CSV → ``JOB_FIELDS`` 字典列表（不去重、不排序）。"""
    path = Path(path)
    if not path.is_file():
        _warn("职位文件不存在，已跳过：%s" % path)
        return []
    _, rows = _read_text_rows(path)
    out: list[dict] = []
    for index, row in enumerate(rows, start=1):
        try:
            clean = _normalize_row(row, path=path, lineno=index)
        except Exception as exc:  # 单行坏数据不该拖垮整批
            _warn("跳过 %s 第 %d 行：%s" % (path.name, index, exc))
            continue
        if clean is not None:
            out.append(clean)
    return out


def list_available_job_files(directory=None) -> list[dict]:
    """扫 ``job_data/*.csv``，返回 ``[{"path": str, "count": int}, ...]``。

    ``count`` 是**数据行数**（不含表头），按 ``csv.reader`` 实际解析行算，
    所以带引号换行的字段不会被多算。文件按名字排序，保证输出稳定。
    """
    folder = Path(directory) if directory is not None else _data_dir()
    if not folder.is_dir():
        return []
    files: list[dict] = []
    for path in sorted(folder.glob("*.csv")):
        count = 0
        try:
            with path.open("r", encoding="utf-8-sig", newline="") as handle:
                reader = csv.reader(handle)
                next(reader, None)  # 表头
                for _ in reader:
                    count += 1
        except (OSError, csv.Error, UnicodeDecodeError) as exc:
            _warn("统计行数失败 %s：%s" % (path, exc))
            count = 0
        files.append({"path": str(path), "count": count})
    return files


def load_job_data(csv_paths=None) -> list[dict]:
    """把多个 CSV 合成一份去重后的职位表（保序）。

    :param csv_paths: 单个路径、路径列表，或 ``None``（= 自动扫 ``job_data/``）。
    :returns: ``JOB_FIELDS`` 字典列表，``job_id`` / ``link`` 去重，先到先得。
    """
    if csv_paths is None:
        paths = [item["path"] for item in list_available_job_files()]
    elif isinstance(csv_paths, (str, Path)):
        paths = [csv_paths]
    else:
        try:
            paths = list(csv_paths)
        except TypeError:
            _warn("csv_paths 类型不支持（%r），按空处理" % (type(csv_paths).__name__,))
            return []

    merged: list[dict] = []
    seen: set[str] = set()
    for path in paths:
        for index, row in enumerate(read_job_csv(path), start=1):
            key = dedupe_key(row)
            if not key:
                # 连标题/公司都没有的行无法参与去重，用「文件+行号」占位，
                # 免得把一堆互不相同的残行合并成一条。
                key = "row:%s:%d" % (Path(path).name, index)
            if key in seen:
                continue
            seen.add(key)
            merged.append(row)
    return merged

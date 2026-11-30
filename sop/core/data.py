"""数据驱动执行：把 CSV / JSON / YAML 读成一组行，每行跑一遍流程。

行数据通过 ``{{data.列名}}`` 在流程参数和值里引用。
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import yaml

from .errors import FlowError


def load_data(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        raise FlowError(f"数据文件不存在: {path}")
    suffix = path.suffix.lower()
    if suffix == ".csv":
        return _load_csv(path)
    if suffix == ".json":
        return _load_json(path)
    if suffix in {".yaml", ".yml"}:
        return _load_yaml(path)
    raise FlowError(f"不支持的数据格式: {path.suffix}（支持 csv / json / yaml）")


def _normalize(rows: Any, path: Path) -> list[dict[str, Any]]:
    if not isinstance(rows, list):
        raise FlowError(f"{path} 的数据必须是列表，每项是一行（映射）")
    result: list[dict[str, Any]] = []
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            raise FlowError(f"{path} 第 {index} 行不是映射（列名: 值）")
        result.append(dict(row))
    return result


def _load_csv(path: Path) -> list[dict[str, Any]]:
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            if not reader.fieldnames:
                raise FlowError(f"{path} 缺少表头")
            return [dict(row) for row in reader]
    except csv.Error as exc:
        raise FlowError(f"{path} 不是合法 CSV: {exc}") from exc


def _load_json(path: Path) -> list[dict[str, Any]]:
    try:
        return _normalize(json.loads(path.read_text(encoding="utf-8")), path)
    except json.JSONDecodeError as exc:
        raise FlowError(f"{path} 不是合法 JSON: {exc}") from exc


def _load_yaml(path: Path) -> list[dict[str, Any]]:
    try:
        return _normalize(yaml.safe_load(path.read_text(encoding="utf-8")), path)
    except yaml.YAMLError as exc:
        raise FlowError(f"{path} 不是合法 YAML: {exc}") from exc

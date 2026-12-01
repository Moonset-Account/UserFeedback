"""碎片集合的 JSON 读写（只依赖标准库，不访问网络）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable, Union

from .model import Piece


def load_pieces(path: Union[str, Path]) -> tuple[Piece, ...]:
    """从 JSON 文件读取碎片列表。"""
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    if isinstance(data, dict):
        data = data.get("pieces")
    if not isinstance(data, list):
        raise ValueError("JSON 顶层必须是碎片数组或含 pieces 字段的对象")
    return tuple(Piece.from_dict(item) for item in data)


def dump_pieces(pieces: Iterable[Piece], path: Union[str, Path]) -> None:
    """把碎片列表写入 JSON 文件。"""
    payload = {"pieces": [piece.to_dict() for piece in pieces]}
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)

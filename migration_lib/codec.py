"""确定性规范化编码。

所有需要签名/MAC 的载荷都先经过 :func:`canonical_bytes`：

* dataclass 按字段名展开；
* ``set``/``frozenset`` 排序为列表（本库中的集合元素均为字符串）；
* ``Enum`` 取其值；
* 映射键排序、紧凑分隔、``ensure_ascii=False``。

这样同一逻辑载荷在任何构造顺序下都产生同一字节串，MAC 与链式摘要才可复现。
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from enum import Enum
from typing import Any


def jsonable(obj: Any) -> Any:
    """把库内领域对象转换为可被 :mod:`json` 序列化的普通结构。"""
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {f.name: jsonable(getattr(obj, f.name))
                for f in dataclasses.fields(obj)}
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, (set, frozenset, tuple)):
        # 用途/证明 id 等集合元素都是字符串，排序保证确定性。
        return sorted(jsonable(item) for item in obj)
    if isinstance(obj, dict):
        return {str(k): jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [jsonable(item) for item in obj]
    if isinstance(obj, bytes):
        return obj.hex()
    return obj


def canonical_json(obj: Any) -> str:
    """返回规范化 JSON 字符串。"""
    return json.dumps(
        jsonable(obj),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def canonical_bytes(obj: Any) -> bytes:
    """返回规范化 JSON 的 UTF-8 字节，作为 MAC/摘要输入。"""
    return canonical_json(obj).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def digest_jsonable(obj: Any) -> str:
    """对任意可规范化对象计算 SHA-256 十六进制摘要。"""
    return sha256_hex(canonical_bytes(obj))

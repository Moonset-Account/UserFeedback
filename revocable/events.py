"""入库事件与授权事件（不可变值对象）。

样本号 ``sample_id`` 全局唯一；同一 ``sample_id`` 的每次入库带一个
``version``，新版本取代旧版本。授权事件只携带样本号、版本与动作，
撤回晚到时由存储层比对当前生效版本，避免误删新版本。
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Sequence

GRANT = "grant"
REVOKE = "revoke"
AUTH_ACTIONS = frozenset({GRANT, REVOKE})


def _version_key(version: object) -> object:
    """版本比较键：支持可比较标量；字符串按原值比较。"""
    if isinstance(version, (int, str, tuple)):
        return version
    raise TypeError(
        f"version 只支持 int / str / tuple，收到 {type(version).__name__}"
    )


def encode_number(value: object) -> object:
    """Fraction 编码为字符串，int 原样，供 JSON 日志使用。"""
    if isinstance(value, Fraction):
        return f"frac:{value.numerator}/{value.denominator}"
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("事件数值只支持 int 或 Fraction")
    return value


def decode_number(value: object) -> Fraction | int:
    if isinstance(value, str) and value.startswith("frac:"):
        numerator, denominator = value[len("frac:"):].split("/")
        return Fraction(int(numerator), int(denominator))
    if isinstance(value, int):
        return value
    raise TypeError(f"无法解码的数值: {value!r}")


@dataclass(frozen=True)
class IngestEvent:
    """带版本的特征/响应入库事件。

    features 为定长序列，元素为 int/Fraction 或 None（None 表示该列缺失）；
    windows 为该样本归入的模型窗口集合。
    """

    sample_id: str
    person_id: str
    version: object
    features: tuple[object, ...]
    response: int | Fraction
    windows: tuple[str, ...]
    seq: int

    def to_dict(self) -> dict:
        return {
            "kind": "ingest",
            "seq": self.seq,
            "sample_id": self.sample_id,
            "person_id": self.person_id,
            "version": self.version,
            "features": [
                None if x is None else encode_number(x) for x in self.features
            ],
            "response": encode_number(self.response),
            "windows": list(self.windows),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "IngestEvent":
        if data["kind"] != "ingest":
            raise ValueError("不是 ingest 事件")
        features = tuple(
            None if x is None else decode_number(x) for x in data["features"]
        )
        return cls(
            sample_id=data["sample_id"],
            person_id=data["person_id"],
            version=data["version"],
            features=features,
            response=decode_number(data["response"]),
            windows=tuple(data["windows"]),
            seq=int(data["seq"]),
        )


@dataclass(frozen=True)
class AuthorizationEvent:
    """授权（grant）或撤回（revoke）事件，幂等可重放。"""

    sample_id: str
    version: object
    action: str
    seq: int

    def __post_init__(self) -> None:
        if self.action not in AUTH_ACTIONS:
            raise ValueError(f"未知授权动作: {self.action!r}")

    def to_dict(self) -> dict:
        return {
            "kind": "auth",
            "seq": self.seq,
            "sample_id": self.sample_id,
            "version": self.version,
            "action": self.action,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "AuthorizationEvent":
        if data["kind"] != "auth":
            raise ValueError("不是 auth 事件")
        return cls(
            sample_id=data["sample_id"],
            version=data["version"],
            action=data["action"],
            seq=int(data["seq"]),
        )


Event = IngestEvent | AuthorizationEvent


def event_from_dict(data: dict) -> Event:
    kind = data.get("kind")
    if kind == "ingest":
        return IngestEvent.from_dict(data)
    if kind == "auth":
        return AuthorizationEvent.from_dict(data)
    raise ValueError(f"未知事件类型: {kind!r}")


def validate_features(features: Sequence[object]) -> tuple[object, ...]:
    if not isinstance(features, Sequence) or len(features) == 0:
        raise ValueError("features 必须是非空定长序列")
    normalized = tuple(
        None if x is None else _check_number(x) for x in features
    )
    return normalized


def _check_number(x: object) -> int | Fraction:
    if isinstance(x, bool):
        return int(x)
    if isinstance(x, (int, Fraction)):
        return x
    raise TypeError(f"特征元素只支持 int/Fraction/None，收到 {type(x).__name__}")

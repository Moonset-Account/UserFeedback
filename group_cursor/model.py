"""Plain data model for the master table and its two one-to-many child tables."""

from dataclasses import dataclass
from typing import Any, Optional


@dataclass(frozen=True)
class MasterRow:
    pk: int
    key: str
    a: Optional[int]
    b: Optional[int]
    payload: Any = None


@dataclass(frozen=True)
class GroupA:
    master_pk: int
    pk: int
    owner: str
    score: int
    payload: Any = None


@dataclass(frozen=True)
class GroupB:
    master_pk: int
    pk: int
    label: str
    rank: int
    payload: Any = None

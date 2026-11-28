"""离线复核库测试的公共构造工具。

所有数据均为本地合成，不读取任何外部输入。
所有摘要锚点统一使用 ``d-<名称>`` 形式，便于跨对象绑定。
"""

from __future__ import annotations

from typing import Iterable, Optional

from terminal_audit_review.models import (
    HeadSignature,
    MaintenanceRecord,
    ReviewInput,
    TailSignature,
)

COUNTER_MAX = 9


def _digest(name: str) -> str:
    return name if name.startswith("d-") else f"d-{name}"


def tail(
    disk: str,
    seq: int,
    counter: int,
    digest: str,
    prev: Optional[str] = None,
    collections: Iterable[str] = (),
) -> TailSignature:
    return TailSignature(
        disk_id=disk,
        partition_seq=seq,
        counter=counter,
        digest=_digest(digest),
        prev_digest=None if prev is None else _digest(prev),
        collection_ids=tuple(collections),
    )


def head(
    new_disk: str,
    old_disk: str,
    old_digest: str,
    event: str,
    counter: int = 0,
    new_digest: Optional[str] = None,
    collections: Iterable[str] = (),
) -> HeadSignature:
    anchor = new_digest if new_digest is not None else f"head-{new_disk}"
    return HeadSignature(
        new_disk_id=new_disk,
        counter=counter,
        anchor_digest=_digest(anchor),
        old_tail_digest=_digest(old_digest),
        old_disk_id=old_disk,
        maintenance_event_id=event,
        collection_ids=tuple(collections),
    )


def maintenance(
    event: str,
    old_disk: str,
    new_disk: str,
    old_digest: str,
    new_head: HeadSignature,
    signer_a: str = "alice",
    signer_b: str = "bob",
    retroactive: bool = False,
) -> MaintenanceRecord:
    return MaintenanceRecord(
        event_id=event,
        old_disk_id=old_disk,
        new_disk_id=new_disk,
        old_tail_digest=_digest(old_digest),
        new_head_digest=new_head.anchor_digest,
        signer_a=signer_a,
        signer_b=signer_b,
        retroactive=retroactive,
    )


def make_input(
    tails: Iterable[TailSignature] = (),
    heads: Iterable[HeadSignature] = (),
    records: Iterable[MaintenanceRecord] = (),
    counter_max: int = COUNTER_MAX,
) -> ReviewInput:
    return ReviewInput(
        tails=tuple(tails),
        heads=tuple(heads),
        maintenance_records=tuple(records),
        counter_max=counter_max,
    )


def gap_map(result) -> dict:
    """以 (前驱 id, 后继 id) 为键返回 Gap 字典。"""

    return {(g.predecessor_id, g.successor_id): g for g in result.gaps}


def find_gap(result, predecessor_digest: str, successor_id: str):
    """按前驱尾签摘要片段与后继 id 片段定位唯一缺口。"""

    matches = [
        g
        for g in result.gaps
        if predecessor_digest in g.predecessor_id and successor_id in g.successor_id
    ]
    assert len(matches) == 1, f"期望唯一边，实际 {len(matches)} 条"
    return matches[0]

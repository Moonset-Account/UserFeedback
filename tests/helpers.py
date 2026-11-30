"""测试共用构造工具：以原始字典方式拼装变更单，走完整 parse_plan 链路。"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple


def make_plan(
    zones: Sequence[str],
    edges: Iterable[Tuple[str, str]],
    constraints: Iterable[Tuple[str, str, str, str]],
    batches: Sequence[Mapping[str, Any]],
) -> Dict[str, Any]:
    """构造变更单字典。

    constraints 元素为 ``(id, kind, src, dst)``；batches 直接透传原始批次结构。
    """

    return {
        "zones": list(zones),
        "edges": [list(edge) for edge in edges],
        "constraints": [
            {"id": cid, "kind": kind, "src": src, "dst": dst}
            for cid, kind, src, dst in constraints
        ],
        "change_order": {"batches": list(batches)},
    }


def batch(
    bid: str,
    steps: Sequence[Mapping[str, Any]],
    requires: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {"id": bid, "steps": list(steps)}
    if requires:
        payload["requires"] = list(requires)
    return payload


def step(
    sid: str,
    action: str,
    src: str,
    dst: str,
    requires: Optional[Iterable[str]] = None,
    rollback: Optional[Iterable[str]] = None,
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {"id": sid, "action": action, "src": src, "dst": dst}
    if requires:
        payload["requires"] = list(requires)
    if rollback:
        payload["rollback"] = list(rollback)
    return payload


def constraint_ids(result) -> List[str]:
    anomaly = result.anomaly
    if anomaly is None:
        return []
    return [c.cid for c in anomaly.violations]


def scenario_statuses(result) -> Dict[str, str]:
    return {s.scenario: s.status for s in result.scenarios}

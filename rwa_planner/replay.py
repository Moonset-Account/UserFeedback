"""独立回放校验。

给定网络、原始申请与一份逐跳波长方案（例如 plan 的输出），独立检查全部
约束：候选路径合法、逐段波长未被已有专线或其他新线路占用、普通中继沿用
入波长、转换对在清单内、整站转换槽不超限。不依赖求解器内部状态。
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Dict, Iterable, Mapping, Tuple, Union

from .model import Lightpath, Network, Request

AssignmentValue = Union[Lightpath, Tuple[Tuple[str, ...], Tuple[int, ...]]]


@dataclass(frozen=True)
class ReplayReport:
    ok: bool
    violations: Tuple[str, ...]
    total_priority: int  # 无违规线路的优先权之和
    total_slots: int
    slot_usage: Mapping[str, int]


def replay(
    network: Network,
    requests: Iterable[Request],
    assignment: Mapping[str, AssignmentValue],
) -> ReplayReport:
    """回放校验一份逐跳波长方案，返回报告；ok=True 表示完全可行。"""
    reqs = {r.rid: r for r in requests}
    violations = []
    used: set = set()
    node_used: Dict[str, int] = defaultdict(int)
    total_priority = 0

    for rid, value in assignment.items():
        lp = value if isinstance(value, Lightpath) else Lightpath(*value)
        req = reqs.get(rid)
        if req is None:
            violations.append(f"{rid}: 不存在的申请")
            continue
        before = len(violations)

        if lp.path not in {tuple(p) for p in req.paths}:
            violations.append(f"{rid}: 路径 {lp.path} 不在候选集中")
        if len(lp.wavelengths) != len(lp.hops):
            violations.append(
                f"{rid}: 波长数 {len(lp.wavelengths)} 与跳数 {len(lp.hops)} 不一致"
            )
        else:
            for (u, v), w in zip(lp.hops, lp.wavelengths):
                if (u, v) not in network.links:
                    violations.append(f"{rid}: 经过未知光纤段 {u}->{v}")
                    continue
                if w not in network.wavelengths:
                    violations.append(f"{rid}: 使用未知波长 {w!r}")
                    continue
                if (u, v, w) in network.occupied:
                    violations.append(f"{rid}: 与已有专线冲突 {u}->{v} 波长 {w}")
                if (u, v, w) in used:
                    violations.append(f"{rid}: 与其他新线路冲突 {u}->{v} 波长 {w}")
                used.add((u, v, w))
            for i in range(1, len(lp.path) - 1):
                w_in, w_out = lp.wavelengths[i - 1], lp.wavelengths[i]
                if w_in == w_out:
                    continue  # 普通中继沿用入波长
                node = lp.path[i]
                conv = network.converters.get(node)
                if conv is None:
                    violations.append(
                        f"{rid}: 节点 {node} 无转换器，不能转换 {w_in}->{w_out}"
                    )
                elif (w_in, w_out) not in conv.pairs:
                    violations.append(
                        f"{rid}: 节点 {node} 不支持有向转换 {w_in}->{w_out}"
                    )
                else:
                    node_used[node] += 1

        if len(violations) == before:
            total_priority += req.priority

    for node, count in node_used.items():
        conv = network.converters.get(node)
        if conv is not None and conv.used_slots + count > conv.slots:
            violations.append(
                f"节点 {node}: 转换槽超限 "
                f"{conv.used_slots}+{count}>{conv.slots}"
            )

    return ReplayReport(
        ok=not violations,
        violations=tuple(violations),
        total_priority=total_priority,
        total_slots=sum(node_used.values()),
        slot_usage=dict(node_used),
    )

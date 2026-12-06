"""封装规划库的数据模型。

题面语义（本库采用的精确定义）：

* 每台终端有一个整数编号 ``id``，并登记它支持的一个或多个封装版本。
* 每个 :class:`VersionSpec` 给出：

  - ``header_len``：固定头长度（字节）；
  - ``slot_cost``：每个接收者槽位的字节成本（每个接收者占一个槽位）；
  - ``tiers``：可用的密文总长档（字节，正整数，内部会排序去重）；
  - ``max_slots``：该版本一个包最多容纳的接收者（槽位）数。

* 一个包含 ``k`` 个接收者、使用版本 ``v`` 的包，其未补齐长度为
  ``header_len + slot_cost * k``；实际发送字节数为 ``tiers`` 中
  ``>=`` 该长度的最短档（“补齐到可容纳它的最短许可档”）。
  若 ``k > max_slots`` 或没有任何档能容纳，则该版本不能承载此包。
* 冲突对中的两台终端不能进入同一个包；每台终端恰好分配到一个包。
* 班组规模不超过 :data:`MAX_TERMINALS`（16）。
* 优化目标的排序键为
  ``(实际总字节, 包数, 编号序 canonical assignment)``，
  并受 ``包数 <= max_packets`` 的硬约束。

编号序并列规则（默认 ``tie_break="assignment"``）：

把终端按编号升序排列；把方案中的包按“包内最小编号”升序规范排序，
包内成员也按编号升序。于是每台终端对应一个包序号（从 0 开始，
按包的最小编号出现顺序编号），得到一个受限增长序列
``a = (a_0, ..., a_{n-1})``（第 i 小编号终端所在的规范包号）。
总字节与包数都相同时，选择 ``a`` 字典序最小的方案。

另提供 ``tie_break="blocks"``： tertiary 键改为规范包成员元组序列
``((最小编号包的成员升序元组), ...)`` 的字典序，即直接比较按编号
排序后的分包结构。两种规则在多数情况下一致，在“跳过小编号与中间
编号组队”的情形下可能不同；README 中有对比例子。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

MAX_TERMINALS = 16


class PlannerError(Exception):
    """规划库所有异常的基类。"""


class ProblemValidationError(PlannerError):
    """输入数据不满足题面约束（未知版本、重复编号、超过 16 台等）。"""


class InfeasiblePlanError(PlannerError):
    """在给定包数上限内无法安排全部终端；``diagnosis`` 给出解释。"""

    def __init__(self, diagnosis: "Diagnosis"):
        self.diagnosis = diagnosis
        super().__init__(diagnosis.message)


@dataclass(frozen=True)
class VersionSpec:
    """一个封装版本的固定参数。"""

    id: str
    header_len: int
    slot_cost: int
    tiers: Sequence[int]
    max_slots: int

    def required_length(self, recipients: int) -> int:
        """``header_len + slot_cost * recipients``。"""
        return self.header_len + self.slot_cost * recipients

    def fitted_tier(self, recipients: int) -> int | None:
        """返回容纳 ``recipients`` 个接收者的最短许可档字节数。

        超出最大槽数或所有档都过短时返回 ``None``。
        """
        if recipients <= 0 or recipients > self.max_slots:
            return None
        need = self.required_length(recipients)
        fitted: int | None = None
        for tier in self.tiers:
            if tier >= need and (fitted is None or tier < fitted):
                fitted = tier
        return fitted

    def packet_bytes(self, recipients: int) -> int | None:
        """:meth:`fitted_tier` 的别名：该包实际发送字节数。"""
        return self.fitted_tier(recipients)


@dataclass(frozen=True)
class TerminalSpec:
    """一台值班终端：编号与其支持的封装版本 id 列表。"""

    id: int
    supported_versions: Sequence[str]


@dataclass(frozen=True)
class BroadcastProblem:
    """一次广播规划的完整输入。

    ``terminals`` 可传 :class:`TerminalSpec`，也可传
    ``(终端编号, [版本 id, ...])`` 二元组。
    ``versions`` 为 ``版本 id -> VersionSpec``（或等价 dict）。
    ``conflict_pairs`` 为不能同包的终端编号对列表。
    ``max_packets`` 为包数上限；``None`` 表示不设上限（等价于至多 n 包）。
    ``tie_break`` 取 ``"assignment"``（默认，编号序分配序列字典序）
    或 ``"blocks"``（规范分包结构字典序）。
    """

    terminals: Sequence[Any]
    versions: Mapping[str, Any]
    conflict_pairs: Sequence[tuple[int, int]] = ()
    max_packets: int | None = None
    tie_break: str = "assignment"

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "BroadcastProblem":
        """从 JSON 风格的纯数据构造问题。

        例::

            {
              "terminals": [{"id": 1, "supported_versions": ["v1"]},
                            [2, ["v1"]]],
              "versions": {"v1": {"header_len": 16, "slot_cost": 32,
                                  "tiers": [128, 256], "max_slots": 8}},
              "conflict_pairs": [[1, 2]],
              "max_packets": 3,
              "tie_break": "assignment"
            }
        """
        terminals: list[Any] = []
        for term in data.get("terminals", []):
            if isinstance(term, TerminalSpec):
                terminals.append(term)
            elif isinstance(term, Mapping):
                terminals.append(
                    TerminalSpec(
                        id=term["id"],
                        supported_versions=list(term["supported_versions"]),
                    )
                )
            else:
                terminals.append(term)
        versions: dict[str, Any] = {}
        for vid, vspec in data.get("versions", {}).items():
            if isinstance(vspec, VersionSpec):
                versions[vid] = vspec
            elif isinstance(vspec, Mapping):
                versions[vid] = VersionSpec(
                    id=vid,
                    header_len=vspec["header_len"],
                    slot_cost=vspec["slot_cost"],
                    tiers=list(vspec["tiers"]),
                    max_slots=vspec["max_slots"],
                )
            else:
                versions[vid] = vspec
        return cls(
            terminals=terminals,
            versions=versions,
            conflict_pairs=[tuple(p) for p in data.get("conflict_pairs", ())],
            max_packets=data.get("max_packets"),
            tie_break=data.get("tie_break", "assignment"),
        )


@dataclass(frozen=True)
class Packet:
    """方案中的一个包。"""

    version: str
    members: tuple[int, ...]
    recipient_count: int
    header_len: int
    slot_cost: int
    raw_length: int
    wire_bytes: int
    tier: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "members": list(self.members),
            "recipient_count": self.recipient_count,
            "header_len": self.header_len,
            "slot_cost": self.slot_cost,
            "raw_length": self.raw_length,
            "tier": self.tier,
            "wire_bytes": self.wire_bytes,
        }


@dataclass(frozen=True)
class Plan:
    """最优（或当前）分配方案。

    ``packets`` 已按规范顺序排列：包内成员编号升序，包按最小编号升序。
    ``canonical_assignment[i]`` 是第 i 小编号终端所在规范包的序号。
    """

    packets: tuple[Packet, ...]
    total_bytes: int
    packet_count: int
    canonical_assignment: tuple[int, ...]
    tie_break: str = "assignment"

    def to_dict(self) -> dict[str, Any]:
        return {
            "total_bytes": self.total_bytes,
            "packet_count": self.packet_count,
            "tie_break": self.tie_break,
            "canonical_assignment": list(self.canonical_assignment),
            "packets": [p.to_dict() for p in self.packets],
        }


@dataclass(frozen=True)
class Diagnosis:
    """不可安排（或当前可行性）的解释。

    ``code`` 取值：

    * ``"feasible"``：在上限内可以安排（``diagnose`` 专用）；
    * ``"no_singleton"``：存在连单独收包都不可行的终端；
    * ``"packet_limit_exceeded"``：所有终端单独都可收，但最少包数超过上限。

    对 ``packet_limit_exceeded``：

    * ``obstruction_group`` 是按“规模最小、编号元组字典序最小”找到的
      最小不可安排终端组 G，且 ``obstruction_required_packets`` 为
      该组所需的最少包数（恰为 ``packet_limit + 1``）；
    * ``witness_partition`` 是 G 的一个最少包见证分组；
    * ``forced_separation_clique`` 是“两两不能同包”关系上的最大团
      （冲突对或无共同可用版本），若其大小超过上限则是最直观的互斥组；
    * ``forced_separation_reasons`` 给出该团内每对终端不能同包的原因。
    """

    code: str
    feasible: bool
    message: str
    packet_limit: int | None = None
    minimum_packets: int | None = None
    obstruction_group: tuple[int, ...] | None = None
    obstruction_required_packets: int | None = None
    conflict_pairs_within: tuple[tuple[int, int], ...] = ()
    forced_separation_clique: tuple[int, ...] | None = None
    forced_separation_reasons: tuple[dict[str, Any], ...] = ()
    witness_partition: tuple[tuple[int, ...], ...] | None = None
    unreachable_terminals: tuple[int, ...] = ()
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "feasible": self.feasible,
            "message": self.message,
            "packet_limit": self.packet_limit,
            "minimum_packets": self.minimum_packets,
            "obstruction_group": list(self.obstruction_group or ()),
            "obstruction_required_packets": self.obstruction_required_packets,
            "conflict_pairs_within": [list(p) for p in self.conflict_pairs_within],
            "forced_separation_clique": list(self.forced_separation_clique or ()),
            "forced_separation_reasons": list(self.forced_separation_reasons),
            "witness_partition": [list(p) for p in self.witness_partition or ()],
            "unreachable_terminals": list(self.unreachable_terminals),
            "details": self.details,
        }


@dataclass(frozen=True)
class PlanningResult:
    """:func:`solve` 的非异常返回：成功时带 ``plan``，失败时带 ``diagnosis``。"""

    ok: bool
    plan: Plan | None = None
    diagnosis: Diagnosis | None = None

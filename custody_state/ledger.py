"""保全状态账本：嵌套袋开封许可、封条更换与见证片出入登记。

设计要点（对应题面规则）：

1. 许可按“授权对象 × 袋层”独立计数。开外袋只消耗外袋那一层的许可，
   不会顺带消耗内袋的开封许可；内外袋分别授权、分别计次。
2. 封条与许可相互独立。封条更换回执只改变对应袋层的封条状态，
   不增加、不重置、不撤销任何许可次数；换封条不需要开封许可。
3. 见证片可独立抽取。临时取出时登记它实际经过的每一个袋层，
   归袋时逐袋重新加封并逐张回执，每张回执只作用于对应一层。
4. 许可撤销不可复活。已撤销许可之后再出现的迟到重复回执（或任何
   其他操作）都不会改变其状态；重复回执按编号幂等忽略。
"""

from __future__ import annotations

import copy
from typing import Optional

from .model import (
    BagNode,
    Grant,
    InvalidLineageError,
    LogEntry,
    Node,
    OperationError,
    ReceiptRecord,
    WitnessSlideNode,
)


class CustodyLedger:
    """接受谱系、授权、签认与回执，维护各袋层保全状态的账本。"""

    # ------------------------------------------------------------------
    # 构造与谱系
    # ------------------------------------------------------------------
    def __init__(self, lineage: list[dict], registered_persons: Optional[list[str]] = None):
        self._nodes: dict[str, Node] = {}
        self._children: dict[str, list[str]] = {}
        self._grants: dict[str, Grant] = {}
        self._grants_by_subject_node: dict[tuple[str, str], list[str]] = {}
        self._persons: set[str] = set(registered_persons or [])
        self._receipts: dict[str, ReceiptRecord] = {}
        self._log: list[LogEntry] = []
        self._sequence = 0
        self._build_lineage(lineage)

    @classmethod
    def from_spec(cls, spec: dict) -> "CustodyLedger":
        """从字典规格构造账本（便于用合成数据驱动）。

        spec 字段：``lineage`` 必填；``persons``、``grants`` 可选。
        """
        ledger = cls(spec["lineage"], spec.get("persons", []))
        for g in spec.get("grants", []):
            ledger.grant(
                grant_id=g["grant_id"],
                subject=g["subject"],
                node_id=g["node_id"],
                limit=g["limit"],
            )
        return ledger

    def _build_lineage(self, lineage: list[dict]) -> None:
        if not isinstance(lineage, list) or not lineage:
            raise InvalidLineageError("lineage 必须是非空列表")

        raw: list[dict] = []
        for item in lineage:
            if not isinstance(item, dict) or "node_id" not in item:
                raise InvalidLineageError("谱系节点必须是含 node_id 的字典")
            node_id = item["node_id"]
            if not isinstance(node_id, str) or not node_id:
                raise InvalidLineageError("node_id 必须是非空字符串")
            if node_id in self._nodes:
                raise InvalidLineageError(f"节点编号重复: {node_id}")
            kind = item.get("kind", "bag")
            if kind not in ("bag", "witness_slide"):
                raise InvalidLineageError(f"未知节点类型 {kind!r}（节点 {node_id}）")
            raw.append({"node_id": node_id, "parent_id": item.get("parent_id"), "kind": kind})

        roots = [r for r in raw if r["parent_id"] is None]
        if len(roots) != 1:
            raise InvalidLineageError("谱系必须恰好有一个根节点")

        by_id = {r["node_id"]: r for r in raw}
        for r in raw:
            parent_id = r["parent_id"]
            if parent_id is not None:
                if parent_id not in by_id:
                    raise InvalidLineageError(
                        f"节点 {r['node_id']} 的父节点 {parent_id} 不存在"
                    )
                if by_id[parent_id]["kind"] != "bag":
                    raise InvalidLineageError(
                        f"节点 {r['node_id']} 的父节点 {parent_id} 不是袋层，无法嵌套"
                    )

        # 环检测：沿父链上溯，不应遇到重复节点。
        for r in raw:
            seen: set[str] = set()
            cur = r
            while cur["parent_id"] is not None:
                if cur["node_id"] in seen:
                    raise InvalidLineageError("谱系中存在环")
                seen.add(cur["node_id"])
                cur = by_id[cur["parent_id"]]

        for r in raw:
            node: Node
            if r["kind"] == "bag":
                node = BagNode(
                    node_id=r["node_id"],
                    parent_id=r["parent_id"],
                    current_seal=f"init:{r['node_id']}",
                    used_seal_ids=[f"init:{r['node_id']}"],
                )
            else:
                if r["parent_id"] is None:
                    raise InvalidLineageError("见证片必须嵌套在袋层内，不能作为根节点")
                node = WitnessSlideNode(node_id=r["node_id"], parent_id=r["parent_id"])
            self._nodes[r["node_id"]] = node
            self._children.setdefault(r["node_id"], [])
            self._children.setdefault(r["parent_id"], []).append(r["node_id"])

    # ------------------------------------------------------------------
    # 人员与授权
    # ------------------------------------------------------------------
    def register_person(self, subject: str) -> None:
        self._require_subject_id(subject)
        self._persons.add(subject)

    def grant(self, grant_id: str, subject: str, node_id: str, limit: int) -> dict:
        """登记一份“某对象对某袋层可开封 limit 次”的许可。"""
        self._require_id(grant_id, "grant_id")
        if grant_id in self._grants:
            raise OperationError(f"许可编号重复: {grant_id}")
        self._require_subject_id(subject)
        if subject not in self._persons:
            raise OperationError(f"授权对象未登记: {subject}")
        node = self._require_bag(node_id)
        if not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0:
            raise OperationError("授权次数必须是正整数")

        grant = Grant(grant_id=grant_id, subject=subject, node_id=node.node_id, limit=limit)
        self._grants[grant_id] = grant
        self._grants_by_subject_node.setdefault((subject, node.node_id), []).append(grant_id)
        return self._grant_dict(grant)

    def revoke_grant(self, grant_id: str) -> dict:
        """撤销许可。重复撤销是幂等空操作；撤销不会被任何迟到回执复活。"""
        grant = self._require_grant(grant_id)
        before = self.snapshot()
        already_revoked = grant.revoked
        grant.revoked = True
        after = self.snapshot()
        result = {
            "grant_id": grant_id,
            "revoked": True,
            "already_revoked": already_revoked,
            "status": grant.status,
        }
        self._record("revoke_grant", {"grant_id": grant_id}, result, before, after)
        return result

    # ------------------------------------------------------------------
    # 开封
    # ------------------------------------------------------------------
    def open_layer(self, node_id: str, subject: str, signoffs: list[str],
                   grant_id: Optional[str] = None) -> dict:
        """拆开某一袋层的当前封条，消耗该对象在该层的一次开封许可。

        要求：目标层当前处于加封状态；其全部祖先袋层都处于拆开状态；
        至少一名已登记在场人签认；该对象在该层有剩余有效许可。
        开外袋不触碰内袋许可，反之亦然——每层只消耗自己那一份。
        """
        before = self.snapshot()
        node = self._require_bag(node_id)
        self._require_subject_id(subject)
        if subject not in self._persons:
            raise OperationError(f"操作对象未登记: {subject}")
        self._validate_signoffs(signoffs)

        if not node.sealed:
            raise OperationError(f"袋层 {node_id} 当前未加封，无需开封（请先换封条）")

        closed_ancestors = [aid for aid in self._ancestor_bags(node_id) if self._bag(aid).sealed]
        if closed_ancestors:
            raise OperationError(
                f"袋层 {node_id} 的祖先袋层仍加封，须先拆开: {closed_ancestors}"
            )

        grant = self._resolve_grant(subject, node_id, grant_id)
        broken_seal = node.current_seal
        node.sealed = False
        node.current_seal = None
        node.last_broken_seal = broken_seal
        grant.used += 1

        result = {
            "node_id": node_id,
            "subject": subject,
            "grant_id": grant.grant_id,
            "broken_seal": broken_seal,
            "signoffs": list(signoffs),
            "used": grant.used,
            "limit": grant.limit,
            "remaining": grant.remaining,
            "grant_status": grant.status,
        }
        after = self.snapshot()
        self._record(
            "open_layer",
            {"node_id": node_id, "subject": subject, "signoffs": list(signoffs),
             "grant_id": grant_id},
            result, before, after,
        )
        return result

    # ------------------------------------------------------------------
    # 封条更换回执
    # ------------------------------------------------------------------
    def replace_seal(self, node_id: str, receipt_id: str, new_seal: str,
                     old_seal: Optional[str] = None,
                     signoffs: Optional[list[str]] = None) -> dict:
        """登记封条更换回执，只影响对应袋层的封条，不触碰任何许可。

        - 回执编号全局唯一，重复编号一律幂等忽略（哪怕它在许可撤销后
          才迟到，也不会让已撤销许可复活）。
        - 目标层必须处于拆开未加封状态；``old_seal`` 给出时必须与被
          破坏的封条一致，否则视为迟到/错配回执拒绝。
        - 新封条编号不得与任何既往封条编号重复。
        """
        before = self.snapshot()

        if receipt_id in self._receipts:
            existing = self._receipts[receipt_id]
            result = {
                "receipt_id": receipt_id,
                "duplicate": True,
                "node_id": existing.node_id,
                "new_seal": existing.new_seal,
            }
            after = self.snapshot()
            self._record(
                "replace_seal",
                {"node_id": node_id, "receipt_id": receipt_id, "new_seal": new_seal,
                 "old_seal": old_seal},
                result, before, after,
            )
            return result

        self._require_id(receipt_id, "receipt_id")
        self._require_id(new_seal, "new_seal")
        node = self._require_bag(node_id)
        if signoffs is not None:
            self._validate_signoffs(signoffs)
        if node.sealed:
            raise OperationError(f"袋层 {node_id} 仍加封，不能更换封条")
        if old_seal is not None and old_seal != node.last_broken_seal:
            raise OperationError(
                f"回执旧封条 {old_seal!r} 与 {node_id} 实际破坏的封条 "
                f"{node.last_broken_seal!r} 不一致（迟到或错配回执）"
            )
        if new_seal in node.used_seal_ids:
            raise OperationError(f"封条编号 {new_seal!r} 已在 {node_id} 使用过，禁止复用")
        if any(new_seal in n.used_seal_ids for n in self._nodes.values() if isinstance(n, BagNode)):
            raise OperationError(f"封条编号 {new_seal!r} 已被其他袋层使用，禁止复用")

        old = node.last_broken_seal
        node.current_seal = new_seal
        node.sealed = True
        node.last_broken_seal = old
        node.used_seal_ids.append(new_seal)
        record = ReceiptRecord(
            receipt_id=receipt_id, node_id=node_id, old_seal=old, new_seal=new_seal
        )
        self._receipts[receipt_id] = record

        result = {
            "receipt_id": receipt_id,
            "duplicate": False,
            "node_id": node_id,
            "old_seal": old,
            "new_seal": new_seal,
        }
        after = self.snapshot()
        self._record(
            "replace_seal",
            {"node_id": node_id, "receipt_id": receipt_id, "new_seal": new_seal,
             "old_seal": old_seal, "signoffs": list(signoffs) if signoffs else []},
            result, before, after,
        )
        return result

    # ------------------------------------------------------------------
    # 见证片临时取出与归袋
    # ------------------------------------------------------------------
    def remove_witness_slide(self, slide_id: str, subject: str,
                             signoffs: list[str]) -> dict:
        """临时取出见证片，登记它实际经过的袋层（父袋到根的完整路径）。

        路径上所有袋层必须都已拆开；取出动作本身不额外消耗许可，
        许可消耗发生在逐层开封时。
        """
        before = self.snapshot()
        slide = self._require_slide(slide_id)
        self._require_subject_id(subject)
        if subject not in self._persons:
            raise OperationError(f"操作对象未登记: {subject}")
        self._validate_signoffs(signoffs)
        if not slide.in_place:
            raise OperationError(f"见证片 {slide_id} 已在袋外，不能重复取出")

        path = self._ancestor_bags(slide_id)
        closed = [aid for aid in path if self._bag(aid).sealed]
        if closed:
            raise OperationError(
                f"取出见证片 {slide_id} 前路径上仍有袋层加封: {closed}"
            )

        slide.in_place = False
        result = {
            "node_id": slide_id,
            "subject": subject,
            "operation": "remove",
            "traversed_layers": list(path),
            "signoffs": list(signoffs),
        }
        after = self.snapshot()
        self._record(
            "remove_witness_slide",
            {"slide_id": slide_id, "subject": subject, "signoffs": list(signoffs)},
            result, before, after,
        )
        return result

    def return_witness_slide(self, slide_id: str, subject: str, signoffs: list[str],
                             new_seals: dict[str, str],
                             receipt_ids: dict[str, str]) -> dict:
        """见证片归袋，逐层重新加封并逐张登记回执。

        ``new_seals`` / ``receipt_ids`` 以袋层编号为键，必须覆盖见证片
        经过的每一个袋层。每张回执只作用于它对应的那一层。
        """
        before = self.snapshot()
        slide = self._require_slide(slide_id)
        self._require_subject_id(subject)
        if subject not in self._persons:
            raise OperationError(f"操作对象未登记: {subject}")
        self._validate_signoffs(signoffs)
        if slide.in_place:
            raise OperationError(f"见证片 {slide_id} 已在袋内，无需归袋")

        path = self._ancestor_bags(slide_id)
        missing = [aid for aid in path if aid not in new_seals or aid not in receipt_ids]
        if missing:
            raise OperationError(f"归袋缺少以下袋层的封条/回执: {missing}")
        extra = sorted((set(new_seals) | set(receipt_ids)) - set(path))
        if extra:
            raise OperationError(f"归袋登记出现路径之外的袋层: {extra}")

        re_sealed: list[dict] = []
        # 由内向外（父袋先封，最后封根袋），与拆开顺序相反。
        for layer_id in reversed(path):
            node = self._bag(layer_id)
            if node.sealed:
                raise OperationError(f"袋层 {layer_id} 已加封，归袋加封顺序异常")
            receipt_id = receipt_ids[layer_id]
            new_seal = new_seals[layer_id]
            if receipt_id in self._receipts:
                raise OperationError(
                    f"回执 {receipt_id} 已存在，归袋不得复用回执编号"
                )
            if any(new_seal in n.used_seal_ids
                   for n in self._nodes.values() if isinstance(n, BagNode)):
                raise OperationError(f"封条编号 {new_seal!r} 已被使用，禁止复用")

            old = node.last_broken_seal
            node.current_seal = new_seal
            node.sealed = True
            node.used_seal_ids.append(new_seal)
            self._receipts[receipt_id] = ReceiptRecord(
                receipt_id=receipt_id, node_id=layer_id, old_seal=old, new_seal=new_seal
            )
            re_sealed.append(
                {"node_id": layer_id, "receipt_id": receipt_id,
                 "old_seal": old, "new_seal": new_seal}
            )

        slide.in_place = True
        result = {
            "node_id": slide_id,
            "subject": subject,
            "operation": "return",
            "traversed_layers": list(path),
            "re_sealed": re_sealed,
            "signoffs": list(signoffs),
        }
        after = self.snapshot()
        self._record(
            "return_witness_slide",
            {"slide_id": slide_id, "subject": subject, "signoffs": list(signoffs),
             "new_seals": dict(new_seals), "receipt_ids": dict(receipt_ids)},
            result, before, after,
        )
        return result

    # ------------------------------------------------------------------
    # 状态快照与许可解释
    # ------------------------------------------------------------------
    def snapshot(self) -> dict:
        """返回当前各层物理状态、许可已用次数与每对象的可打开判断。"""
        subjects = sorted(self._persons)
        nodes: dict[str, dict] = {}
        openable: dict[str, dict] = {}

        for node_id, node in self._nodes.items():
            entry: dict = {
                "node_id": node_id,
                "kind": node.kind,
                "parent_id": node.parent_id,
                "depth": len(self._ancestor_bags(node_id)),
            }
            if isinstance(node, BagNode):
                entry.update(
                    sealed=node.sealed,
                    current_seal=node.current_seal,
                    last_broken_seal=node.last_broken_seal,
                    used_seal_ids=list(node.used_seal_ids),
                    usage_by_subject=self._usage_by_subject(node_id),
                )
                openable[node_id] = {
                    s: self._openable_for(node_id, s) for s in subjects
                }
            else:
                entry.update(in_place=node.in_place)
            nodes[node_id] = entry

        return {
            "sequence": self._sequence,
            "nodes": nodes,
            "grants": {gid: self._grant_dict(g) for gid, g in self._grants.items()},
            "receipts": [
                {
                    "receipt_id": r.receipt_id,
                    "node_id": r.node_id,
                    "old_seal": r.old_seal,
                    "new_seal": r.new_seal,
                    "duplicate": r.duplicate,
                }
                for r in self._receipts.values()
            ],
            "openable": openable,
        }

    def explain_grant(self, grant_id: str) -> dict:
        """从操作记录解释一份许可是仍足够还是已经用尽/被撤销。

        依据审计日志中实际发生的 ``open_layer`` 记录逐条核对，而不是
        只看当前计数，从而能串联两次部分拆封分别消耗了哪一层、哪一次。
        """
        grant = self._require_grant(grant_id)
        consumptions: list[dict] = []
        for entry in self._log:
            if entry.operation != "open_layer":
                continue
            res = entry.result
            if res.get("grant_id") != grant_id:
                continue
            consumptions.append({
                "sequence": entry.sequence,
                "node_id": res["node_id"],
                "subject": res["subject"],
                "broken_seal": res["broken_seal"],
                "used_after_open": res["used"],
                "remaining_after_open": res["remaining"],
                "signoffs": list(res["signoffs"]),
            })

        counted = len(consumptions)
        if counted != grant.used:
            # 自检：日志与计数必须一致，不一致说明账本本身被破坏。
            raise OperationError(
                f"许可 {grant_id} 日志消耗 {counted} 次与已用计数 {grant.used} 不一致"
            )

        if grant.revoked:
            status, reason = "revoked", "许可已撤销，迟到回执或重复操作均不可使其复活"
        elif grant.used >= grant.limit:
            status, reason = (
                "exhausted",
                f"已用 {grant.used}/{grant.limit} 次，全部消耗均有 open_layer 记录可核对",
            )
        else:
            status, reason = (
                "sufficient",
                f"已用 {grant.used}/{grant.limit} 次，剩余 {grant.remaining} 次；"
                "其他袋层的开封与封条更换均不消耗本许可",
            )

        return {
            "grant_id": grant_id,
            "subject": grant.subject,
            "node_id": grant.node_id,
            "limit": grant.limit,
            "used": grant.used,
            "remaining": grant.remaining,
            "revoked": grant.revoked,
            "status": status,
            "sufficient": status == "sufficient",
            "counts_from_logs": counted,
            "consumptions": consumptions,
            "reason": reason,
        }

    def history(self) -> list[dict]:
        """返回完整审计记录（含每次操作前后快照）的深拷贝。"""
        return copy.deepcopy([
            {
                "sequence": e.sequence,
                "operation": e.operation,
                "args": copy.deepcopy(e.args),
                "result": copy.deepcopy(e.result),
                "before": copy.deepcopy(e.before),
                "after": copy.deepcopy(e.after),
            }
            for e in self._log
        ])

    # ------------------------------------------------------------------
    # 内部辅助
    # ------------------------------------------------------------------
    def _record(self, operation: str, args: dict, result: dict,
                before: dict, after: dict) -> None:
        self._sequence += 1
        after["sequence"] = self._sequence
        self._log.append(
            LogEntry(
                sequence=self._sequence,
                operation=operation,
                args=copy.deepcopy(args),
                result=copy.deepcopy(result),
                before=copy.deepcopy(before),
                after=copy.deepcopy(after),
            )
        )

    def _require_id(self, value: str, label: str) -> None:
        if not isinstance(value, str) or not value:
            raise OperationError(f"{label} 必须是非空字符串")

    def _require_subject_id(self, subject: str) -> None:
        if not isinstance(subject, str) or not subject:
            raise OperationError("人员标识必须是非空字符串")

    def _validate_signoffs(self, signoffs: list[str]) -> None:
        if not isinstance(signoffs, list) or not signoffs:
            raise OperationError("至少需要一名在场人签认")
        if any(not isinstance(s, str) or not s for s in signoffs):
            raise OperationError("签认人标识必须是非空字符串")
        if len(set(signoffs)) != len(signoffs):
            raise OperationError("同一次操作的签认人不得重复登记")
        unknown = [s for s in signoffs if s not in self._persons]
        if unknown:
            raise OperationError(f"签认人未登记: {unknown}")

    def _require_grant(self, grant_id: str) -> Grant:
        grant = self._grants.get(grant_id)
        if grant is None:
            raise OperationError(f"许可不存在: {grant_id}")
        return grant

    def _require_bag(self, node_id: str) -> BagNode:
        node = self._nodes.get(node_id)
        if node is None:
            raise OperationError(f"节点不存在: {node_id}")
        if not isinstance(node, BagNode):
            raise OperationError(f"节点 {node_id} 不是袋层")
        return node

    def _require_slide(self, node_id: str) -> WitnessSlideNode:
        node = self._nodes.get(node_id)
        if node is None:
            raise OperationError(f"节点不存在: {node_id}")
        if not isinstance(node, WitnessSlideNode):
            raise OperationError(f"节点 {node_id} 不是见证片")
        return node

    def _bag(self, node_id: str) -> BagNode:
        node = self._nodes[node_id]
        assert isinstance(node, BagNode)
        return node

    def _ancestor_bags(self, node_id: str) -> list[str]:
        """返回从根袋到目标节点父袋的袋层编号顺序（外→内）。"""
        path: list[str] = []
        cur = self._nodes[node_id].parent_id
        while cur is not None:
            path.append(cur)
            cur = self._nodes[cur].parent_id
        path.reverse()
        return path

    def _resolve_grant(self, subject: str, node_id: str,
                       grant_id: Optional[str]) -> Grant:
        if grant_id is not None:
            grant = self._require_grant(grant_id)
            if grant.subject != subject:
                raise OperationError(f"许可 {grant_id} 不属于 {subject}")
            if grant.node_id != node_id:
                raise OperationError(f"许可 {grant_id} 不适用于袋层 {node_id}")
        else:
            candidates = self._grants_by_subject_node.get((subject, node_id), [])
            valid = [gid for gid in candidates
                     if (g := self._grants[gid]).status == "active" and g.remaining > 0]
            if not valid:
                raise OperationError(f"{subject} 在袋层 {node_id} 没有剩余有效许可")
            grant_id = valid[0]
            grant = self._grants[grant_id]

        if grant.revoked:
            raise OperationError(f"许可 {grant_id} 已撤销，不能用于开封")
        if grant.remaining <= 0:
            raise OperationError(f"许可 {grant_id} 已用尽（{grant.used}/{grant.limit}）")
        return grant

    def _openable_for(self, node_id: str, subject: str) -> dict:
        """判断某对象当前能否打开某袋层，并给出阻断原因列表。"""
        node = self._bag(node_id)
        reasons: list[str] = []
        if not node.sealed:
            reasons.append("该袋层当前已拆开未加封")
        closed = [aid for aid in self._ancestor_bags(node_id) if self._bag(aid).sealed]
        if closed:
            reasons.append(f"祖先袋层仍加封: {closed}")

        candidates = self._grants_by_subject_node.get((subject, node_id), [])
        active = [gid for gid in candidates
                  if (g := self._grants[gid]).status == "active" and g.remaining > 0]
        revoked = [gid for gid in candidates if self._grants[gid].revoked]
        exhausted = [gid for gid in candidates
                     if not self._grants[gid].revoked and self._grants[gid].remaining == 0]
        if revoked:
            reasons.append(f"存在已撤销许可（不可复活）: {revoked}")
        if exhausted:
            reasons.append(f"存在已用尽许可: {exhausted}")
        if not candidates:
            reasons.append("该对象在此袋层没有任何许可")
        elif not active:
            reasons.append("该对象在此袋层没有剩余有效许可")

        return {
            "openable": node.sealed and not closed and bool(active),
            "reasons": reasons,
            "active_grants": list(active),
        }

    def _usage_by_subject(self, node_id: str) -> dict[str, int]:
        usage: dict[str, int] = {}
        for grant in self._grants.values():
            if grant.node_id == node_id and grant.used:
                usage[grant.subject] = usage.get(grant.subject, 0) + grant.used
        return usage

    def _grant_dict(self, grant: Grant) -> dict:
        return {
            "grant_id": grant.grant_id,
            "subject": grant.subject,
            "node_id": grant.node_id,
            "limit": grant.limit,
            "used": grant.used,
            "remaining": grant.remaining,
            "revoked": grant.revoked,
            "status": grant.status,
        }

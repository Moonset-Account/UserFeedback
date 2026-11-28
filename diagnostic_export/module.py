"""诊断包导出模块核心实现。

隐私模型
--------
* 内部标识（设备序列号、板件号、原厂批次号）永不外发。
* 每个**外发许可范围**（license scope）独立分配随机代号：
  同一设备 / 板件 / 批次在不同售后第三方眼中代号互不相同。
* 代号一旦随外发通知第三方即被冻结：后续分批外发必须复用同一代号。
* 换板前后板件代号独立计算（按板件实体分配，与设备代号无推导关系）。
* 更正误绑时同步修正内部映射与各许可范围内"先前可见"的关联，
  并以修订（amendment）形式随下一次外发通知第三方。
* 更正若会把两个**已经外发**的代号合并为一个实体，则挂起，
  等待明确裁决（adjudication）后才生效。
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional, Sequence, Set, Tuple

from .events import (
    BatchReference,
    BoardRegistration,
    BoardReplacement,
    Nameplate,
    parse_event,
)

# ---------------------------------------------------------------------------
# 常量与数据结构
# ---------------------------------------------------------------------------

_PREFIX_DEVICE = "DV-"
_PREFIX_BOARD = "BD-"
_PREFIX_BATCH = "BT-"
_PREFIX_RECORD = "RC-"

#: 外发载荷中允许出现的非标识字段（其余字段一律剥离，防止内部标识泄漏）
_PAYLOAD_WHITELIST = {"model", "oem", "description"}


class CorrectionStatus(str, Enum):
    APPLIED = "applied"
    PENDING_ADJUDICATION = "pending_adjudication"
    REJECTED = "rejected"


@dataclass
class CorrectionResult:
    correction_id: str
    status: CorrectionStatus
    detail: str = ""


@dataclass
class _Device:
    device: str
    serial: str = ""
    model: str = ""
    batch: Optional[str] = None


@dataclass
class _Board:
    board: str
    device: Optional[str] = None
    batch: Optional[str] = None
    alias_of: Optional[str] = None  # 合并后指向主板件


@dataclass
class _Record:
    record_id: str
    kind: str
    device: Optional[str]
    boards: Tuple[str, ...]
    batch: Optional[str]
    payload: dict


@dataclass
class _License:
    license_id: str
    licensee: str
    allowed_batches: frozenset
    device_codes: Dict[str, str] = field(default_factory=dict)
    board_codes: Dict[str, str] = field(default_factory=dict)
    batch_codes: Dict[str, str] = field(default_factory=dict)
    record_handles: Dict[str, str] = field(default_factory=dict)
    used_codes: Set[str] = field(default_factory=set)
    shipped: Set[str] = field(default_factory=set)  # 已外发的内部记录 id
    ledger: List[dict] = field(default_factory=list)  # 第三方当前可见状态
    pending_amendments: List[dict] = field(default_factory=list)


# ---------------------------------------------------------------------------
# 导出模块
# ---------------------------------------------------------------------------


class DiagnosticExportModule:
    """诊断包导出模块。

    参数
    ----
    seed:
        可选随机种子。生产环境不传（使用系统熵源）；测试传入以获得
        可复现的代号序列。代号本身始终是随机编号，不含内部标识。
    """

    def __init__(self, seed: Optional[int] = None):
        self._rng = random.Random(seed) if seed is not None else random.SystemRandom()
        self._devices: Dict[str, _Device] = {}
        self._boards: Dict[str, _Board] = {}
        self._batches: Dict[str, dict] = {}
        self._records: List[_Record] = []
        self._licenses: Dict[str, _License] = {}
        self._corrections: Dict[str, dict] = {}
        self._seq = 0

    # ------------------------------------------------------------------
    # 事件接入
    # ------------------------------------------------------------------

    def ingest(self, event) -> str:
        """接入一条结构化事件（对象或字典），返回内部记录 id。"""

        if isinstance(event, dict):
            event = parse_event(event)

        if isinstance(event, Nameplate):
            return self._ingest_nameplate(event)
        if isinstance(event, BoardReplacement):
            return self._ingest_replacement(event)
        if isinstance(event, BatchReference):
            return self._ingest_batch_reference(event)
        if isinstance(event, BoardRegistration):
            return self._ingest_board_registration(event)
        raise ValueError(f"不支持的事件: {event!r}")

    def ingest_all(self, events: Sequence) -> List[str]:
        return [self.ingest(e) for e in events]

    def _next_record_id(self) -> str:
        self._seq += 1
        return f"R{self._seq:06d}"

    def _ingest_nameplate(self, ev: Nameplate) -> str:
        dev = self._devices.get(ev.device)
        if dev is None:
            dev = _Device(device=ev.device)
            self._devices[ev.device] = dev
        dev.serial = ev.serial
        dev.model = ev.model
        dev.batch = ev.batch
        self._batches.setdefault(ev.batch, {})
        return self._add_record(
            kind="nameplate",
            device=ev.device,
            boards=(),
            batch=ev.batch,
            payload={"model": ev.model, "serial": ev.serial},
        )

    def _ingest_replacement(self, ev: BoardReplacement) -> str:
        dev = self._devices.get(ev.device)
        if dev is None:  # 交错情形：更换记录先于铭牌到达，先建占位设备
            dev = _Device(device=ev.device)
            self._devices[ev.device] = dev
        boards: List[str] = []
        if ev.old_board is not None:
            old = self._boards.get(ev.old_board)
            if old is None:
                old = _Board(board=ev.old_board)
                self._boards[ev.old_board] = old
            old.device = None  # 拆下，解除与设备的绑定
            boards.append(ev.old_board)
        new = self._boards.get(ev.new_board)
        if new is None:
            new = _Board(board=ev.new_board)
            self._boards[ev.new_board] = new
        new.device = ev.device
        new.batch = dev.batch
        boards.append(ev.new_board)
        return self._add_record(
            kind="board_replacement",
            device=ev.device,
            boards=tuple(boards),
            batch=dev.batch,
            payload={"model": dev.model},
        )

    def _ingest_batch_reference(self, ev: BatchReference) -> str:
        info = self._batches.setdefault(ev.batch, {})
        info["oem"] = ev.oem
        info["description"] = ev.description
        return self._add_record(
            kind="batch_reference",
            device=None,
            boards=(),
            batch=ev.batch,
            payload={"oem": ev.oem, "description": ev.description},
        )

    def _ingest_board_registration(self, ev: BoardRegistration) -> str:
        """板件登记；允许在批次已建立甚至已外发之后延后登记。"""

        dev = self._devices.get(ev.device)
        if dev is None:
            dev = _Device(device=ev.device, batch=ev.batch)
            self._devices[ev.device] = dev
        board = self._boards.get(ev.board)
        if board is None:
            board = _Board(board=ev.board)
            self._boards[ev.board] = board
        board.device = ev.device
        board.batch = ev.batch
        self._batches.setdefault(ev.batch, {})
        return self._add_record(
            kind="board_registration",
            device=ev.device,
            boards=(ev.board,),
            batch=ev.batch,
            payload={"model": dev.model},
        )

    def _add_record(self, kind, device, boards, batch, payload) -> str:
        rec = _Record(
            record_id=self._next_record_id(),
            kind=kind,
            device=device,
            boards=tuple(boards),
            batch=batch,
            payload=dict(payload),
        )
        self._records.append(rec)
        return rec.record_id

    # ------------------------------------------------------------------
    # 外发许可范围
    # ------------------------------------------------------------------

    def open_license(
        self, license_id: str, licensee: str, allowed_batches: Sequence[str]
    ) -> None:
        """开设外发许可范围：批次代号按该范围独立分配。"""

        if license_id in self._licenses:
            raise ValueError(f"许可范围已存在: {license_id}")
        self._licenses[license_id] = _License(
            license_id=license_id,
            licensee=licensee,
            allowed_batches=frozenset(allowed_batches),
        )

    def _license(self, license_id: str) -> _License:
        try:
            return self._licenses[license_id]
        except KeyError:
            raise KeyError(f"未知许可范围: {license_id}") from None

    # ------------------------------------------------------------------
    # 代号分配（每许可范围独立、随机、通知后冻结）
    # ------------------------------------------------------------------

    def _fresh_code(self, lic: _License, prefix: str) -> str:
        while True:
            code = f"{prefix}{self._rng.getrandbits(64):016x}"
            if code not in lic.used_codes:
                lic.used_codes.add(code)
                return code

    def _device_code(self, lic: _License, device: str) -> str:
        code = lic.device_codes.get(device)
        if code is None:
            code = self._fresh_code(lic, _PREFIX_DEVICE)
            lic.device_codes[device] = code
        return code

    def _board_code(self, lic: _License, board: str) -> str:
        board = self._resolve_board(board)
        code = lic.board_codes.get(board)
        if code is None:
            code = self._fresh_code(lic, _PREFIX_BOARD)
            lic.board_codes[board] = code
        return code

    def _batch_code(self, lic: _License, batch: str) -> str:
        code = lic.batch_codes.get(batch)
        if code is None:
            code = self._fresh_code(lic, _PREFIX_BATCH)
            lic.batch_codes[batch] = code
        return code

    def _record_handle(self, lic: _License, record_id: str) -> str:
        handle = lic.record_handles.get(record_id)
        if handle is None:
            handle = self._fresh_code(lic, _PREFIX_RECORD)
            lic.record_handles[record_id] = handle
        return handle

    def _resolve_board(self, board: str) -> str:
        seen = set()
        cur = board
        while True:
            b = self._boards.get(cur)
            if b is None or b.alias_of is None:
                return cur
            if cur in seen:  # 防御：别名环
                raise RuntimeError(f"板件别名成环: {board}")
            seen.add(cur)
            cur = b.alias_of

    # ------------------------------------------------------------------
    # 导出
    # ------------------------------------------------------------------

    def _record_batch(self, rec: _Record) -> Optional[str]:
        """动态解析记录所属批次（容忍铭牌晚于更换记录到达的交错）。"""

        if rec.batch is not None:
            return rec.batch
        if rec.device is not None:
            dev = self._devices.get(rec.device)
            if dev is not None:
                return dev.batch
        return None

    def _in_scope(self, lic: _License, rec: _Record) -> bool:
        batch = self._record_batch(rec)
        return batch is not None and batch in lic.allowed_batches

    def _visible_entry(self, lic: _License, rec: _Record) -> dict:
        batch = self._record_batch(rec)
        entry = {
            "record": self._record_handle(lic, rec.record_id),
            "kind": rec.kind,
            "device": self._device_code(lic, rec.device) if rec.device else None,
            "boards": [self._board_code(lic, b) for b in rec.boards],
            "batch": self._batch_code(lic, batch) if batch else None,
            "payload": {
                k: v for k, v in rec.payload.items() if k in _PAYLOAD_WHITELIST
            },
        }
        return entry

    def export(self, license_id: str) -> dict:
        """导出一批诊断包（增量）：含新记录与更正修订。

        同一许可范围内，已通知第三方的代号绝不更换；分批外发只追加
        新记录与修订。
        """

        lic = self._license(license_id)
        entries = []
        for rec in self._records:
            if rec.record_id in lic.shipped:
                continue
            if not self._in_scope(lic, rec):
                continue
            entry = self._visible_entry(lic, rec)
            lic.shipped.add(rec.record_id)
            lic.ledger.append(entry)
            entries.append(entry)
        amendments = list(lic.pending_amendments)
        lic.pending_amendments.clear()
        return {
            "license": lic.license_id,
            "licensee": lic.licensee,
            "records": entries,
            "amendments": amendments,
        }

    # ------------------------------------------------------------------
    # 更正误绑
    # ------------------------------------------------------------------

    def correct_binding(
        self,
        correction_id: str,
        board: str,
        *,
        new_device: Optional[str] = None,
        merge_with: Optional[str] = None,
    ) -> CorrectionResult:
        """更正板件误绑。

        * ``new_device``：板件重新绑定到正确设备，立即生效——内部映射
          与各许可范围内先前可见的板件关联同步更新，并生成修订。
        * ``merge_with``：声明 ``board`` 与 ``merge_with`` 实为同一板件
          （重复登记）。若两个代号在任一许可范围内均已外发，则挂起等待
          :meth:`adjudicate` 明确裁决；否则立即合并。
        """

        if correction_id in self._corrections:
            raise ValueError(f"更正单已存在: {correction_id}")
        board = self._resolve_board(board)
        if board not in self._boards:
            raise KeyError(f"未知板件: {board}")

        if merge_with is not None:
            other = self._resolve_board(merge_with)
            if other not in self._boards:
                raise KeyError(f"未知板件: {merge_with}")
            if other == board:
                raise ValueError("不能将板件与自身合并")
            both_notified = any(
                board in lic.board_codes and other in lic.board_codes
                for lic in self._licenses.values()
            )
            if both_notified:
                self._corrections[correction_id] = {
                    "kind": "merge",
                    "board": board,
                    "other": other,
                    "status": CorrectionStatus.PENDING_ADJUDICATION,
                }
                return CorrectionResult(
                    correction_id,
                    CorrectionStatus.PENDING_ADJUDICATION,
                    "合并涉及两个已外发代号，等待明确裁决",
                )
            self._apply_merge(primary=board, secondary=other)
            self._corrections[correction_id] = {
                "kind": "merge",
                "board": board,
                "other": other,
                "status": CorrectionStatus.APPLIED,
            }
            return CorrectionResult(
                correction_id, CorrectionStatus.APPLIED, "合并已生效"
            )

        if new_device is None:
            raise ValueError("更正必须指定 new_device 或 merge_with")
        if new_device not in self._devices:
            raise KeyError(f"未知设备: {new_device}")
        self._apply_rebind(board, new_device)
        self._corrections[correction_id] = {
            "kind": "rebind",
            "board": board,
            "new_device": new_device,
            "status": CorrectionStatus.APPLIED,
        }
        return CorrectionResult(correction_id, CorrectionStatus.APPLIED, "重绑已生效")

    def _apply_rebind(self, board: str, new_device: str) -> None:
        """重绑：同步更新内部映射与所有许可范围内先前可见的关联。"""

        b = self._boards[board]
        old_device = b.device
        new_batch = self._devices[new_device].batch
        b.device = new_device
        b.batch = new_batch
        # 内部映射：历史记录中的板件归属随更正更新
        for rec in self._records:
            if board in rec.boards and rec.device == old_device:
                rec.device = new_device
                rec.batch = new_batch
        # 先前可见关联：逐许可范围修订台账并排队修订通知
        for lic in self._licenses.values():
            board_code = lic.board_codes.get(board)
            if board_code is None:
                continue  # 该范围内尚未通知，无需修订可见状态
            new_device_code = self._device_code(lic, new_device)
            old_device_code = (
                lic.device_codes.get(old_device) if old_device else None
            )
            new_batch_code = (
                self._batch_code(lic, new_batch) if new_batch else None
            )
            affected = []
            for entry in lic.ledger:
                if board_code in entry["boards"] and (
                    old_device_code is None or entry["device"] == old_device_code
                ):
                    entry["device"] = new_device_code
                    if new_batch_code is not None:
                        entry["batch"] = new_batch_code
                    affected.append(entry["record"])
            lic.pending_amendments.append(
                {
                    "type": "rebind",
                    "board": board_code,
                    "from_device": old_device_code,
                    "to_device": new_device_code,
                    "records": affected,
                }
            )

    def _apply_merge(self, primary: str, secondary: str) -> None:
        """合并两个板件登记：secondary 归并到 primary。

        代号存续规则：任一许可范围内，优先保留已通知第三方的代号，
        不为合并而更换已通知代号。
        """

        sec = self._boards[secondary]
        sec.alias_of = primary
        pri = self._boards[primary]
        if pri.device is None:
            pri.device = sec.device
        if pri.batch is None:
            pri.batch = sec.batch
        # 内部映射：所有引用 secondary 的记录改指 primary
        for rec in self._records:
            if secondary in rec.boards:
                rec.boards = tuple(
                    primary if b == secondary else b for b in rec.boards
                )
        for lic in self._licenses.values():
            pri_code = lic.board_codes.get(primary)
            sec_code = lic.board_codes.get(secondary)
            if sec_code is None:
                continue  # secondary 在该范围从未通知：无可见性处理
            if pri_code is None:
                # 仅 secondary 通知过：primary 继承其代号，已通知代号不变
                lic.board_codes[primary] = sec_code
                del lic.board_codes[secondary]
                continue
            # 两者均通知过（经裁决批准）：保留 primary 代号，废止 secondary
            surviving, retired = pri_code, sec_code
            del lic.board_codes[secondary]
            affected = []
            for entry in lic.ledger:
                if retired in entry["boards"]:
                    entry["boards"] = [
                        surviving if c == retired else c for c in entry["boards"]
                    ]
                    affected.append(entry["record"])
            lic.pending_amendments.append(
                {
                    "type": "merge",
                    "surviving": surviving,
                    "retired": retired,
                    "records": affected,
                }
            )

    def adjudicate(self, correction_id: str, approve: bool) -> CorrectionResult:
        """对挂起的合并更正作出明确裁决。"""

        corr = self._corrections.get(correction_id)
        if corr is None:
            raise KeyError(f"未知更正单: {correction_id}")
        if corr["status"] is not CorrectionStatus.PENDING_ADJUDICATION:
            raise ValueError(f"更正单 {correction_id} 不在待裁决状态")
        if approve:
            self._apply_merge(primary=corr["board"], secondary=corr["other"])
            corr["status"] = CorrectionStatus.APPLIED
            return CorrectionResult(
                correction_id, CorrectionStatus.APPLIED, "裁决通过，合并已生效"
            )
        corr["status"] = CorrectionStatus.REJECTED
        return CorrectionResult(
            correction_id, CorrectionStatus.REJECTED, "裁决驳回，维持原绑定"
        )

    # ------------------------------------------------------------------
    # 第三方视角
    # ------------------------------------------------------------------

    def third_party_view(self, license_id: str) -> dict:
        """该许可范围的第三方当前可关联的记录视图。

        仅由已外发的随机代号构成：第三方可在本范围内按设备代号、
        板件代号、批次代号关联记录，但无法与任何其他许可范围的
        视图交叉对应。
        """

        lic = self._license(license_id)
        devices: Dict[str, List[str]] = {}
        boards: Dict[str, List[str]] = {}
        batches: Dict[str, Set[str]] = {}
        for entry in lic.ledger:
            handle = entry["record"]
            if entry["device"] is not None:
                devices.setdefault(entry["device"], []).append(handle)
            for code in entry["boards"]:
                boards.setdefault(code, []).append(handle)
            if entry["batch"] is not None:
                group = batches.setdefault(entry["batch"], set())
                if entry["device"] is not None:
                    group.add(entry["device"])
        return {
            "licensee": lic.licensee,
            "devices": devices,
            "boards": boards,
            "batches": {k: sorted(v) for k, v in batches.items()},
        }

    # ------------------------------------------------------------------
    # 内部状态检查（供测试 / 审计）
    # ------------------------------------------------------------------

    def internal_board_device(self, board: str) -> Optional[str]:
        """内部映射中板件当前绑定的设备（不对外）。"""

        board = self._resolve_board(board)
        b = self._boards.get(board)
        return b.device if b else None

    def correction_status(self, correction_id: str) -> CorrectionStatus:
        return self._corrections[correction_id]["status"]

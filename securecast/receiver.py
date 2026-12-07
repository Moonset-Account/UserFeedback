"""接收端核心：帧核验、GF(2) 唯一恢复、块级校验与冲突处理。

设计要点
========
* 只有帧标签核验通过的帧才会进入线性系统；坏帧被直接拒绝并留痕。
* 每个已认证帧对应一个 GF(2) 等式：系数位为 1 表示该块参与等式，
  右端常数为帧载荷。每一行同时记录该行由哪些帧序号异或而来，
  消元时依赖集合同步做对称差。
* 每次加入等式后做完整高斯-若尔当消元，只有主元行（某个变量成为
  唯一系数）对应的块才是被**唯一确定**的；自由变量不做猜测。
* 唯一确定的块还要通过清单 HMAC（块级校验）才会发布。
* 同序号双版本（均通过帧认证、内容不同）触发冲突：两个版本都保留
  为依据，该序号的等式全部隔离，系统重建；认证依据（RREF 最简主元
  行的源帧，含历史累积）命中冲突帧的已发布块被标记污染，与冲突
  无关的独立分量照常处理。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, FrozenSet, List, Optional, Set, Tuple

from .crypto import (
    FRAME_TYPE_DATA,
    FRAME_TYPE_XOR,
    verify_block_hmac,
    verify_frame_tag,
)
from .models import (
    ConflictRecord,
    Frame,
    IngestResult,
    Manifest,
    PublishedBlock,
    TaintReason,
)


@dataclass(frozen=True)
class Equation:
    """一个 GF(2) 等式：xor(coeff 为 1 的块) == rhs。

    ``sources`` 记录该等式由哪些已认证帧（按帧序号）异或得到，
    用于冲突发生时判断已发布块的依赖。
    """

    coeffs: int
    rhs: bytes
    sources: FrozenSet[int]


@dataclass(frozen=True)
class InconsistencyRecord:
    """两个均通过帧认证的等式相互矛盾的留痕。"""

    existing: Equation
    incoming: Frame
    detail: str


class _Solver:
    """GF(2) 线性等式集合（整数位掩码 + 逐字节右端常数）。"""

    def __init__(self, block_count: int, block_size: int) -> None:
        self._n = block_count
        self._size = block_size
        self._equations: List[Equation] = []

    @staticmethod
    def _xor_rhs(a: bytes, b: bytes) -> bytes:
        return bytes(x ^ y for x, y in zip(a, b))

    def try_add(
        self, coeffs: int, rhs: bytes, sources: FrozenSet[int]
    ) -> Optional[Equation]:
        """尝试加入等式。

        与现有等式矛盾（同系数、不同右端）时返回被拒原因记录所需的
        现有等式；否则纳入集合并返回 None。
        """

        for eq in self._equations:
            if eq.coeffs == coeffs:
                if eq.rhs != rhs:
                    return eq
                # 完全相同的等式，幂等忽略。
                return None
        self._equations.append(
            Equation(coeffs=coeffs, rhs=rhs, sources=frozenset(sources))
        )
        return None

    def rref(self) -> List[Equation]:
        """返回当前等式集合的简化行阶梯形（RREF）。"""

        rows: List[Equation] = [
            Equation(eq.coeffs, eq.rhs, eq.sources) for eq in self._equations
        ]
        row_idx = 0
        # 前向消元：按变量列依次找主元。
        for col in range(self._n):
            pivot = next(
                (r for r in range(row_idx, len(rows)) if (rows[r].coeffs >> col) & 1),
                None,
            )
            if pivot is None:
                continue
            rows[row_idx], rows[pivot] = rows[pivot], rows[row_idx]
            for r in range(len(rows)):
                if r != row_idx and (rows[r].coeffs >> col) & 1:
                    base = rows[row_idx]
                    rows[r] = Equation(
                        coeffs=rows[r].coeffs ^ base.coeffs,
                        rhs=self._xor_rhs(rows[r].rhs, base.rhs),
                        sources=rows[r].sources ^ base.sources,
                    )
            row_idx += 1
        return rows

    def unique_solutions(self) -> Dict[int, Tuple[bytes, FrozenSet[int]]]:
        """返回可被唯一确定的变量 -> (取值, 依赖帧序号集合)。

        RREF 中主元行系数仅含单个变量时，该变量被唯一确定；
        含自由变量的主元行不构成唯一解，不予返回。
        """

        solutions: Dict[int, Tuple[bytes, FrozenSet[int]]] = {}
        for row in self.rref():
            coeffs = row.coeffs
            if coeffs & (coeffs - 1) == 0:  # 恰好一个二进制位
                index = coeffs.bit_length() - 1
                solutions[index] = (row.rhs, row.sources)
        return solutions

    def all_dependencies_for(self, index: int) -> FrozenSet[int]:
        """返回当前系统中确定该变量的 RREF 主元行所依赖的帧集合。

        冲突标记以“实际参与确定取值的认证依据”为准：RREF 主元行是
        规范化后唯一的最简推导，其源帧集合即该取值的认证依据；历史
        依据由调用方在发布记录中累积，不采用会让过定系统全域相连的
        全组合枚举，以保证污染标记对阅读端有区分度。
        """

        for row in self.rref():
            if row.coeffs == (1 << index):
                return frozenset(row.sources)
        return frozenset()


class Receiver:
    """保密通告接收端。

    参数
    ----
    manifest:
        消息清单，含块数、块大小与各明文块 HMAC。
    frame_key:
        帧 HMAC 密钥（本地测试密钥）。
    block_key:
        块 HMAC 密钥（本地测试密钥）。
    """

    def __init__(
        self, manifest: Manifest, frame_key: bytes, block_key: bytes
    ) -> None:
        self._manifest = manifest
        self._frame_key = frame_key
        self._block_key = block_key
        self._solver = _Solver(manifest.block_count, manifest.block_size)

        # 帧序号 -> 该序号下所有“通过帧认证”的版本。
        self._frame_versions: Dict[int, List[Frame]] = {}
        # 已纳入求解器的等式（帧序号 -> 等式），冲突重建时使用。
        self._active_equations: Dict[int, Equation] = {}
        self._conflicted_seqs: Set[int] = set()

        # 已通过块级校验发布的块。
        self._published: Dict[int, PublishedBlock] = {}
        # 每个已发布块历次 RREF 主元行认证依据的累积并集，
        # 冲突标记以此为准，不随后续主元行变化而被覆盖。
        self._release_deps: Dict[int, FrozenSet[int]] = {}
        # 尚未被阅读端取走的新发布块序号。
        self._pending: Set[int] = set()

        self._conflicts: List[ConflictRecord] = []
        self._inconsistencies: List[InconsistencyRecord] = []
        self._rejected_frames: List[Tuple[Frame, str]] = []
        # 唯一确定但块级 HMAC 不匹配的块留痕（不发布）。
        self._block_hmac_failures: Dict[int, bytes] = {}

    # ------------------------------------------------------------------
    # 帧核验
    # ------------------------------------------------------------------
    def _validate_frame(self, frame: Frame) -> Optional[str]:
        """结构性校验；返回 None 表示通过，否则返回拒绝原因。"""

        if frame.frame_type not in (FRAME_TYPE_DATA, FRAME_TYPE_XOR):
            return "未知帧类型"
        if len(frame.payload) != self._manifest.block_size:
            return "载荷长度与清单块大小不一致"
        if any(i >= self._manifest.block_count for i in frame.indices):
            return "帧引用了清单之外的块序号"
        if frame.frame_type == FRAME_TYPE_DATA and (
            len(frame.indices) != 1 or len(set(frame.indices)) != 1
        ):
            return "DATA 帧必须只含一个块序号"
        if frame.frame_type == FRAME_TYPE_XOR:
            if len(set(frame.indices)) != len(frame.indices):
                return "XOR 帧成员序号重复"
            if len(frame.indices) < 2:
                return "XOR 帧至少需要两个成员"
        return None

    def _equation_from_frame(self, frame: Frame) -> Equation:
        coeffs = 0
        for i in frame.indices:
            coeffs |= 1 << i
        return Equation(coeffs, frame.payload, frozenset({frame.seq}))

    # ------------------------------------------------------------------
    # 对外入口
    # ------------------------------------------------------------------
    def ingest_frame(self, frame: Frame) -> IngestResult:
        """核验并处理一帧；任何阶段失败都不会释放块。"""

        # 1) 结构校验。
        structural_error = self._validate_frame(frame)
        if structural_error is not None:
            self._rejected_frames.append((frame, structural_error))
            return IngestResult(False, IngestResult.INVALID_FRAME, structural_error)

        # 2) 帧级认证：未通过的帧一律不进入后续流程。
        if not verify_frame_tag(
            self._frame_key,
            frame.frame_type,
            frame.seq,
            frame.indices,
            frame.payload,
            frame.tag,
        ):
            reason = "帧认证标签核验失败"
            self._rejected_frames.append((frame, reason))
            return IngestResult(False, IngestResult.BAD_TAG, reason)

        # 3) 同序号处理：重复幂等，双版本则冲突。
        versions = self._frame_versions.setdefault(frame.seq, [])
        if versions:
            for prior in versions:
                same_payload = (
                    prior.frame_type == frame.frame_type
                    and prior.indices == frame.indices
                    and prior.payload == frame.payload
                    and prior.tag == frame.tag
                )
                if same_payload:
                    return IngestResult(
                        True,
                        IngestResult.DUPLICATE,
                        "与已接收帧完全相同，按重复帧忽略",
                    )
            # 同序号、均通过帧认证、内容不同 => 签署者矛盾。
            versions.append(frame)
            self._handle_equivocation(frame.seq)
            return IngestResult(
                True,
                IngestResult.EQUIVOCATION,
                f"帧序号 {frame.seq} 出现两个均通过认证的不同版本，"
                "相关等式已隔离并标记依赖块",
            )

        versions.append(frame)

        # 4) 已认证等式纳入线性系统（先检测矛盾）。
        equation = self._equation_from_frame(frame)
        conflict_eq = self._solver.try_add(
            equation.coeffs, equation.rhs, equation.sources
        )
        if conflict_eq is not None:
            self._inconsistencies.append(
                InconsistencyRecord(
                    conflict_eq,
                    frame,
                    f"帧 {frame.seq} 与已认证等式矛盾（同系数、不同右端），"
                    "该帧等式被拒绝",
                )
            )
            return IngestResult(
                False,
                IngestResult.CONTRADICTION,
                "与已认证等式矛盾，帧已留痕但未纳入系统",
            )
        self._active_equations[frame.seq] = equation

        # 5) 求解、块级校验并发布。
        self._apply_solutions()
        return IngestResult(True, IngestResult.ACCEPTED)

    # ------------------------------------------------------------------
    # 冲突处理
    # ------------------------------------------------------------------
    def _handle_equivocation(self, seq: int) -> None:
        versions = self._frame_versions[seq]
        if seq not in self._conflicted_seqs:
            # 首次冲突：记录最初两版作为冲突依据。
            self._conflicts.append(
                ConflictRecord(seq, versions[0], versions[1])
            )
            self._conflicted_seqs.add(seq)
        # 后续更多不同版本只追加到版本证据，重建逻辑保持幂等。
        self._rebuild_after_conflict()

    def _rebuild_after_conflict(self) -> None:
        """隔离所有冲突序号的等式，重建系统并重新校验已发布块。"""

        self._solver = _Solver(
            self._manifest.block_count, self._manifest.block_size
        )
        self._active_equations = {}
        self._inconsistencies = []

        for seq, frames in self._frame_versions.items():
            if seq in self._conflicted_seqs:
                continue
            # 非冲突序号在不变式下只有一个已认证版本。
            frame = frames[0]
            equation = self._equation_from_frame(frame)
            conflict_eq = self._solver.try_add(
                equation.coeffs, equation.rhs, equation.sources
            )
            if conflict_eq is None:
                self._active_equations[seq] = equation
            else:
                # 防御性留痕：隔离冲突帧后剩余等式理论上自洽。
                self._inconsistencies.append(
                    InconsistencyRecord(
                        conflict_eq,
                        frame,
                        f"重建时帧 {seq} 与剩余等式矛盾，未纳入重建系统",
                    )
                )

        self._apply_solutions(rebuild=True)

    # ------------------------------------------------------------------
    # 求解与块级校验
    # ------------------------------------------------------------------
    def _apply_solutions(self, rebuild: bool = False) -> None:
        solutions = self._solver.unique_solutions()

        for index, (data, deps) in solutions.items():
            hmac_ok = verify_block_hmac(
                self._block_key,
                data,
                self._manifest.block_hmacs[index],
            )

            if not hmac_ok:
                # 块级校验失败：永不发布；已发布过则标污染并留痕。
                self._block_hmac_failures[index] = data
                published = self._published.get(index)
                if published is not None:
                    reasons = self._with_reason(
                        published.taint_reasons,
                        TaintReason.BLOCK_HMAC_FAILED.value,
                    )
                    self._published[index] = PublishedBlock(
                        index,
                        published.data,
                        published.dependencies,
                        tainted=True,
                        taint_reasons=reasons,
                    )
                    self._pending.discard(index)
                continue

            self._block_hmac_failures.pop(index, None)
            existing = self._published.get(index)
            # 当前系统中确定该块的最简认证依据（RREF 主元行源帧）。
            current_basis = self._solver.all_dependencies_for(index)
            if existing is None:
                if rebuild:
                    # 重建路径下首次出现于解集合：此前该块已短暂发布
                    # （尚未被阅读端取走），按当前依据判定冲突污染。
                    reasons = (
                        (TaintReason.EQUIVOCATION.value,)
                        if current_basis & self._conflicted_seqs
                        else ()
                    )
                    block = PublishedBlock(
                        index, data, current_basis,
                        tainted=bool(reasons), taint_reasons=reasons,
                    )
                else:
                    # 只有通过块级校验的新块才进入待读队列。
                    block = PublishedBlock(index, data, current_basis)
                self._published[index] = block
                self._release_deps[index] = current_basis
                if not block.tainted:
                    self._pending.add(index)
            else:
                # 已发布块保持幂等（不二次入队）。发布依据随系统演进
                # 累积：历史主元行依赖过的帧若发生 equivocation，
                # 该块同样需要标记；当前依据也一并纳入判断。
                release_deps = self._release_deps.get(
                    index, existing.dependencies
                ) | current_basis
                self._release_deps[index] = release_deps
                relevant_deps = frozenset(deps) | release_deps
                reasons: Tuple[str, ...] = ()
                if relevant_deps & self._conflicted_seqs:
                    reasons = self._with_reason(
                        reasons, TaintReason.EQUIVOCATION.value
                    )
                # 保留历史原因（例如先前重建已标记的不可确定状态）。
                for reason in existing.taint_reasons:
                    reasons = self._with_reason(reasons, reason)
                updated = PublishedBlock(
                    index,
                    existing.data,
                    release_deps,
                    tainted=bool(reasons),
                    taint_reasons=reasons,
                )
                self._published[index] = updated
                # 被标记污染的块不允许再作为“新块”交给阅读端。
                if updated.tainted:
                    self._pending.discard(index)

        if rebuild:
            # 重建后无法再唯一确定的已发布块同样需要标出。
            for index, published in self._published.items():
                if index in solutions:
                    continue
                release_deps = self._release_deps.get(
                    index, published.dependencies
                )
                reasons = published.taint_reasons
                # 该块发布时的任意推导路径依赖过矛盾帧，都要标出。
                if release_deps & self._conflicted_seqs:
                    reasons = self._with_reason(
                        reasons, TaintReason.EQUIVOCATION.value
                    )
                reasons = self._with_reason(
                    reasons, TaintReason.UNDETERMINED.value
                )
                self._published[index] = PublishedBlock(
                    index,
                    published.data,
                    release_deps,
                    tainted=True,
                    taint_reasons=reasons,
                )
                self._pending.discard(index)

    @staticmethod
    def _with_reason(
        existing: Tuple[str, ...], reason: str
    ) -> Tuple[str, ...]:
        if reason in existing:
            return tuple(existing)
        return tuple(existing) + (reason,)

    # ------------------------------------------------------------------
    # 阅读端接口
    # ------------------------------------------------------------------
    def drain_new(self) -> Tuple[PublishedBlock, ...]:
        """取走自上次调用以来新发布的块（每个块只释放一次）。

        乱序到达与重复帧不会让同一块再次出现在这里；被标记污染的
        块不会作为“新块”释放（污染只作用于已经发布过的块）。
        """

        ordered = sorted(self._pending)
        self._pending.clear()
        return tuple(self._published[i] for i in ordered)

    def published_blocks(self) -> Tuple[PublishedBlock, ...]:
        """查看所有已发布块（含污染标记），不改变待读队列。"""

        return tuple(self._published[i] for i in sorted(self._published))

    def get_block(self, index: int) -> Optional[PublishedBlock]:
        """按序号获取已发布块；未发布返回 None。"""

        return self._published.get(index)

    # ------------------------------------------------------------------
    # 诊断与留痕
    # ------------------------------------------------------------------
    @property
    def conflicts(self) -> Tuple[ConflictRecord, ...]:
        return tuple(self._conflicts)

    @property
    def inconsistencies(self) -> Tuple[InconsistencyRecord, ...]:
        return tuple(self._inconsistencies)

    @property
    def rejected_frames(self) -> Tuple[Tuple[Frame, str], ...]:
        return tuple(self._rejected_frames)

    @property
    def block_hmac_failures(self) -> Dict[int, bytes]:
        """唯一确定但未通过块级 HMAC 的块序号 -> 被拒取值。"""

        return dict(self._block_hmac_failures)

    @property
    def conflicted_sequences(self) -> FrozenSet[int]:
        return frozenset(self._conflicted_seqs)

    def stats(self) -> Dict[str, int]:
        """当前处理统计。"""

        return {
            "frames_authenticated": sum(
                len(v) for v in self._frame_versions.values()
            ),
            "active_equations": len(self._active_equations),
            "published": len(self._published),
            "pending": len(self._pending),
            "tainted": sum(1 for b in self._published.values() if b.tainted),
            "conflicts": len(self._conflicts),
            "inconsistencies": len(self._inconsistencies),
            "rejected_frames": len(self._rejected_frames),
            "block_hmac_failures": len(self._block_hmac_failures),
        }

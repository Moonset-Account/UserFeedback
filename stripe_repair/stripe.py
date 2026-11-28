"""条带（stripe）抽象与逐条带修复逻辑。

条带布局：
    数据片 D0..D(n-1)（1 <= n <= 12），校验片 P、Q，共 n+2 个等长字节串。
    每个字节列上：
        P = D0 ^ D1 ^ ... ^ D(n-1) ^ Q
        Q = GF256 加权和，D_i 的权重为 coeffs[i]（互不相同的非零系数）

默认系数取 2, 3, ..., n+1 而不是 1..n：Q 片在 GF 方程中的系数是 1，
若某个数据片系数也为 1，则该片与 Q 同时缺失时两个方程线性相关、无法恢复。
避开 1 后，任意至多两片缺失的系数矩阵都可逆。

修复入口 Stripe.repair 的三种结果见 RepairStatus：
    HEALTHY             无缺失且两条校验全部通过，未改动
    REPAIRED            已在副本上完成修复并通过复核，一次性替换原条带
    CONFLICT            综合征冲突（超出承诺模式），原条带逐字节保留
    INSUFFICIENT_EVIDENCE  已知一缺片且调用者提示另有未知坏片，证据不足，
                        原条带逐字节保留
"""

from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional, Sequence, Tuple

from .gf256 import gf256_div, gf256_mul

MAX_DATA_CHUNKS = 12


class GF256Error(ValueError):
    """GF(256) 运算相关错误（如对 0 求逆）。"""


class StripeError(ValueError):
    """条带结构或入参违反约定（片数、长度、系数、缺失位置等）。"""


class RepairStatus(str, Enum):
    HEALTHY = "healthy"
    REPAIRED = "repaired"
    CONFLICT = "conflict"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"


@dataclass(frozen=True)
class RepairResult:
    """一次修复尝试的结果。

    repaired_slots：实际被恢复/纠正的槽位下标（数据片 0..n-1，P=n，Q=n+1）。
    reason：人类可读的判定依据。
    """

    status: RepairStatus
    repaired_slots: Tuple[int, ...] = field(default_factory=tuple)
    reason: str = ""


class Stripe:
    """一个等长片组成的条带；缺失片用 None 占位。"""

    def __init__(
        self,
        chunks: Sequence[Optional[bytes]],
        gf_coefficients: Optional[Sequence[int]] = None,
    ):
        if not isinstance(chunks, Sequence):
            raise StripeError("chunks 必须是序列")
        total = len(chunks)
        if total < 3:
            raise StripeError("条带至少包含 1 个数据片和 P、Q 两个校验片")
        n = total - 2
        if n > MAX_DATA_CHUNKS:
            raise StripeError(f"数据片最多 {MAX_DATA_CHUNKS} 个，收到 {n} 个")

        if gf_coefficients is None:
            gf_coefficients = [i + 2 for i in range(n)]
        coeffs = list(gf_coefficients)
        if len(coeffs) != n:
            raise StripeError("GF 系数个数必须与数据片个数一致")
        if any(not isinstance(c, int) for c in coeffs):
            raise StripeError("GF 系数必须是整数")
        if any(c <= 0 or c > 255 for c in coeffs):
            raise StripeError("GF 系数必须是 1..255 的非零值")
        if len(set(coeffs)) != n:
            raise StripeError("GF 系数必须互不相同")

        normalised: List[Optional[bytes]] = []
        length: Optional[int] = None
        for idx, chunk in enumerate(chunks):
            if chunk is None:
                normalised.append(None)
                continue
            if not isinstance(chunk, (bytes, bytearray, memoryview)):
                raise StripeError(f"槽位 {idx} 的片必须是 bytes-like 或 None")
            piece = bytes(chunk)
            if length is None:
                length = len(piece)
            elif len(piece) != length:
                raise StripeError("所有片必须等长")
            normalised.append(piece)
        if length is None:
            raise StripeError("至少需要一个在位片以确定条带长度")

        self._chunks: List[Optional[bytes]] = normalised
        self._coeffs: Tuple[int, ...] = tuple(coeffs)
        self._length: int = length

    # ------------------------------------------------------------------ 构造

    @classmethod
    def for_data(
        cls,
        data_chunks: Sequence[bytes],
        gf_coefficients: Optional[Sequence[int]] = None,
    ) -> "Stripe":
        """由数据片计算 P、Q，构造一个健康条带。"""
        if not isinstance(data_chunks, Sequence) or len(data_chunks) == 0:
            raise StripeError("至少需要 1 个数据片")
        n = len(data_chunks)
        if n > MAX_DATA_CHUNKS:
            raise StripeError(f"数据片最多 {MAX_DATA_CHUNKS} 个，收到 {n} 个")
        data: List[bytes] = []
        length: Optional[int] = None
        for idx, chunk in enumerate(data_chunks):
            if not isinstance(chunk, (bytes, bytearray, memoryview)):
                raise StripeError(f"数据片 {idx} 必须是 bytes-like")
            piece = bytes(chunk)
            if length is None:
                length = len(piece)
            elif len(piece) != length:
                raise StripeError("所有数据片必须等长")
            data.append(piece)
        assert length is not None

        if gf_coefficients is None:
            gf_coefficients = [i + 2 for i in range(n)]
        coeffs = list(gf_coefficients)

        p = bytearray(length)
        q = bytearray(length)
        for piece, coeff in zip(data, coeffs):
            for col, value in enumerate(piece):
                p[col] ^= value
                q[col] ^= gf256_mul(value, coeff)
        # P 还需异或 Q；Q 此时已定型。
        for col in range(length):
            p[col] ^= q[col]

        return cls(data + [bytes(p), bytes(q)], coeffs)

    # ------------------------------------------------------------------ 视图

    @property
    def n_data(self) -> int:
        return len(self._chunks) - 2

    @property
    def p_slot(self) -> int:
        return self.n_data

    @property
    def q_slot(self) -> int:
        return self.n_data + 1

    @property
    def length(self) -> int:
        return self._length

    @property
    def gf_coefficients(self) -> Tuple[int, ...]:
        return self._coeffs

    @property
    def chunks(self) -> Tuple[Optional[bytes], ...]:
        return tuple(self._chunks)

    def slot_name(self, slot: int) -> str:
        if slot < 0 or slot >= len(self._chunks):
            raise StripeError(f"槽位 {slot} 超出范围")
        if slot == self.p_slot:
            return "P"
        if slot == self.q_slot:
            return "Q"
        return f"D{slot}"

    def missing_slots(self) -> Tuple[int, ...]:
        return tuple(i for i, c in enumerate(self._chunks) if c is None)

    def copy(self) -> "Stripe":
        return Stripe(list(self._chunks), list(self._coeffs))

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Stripe):
            return NotImplemented
        return (
            self._chunks == other._chunks
            and self._coeffs == other._coeffs
        )

    def __repr__(self) -> str:  # pragma: no cover - 调试辅助
        return (
            f"Stripe(n_data={self.n_data}, length={self._length}, "
            f"missing={self.missing_slots()}, coeffs={self._coeffs})"
        )

    # ------------------------------------------------------------- 方程与综合征

    def _equation_coefficients(self, slot: int) -> Tuple[int, int]:
        """返回槽位在 (XOR 方程, GF 加权方程) 中的系数 (c1, c2)。"""
        if slot == self.p_slot:
            return 1, 0
        if slot == self.q_slot:
            return 1, 1
        return 1, self._coeffs[slot]

    def syndromes(self) -> Tuple[bytes, bytes]:
        """计算当前在位片在两个方程上的逐字节综合征 (s1, s2)。

        健康条带两者应全为 0。缺失片不参与求和。
        """
        s1 = bytearray(self._length)
        s2 = bytearray(self._length)
        for slot, chunk in enumerate(self._chunks):
            if chunk is None:
                continue
            _, c2 = self._equation_coefficients(slot)
            if c2 == 1:
                for col, value in enumerate(chunk):
                    s1[col] ^= value
                    s2[col] ^= value
            else:
                for col, value in enumerate(chunk):
                    s1[col] ^= value
                    s2[col] ^= gf256_mul(value, c2)
        return bytes(s1), bytes(s2)

    def verify(self) -> bool:
        """两条校验在所有字节列上是否全部通过。"""
        s1, s2 = self.syndromes()
        return not any(s1) and not any(s2)

    # ------------------------------------------------------------------ 修复

    def repair(self, suspect_additional_bad: bool = False) -> RepairResult:
        """按题面承诺的故障模式修复当前条带。

        修复始终先在副本上进行并复核，只有复核通过才一次性替换内部数据；
        任何冲突/证据不足情形下原条带逐字节保留。
        """
        missing = self.missing_slots()
        for slot in missing:
            if slot < 0 or slot >= len(self._chunks):
                raise StripeError(f"缺失槽位 {slot} 超出范围")

        # 场景三：一处已知缺片 + 调用者提示可能另有未知坏片。
        # 此时“仅缺一片”与“缺一片且另一片损坏”两种解释在代数上均成立，
        # 无法仅凭两份校验区分，按题面要求明确证据不足、原样保留。
        if len(missing) == 1 and suspect_additional_bad:
            return RepairResult(
                RepairStatus.INSUFFICIENT_EVIDENCE,
                (),
                "已知 1 个缺片且提示存在未知坏片：现有两份校验无法区分"
                "“仅缺片”与“缺片叠加另一片损坏”，证据不足，未做修改",
            )
        if len(missing) > 2:
            raise StripeError(
                f"至多可恢复 2 个缺失片，当前缺失 {len(missing)} 个：{missing}"
            )

        snapshot = [
            None if c is None else bytes(c) for c in self._chunks
        ]
        candidate = self.copy()

        try:
            if len(missing) == 0:
                result = self._repair_no_missing(candidate)
            elif len(missing) == 1:
                result = self._repair_one_missing(candidate, missing[0])
            else:
                result = self._repair_two_missing(candidate, missing[0], missing[1])
        except (GF256Error, ZeroDivisionError) as exc:
            self._restore(snapshot)
            raise StripeError(f"修复失败：{exc}") from exc

        # 复核：候选条带必须无缺失、等长且两条校验全列通过。
        if result.status is RepairStatus.REPAIRED:
            if candidate.missing_slots():
                self._restore(snapshot)
                return RepairResult(
                    RepairStatus.CONFLICT,
                    (),
                    "复核失败：候选条带仍存在缺失片，原条带保留",
                )
            if any(len(c) != self._length for c in candidate.chunks):
                self._restore(snapshot)
                return RepairResult(
                    RepairStatus.CONFLICT,
                    (),
                    "复核失败：候选片长度不一致，原条带保留",
                )
            if not candidate.verify():
                self._restore(snapshot)
                return RepairResult(
                    RepairStatus.CONFLICT,
                    (),
                    "复核失败：候选条带综合征未清零，原条带保留",
                )
            # 复核通过，一次性替换。
            self._chunks = candidate._chunks
        else:
            # 非修复结果（冲突/证据不足），确保原条带逐字节保留。
            self._restore(snapshot)
        return result

    def _restore(self, snapshot: List[Optional[bytes]]) -> None:
        self._chunks = list(snapshot)

    def _repair_one_missing(
        self, candidate: "Stripe", missing_slot: int
    ) -> RepairResult:
        """恢复单个缺失片，并利用另一份方程做交叉复核。"""
        c1, c2 = self._equation_coefficients(missing_slot)
        s1, s2 = candidate.syndromes()
        recovered = bytearray(self._length)

        for col in range(self._length):
            # 方程 1（XOR）：c1 恒为 1。
            v_from_eq1 = s1[col]  # gf256_div(s1[col], c1)，c1 == 1
            if c2 != 0:
                # 方程 2（GF 加权）独立给出同一未知片的取值。
                v_from_eq2 = gf256_div(s2[col], c2)
                if v_from_eq1 != v_from_eq2:
                    return RepairResult(
                        RepairStatus.CONFLICT,
                        (),
                        (
                            f"列 {col}：两份校验对缺失片 "
                            f"{self.slot_name(missing_slot)} 的恢复结果不一致"
                            f"（{v_from_eq1} != {v_from_eq2}），"
                            "存在未知坏片，原条带保留"
                        ),
                    )
            else:
                # 缺失的是 P：GF 方程不含 P，其综合征必须独立为 0。
                if s2[col] != 0:
                    return RepairResult(
                        RepairStatus.CONFLICT,
                        (),
                        (
                            f"列 {col}：缺失片为 P，但 GF 校验综合征非 0，"
                            "存在未知坏片，原条带保留"
                        ),
                    )
            recovered[col] = v_from_eq1

        candidate._chunks[missing_slot] = bytes(recovered)
        return RepairResult(
            RepairStatus.REPAIRED,
            (missing_slot,),
            f"由两份校验交叉复核恢复缺失片 {self.slot_name(missing_slot)}",
        )

    def _repair_two_missing(
        self, candidate: "Stripe", slot_i: int, slot_j: int
    ) -> RepairResult:
        """恢复两个缺失片：逐字节列解 2x2 GF(256) 线性方程组。"""
        a, c = self._equation_coefficients(slot_i)
        b, d = self._equation_coefficients(slot_j)
        det = gf256_mul(a, d) ^ gf256_mul(b, c)
        if det == 0:
            raise StripeError(
                f"缺失片 {self.slot_name(slot_i)} 与 {self.slot_name(slot_j)} "
                "的系数矩阵奇异，无法恢复（请检查 GF 系数是否与 Q 的系数 1 冲突）"
            )
        # 逆元与字节列无关，预先算一次。
        inv_det = gf256_div(1, det)

        s1, s2 = candidate.syndromes()
        vi = bytearray(self._length)
        vj = bytearray(self._length)
        for col in range(self._length):
            rhs1, rhs2 = s1[col], s2[col]
            # Cramer 法则：
            # vi = (rhs1*d - b*rhs2) / det；vj = (a*rhs2 - rhs1*c) / det
            num_i = gf256_mul(rhs1, d) ^ gf256_mul(b, rhs2)
            num_j = gf256_mul(a, rhs2) ^ gf256_mul(rhs1, c)
            vi[col] = gf256_mul(num_i, inv_det)
            vj[col] = gf256_mul(num_j, inv_det)

        candidate._chunks[slot_i] = bytes(vi)
        candidate._chunks[slot_j] = bytes(vj)
        return RepairResult(
            RepairStatus.REPAIRED,
            (slot_i, slot_j),
            f"解 GF(256) 方程组恢复缺失片 "
            f"{self.slot_name(slot_i)}、{self.slot_name(slot_j)}",
        )

    def _repair_no_missing(self, candidate: "Stripe") -> RepairResult:
        """无缺失、承诺至多一片损坏：用所有字节列共同定位并纠正。"""
        s1, s2 = self.syndromes()
        if not any(s1) and not any(s2):
            return RepairResult(
                RepairStatus.HEALTHY,
                (),
                "两条校验在所有字节列上均通过，条带健康，无需修复",
            )

        # 逐列定位坏片，所有非零综合征列必须指向同一个槽位。
        voted_slot: Optional[int] = None
        first_bad_col = -1
        for col in range(self._length):
            if s1[col] == 0 and s2[col] == 0:
                continue
            if first_bad_col < 0:
                first_bad_col = col
            slot = self._locate_single_corruption(s1[col], s2[col])
            if slot is None:
                return RepairResult(
                    RepairStatus.CONFLICT,
                    (),
                    (
                        f"列 {col} 的综合征 (s1={s1[col]}, s2={s2[col]}) "
                        "不匹配任何单片损坏模式，原条带保留"
                    ),
                )
            if voted_slot is None:
                voted_slot = slot
            elif voted_slot != slot:
                return RepairResult(
                    RepairStatus.CONFLICT,
                    (),
                    (
                        f"不同字节列指向不同坏片：列 {first_bad_col} 指向 "
                        f"{self.slot_name(voted_slot)}，列 {col} 指向 "
                        f"{self.slot_name(slot)}，超出至多一片损坏承诺，"
                        "原条带保留"
                    ),
                )

        assert voted_slot is not None  # 存在非零综合征时必然投过票

        # 纠正：单片损坏时 s1 即“坏值 ^ 好值”，异或即可还原。
        stored = candidate._chunks[voted_slot]
        assert stored is not None
        corrected = bytearray(stored)
        for col in range(self._length):
            corrected[col] ^= s1[col]
        candidate._chunks[voted_slot] = bytes(corrected)
        return RepairResult(
            RepairStatus.REPAIRED,
            (voted_slot,),
            (
                f"所有字节列共同指认坏片 {self.slot_name(voted_slot)}，"
                "已按综合征纠正"
            ),
        )

    def _locate_single_corruption(self, s1: int, s2: int) -> Optional[int]:
        """根据单列综合征判断单片损坏的位置；无法匹配返回 None。

        设坏值 x 被改成 y，e = x ^ y（非 0）：
          - 数据片 D_k 损坏：(s1, s2) = (e, coeff_k * e)，比值 s2/s1 = coeff_k
          - P 损坏：           (s1, s2) = (e, 0)
          - Q 损坏：           (s1, s2) = (e, e)，比值 = 1
        """
        if s1 == 0:
            # 单片损坏且 s1 为 0 意味着 e = 0，即没有损坏；与非零 s2 矛盾。
            return None
        if s2 == 0:
            return self.p_slot
        ratio = gf256_div(s2, s1)
        if ratio == 1:
            return self.q_slot
        for slot, coeff in enumerate(self._coeffs):
            if coeff == ratio:
                return slot
        return None

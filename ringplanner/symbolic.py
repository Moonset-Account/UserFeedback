"""整数符号系数向量与符号执行。

每个槽位的值都表示为关于 ``n_slots`` 个输入槽变量 ``x_0..x_{n-1}`` 的
整数线性形式：``forms[i]`` 是长度 ``n`` 的系数元组，``forms[i][j]`` 为
``x_j`` 的整数系数。三种允许操作都是线性的：

* 循环移动 = 对槽位（即形式）做置换；
* 0/1 掩码 = 把被掩槽位的形式置零；
* 逐槽相加 = 对应系数逐分量整数相加。

全程使用 Python 任意精度整数，核对是精确的符号等式，而非采样近似。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence

from .model import OutputCheck, Production, Spec


@dataclass(frozen=True)
class SymVec:
    """长度 ``n`` 的符号向量；``forms[i]`` 是第 ``i`` 槽的线性系数元组。"""

    n: int
    forms: tuple[tuple[int, ...], ...]

    def __post_init__(self) -> None:
        if len(self.forms) != self.n:
            raise ValueError("SymVec: forms 长度必须等于 n_slots")
        for f in self.forms:
            if len(f) != self.n:
                raise ValueError("SymVec: 每个线性形式的系数长度必须等于 n_slots")

    @classmethod
    def identity(cls, n_slots: int) -> "SymVec":
        """根输入向量：槽 ``i`` 的形式就是变量 ``x_i``。"""
        forms = tuple(
            tuple(1 if i == j else 0 for j in range(n_slots))
            for i in range(n_slots)
        )
        return cls(n_slots, forms)

    @classmethod
    def zeros(cls, n_slots: int) -> "SymVec":
        return cls(n_slots, tuple((0,) * n_slots for _ in range(n_slots)))

    def rotated(self, effective_shift: int) -> "SymVec":
        """按约定 ``out[i] = in[(i-shift) mod n]`` 置换槽位形式。"""
        n = self.n
        s = effective_shift % n
        return SymVec(n, tuple(self.forms[(i - s) % n] for i in range(n)))

    def masked(self, bits: Sequence[int]) -> "SymVec":
        """逐槽乘 0/1 掩码。"""
        zero = (0,) * self.n
        return SymVec(
            self.n,
            tuple(self.forms[i] if bits[i] else zero for i in range(self.n)),
        )

    @staticmethod
    def add_many(vectors: Sequence["SymVec"]) -> "SymVec":
        """逐槽把多个符号向量的系数相加。"""
        if not vectors:
            raise ValueError("add_many 至少需要一个向量")
        n = vectors[0].n
        if any(v.n != n for v in vectors):
            raise ValueError("add_many 收到不同长度的向量")
        forms: list[tuple[int, ...]] = []
        for i in range(n):
            forms.append(
                tuple(sum(v.forms[i][j] for v in vectors) for j in range(n))
            )
        return SymVec(n, tuple(forms))

    def slot_is_zero(self, slot: int) -> bool:
        return all(c == 0 for c in self.forms[slot])


def eval_symbolic_production(
    p: Production, env: Mapping[str, SymVec], spec: Spec
) -> SymVec:
    """在符号环境中执行一条已拓扑排序的产生式。"""
    n = spec.n_slots
    if p.kind == "rotate":
        assert p.key is not None
        key = spec.key_by_name[p.key]
        return env[p.refs[0]].rotated(key.effective_shift(n))
    if p.kind == "mask":
        assert p.mask is not None
        return env[p.refs[0]].masked(p.mask)
    return SymVec.add_many([env[r] for r in p.refs])


def run_symbolic(spec: Spec, steps: Sequence[Production]) -> dict[str, SymVec]:
    """从根输入的恒等符号向量出发，按给定顺序执行产生式，返回命名环境。

    环境始终包含根输入名与每个已执行产生式的目标名。调用方需保证
    ``steps`` 已按依赖拓扑排序。
    """
    env: dict[str, SymVec] = {spec.input_name: SymVec.identity(spec.n_slots)}
    for p in steps:
        env[p.target] = eval_symbolic_production(p, env, spec)
    return env


@dataclass(frozen=True)
class OutputCheckResult:
    """单条公开输出的符号核对结果。"""

    check: OutputCheck
    actual: tuple[int, ...]
    ok: bool


@dataclass(frozen=True)
class ContractReport:
    """整个契约的符号核对报告。"""

    ok: bool
    check_results: tuple[OutputCheckResult, ...]
    problems: tuple[str, ...]

    @property
    def mismatches(self) -> tuple[OutputCheckResult, ...]:
        return tuple(r for r in self.check_results if not r.ok)


def check_symbolic_contract(
    spec: Spec, env: Mapping[str, SymVec]
) -> ContractReport:
    """核对所有公开输出等式，并要求各结果向量的其余槽位符号为零。"""
    problems: list[str] = []
    results: list[OutputCheckResult] = []

    # 按目标向量分组；同一目标的输出槽集合即“允许非零槽”。
    by_target: dict[str, list[OutputCheck]] = {}
    for o in spec.outputs:
        by_target.setdefault(o.target, []).append(o)

    for target, checks in by_target.items():
        vec = env.get(target)
        if vec is None:
            problems.append(f"契约目标 {target!r} 不在计划产出的命名项中")
            for o in checks:
                results.append(OutputCheckResult(o, (), False))
            continue

        declared_slots = {o.slot for o in checks}
        for o in checks:
            actual = vec.forms[o.slot]
            expected = tuple(o.coefficients)
            ok = actual == expected
            results.append(OutputCheckResult(o, actual, ok))
            if not ok:
                problems.append(
                    f"公开输出 {target}[{o.slot}] 的符号线性和为 "
                    f"{_fmt_form(actual)}，与约定 {_fmt_form(expected)} 不一致"
                )

        for s in range(spec.n_slots):
            if s in declared_slots:
                continue
            if not vec.slot_is_zero(s):
                problems.append(
                    f"结果向量 {target!r} 的非公开槽 {s} 必须符号为零，"
                    f"实际线性形式为 {_fmt_form(vec.forms[s])}"
                )

    return ContractReport(
        ok=not problems,
        check_results=tuple(results),
        problems=tuple(problems),
    )


def _fmt_form(form: Sequence[int]) -> str:
    """把系数元组格式化为紧凑线性式，便于错误信息阅读。"""
    terms = [f"{c}*x{j}" for j, c in enumerate(form) if c != 0]
    return " + ".join(terms) if terms else "0"

"""用合成明文对计划序列做具体整数复算。

符号核对保证“对任意输入向量”成立；本模块提供题面要求的第二条证据链：
给定一份本地合成明文（普通 Python 整数向量），按计划的执行序列逐步复算，
并直接比对每个公开输出槽的数值与约定线性和、其余槽是否为 0。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence

from .model import OutputCheck, Production, Spec
from .planner_types import PlanLike  # 仅用于类型提示，避免循环导入


def rotate_vector(values: Sequence[int], effective_shift: int) -> list[int]:
    """具体向量循环移动，约定与符号层一致：``out[i]=in[(i-shift) mod n]``。"""
    n = len(values)
    s = effective_shift % n
    return [int(values[(i - s) % n]) for i in range(n)]


def mask_vector(values: Sequence[int], bits: Sequence[int]) -> list[int]:
    return [int(v) * int(b) for v, b in zip(values, bits)]


def add_vectors(vectors: Sequence[Sequence[int]]) -> list[int]:
    n = len(vectors[0])
    return [sum(int(v[i]) for v in vectors) for i in range(n)]


def concrete_env(spec: Spec, plaintext: Sequence[int]) -> dict[str, list[int]]:
    """构造根输入命名环境并校验明文长度。"""
    pt = list(plaintext)
    if len(pt) != spec.n_slots:
        raise ValueError(
            f"合成明文长度 {len(pt)} 与 n_slots={spec.n_slots} 不一致"
        )
    return {spec.input_name: [int(x) for x in pt]}


def eval_concrete_production(
    p: Production, env: Mapping[str, Sequence[int]], spec: Spec
) -> list[int]:
    if p.kind == "rotate":
        assert p.key is not None
        key = spec.key_by_name[p.key]
        return rotate_vector(env[p.refs[0]], key.effective_shift(spec.n_slots))
    if p.kind == "mask":
        assert p.mask is not None
        return mask_vector(env[p.refs[0]], p.mask)
    return add_vectors([env[r] for r in p.refs])


def execute_steps(
    spec: Spec,
    steps: Sequence[Production],
    env: Mapping[str, Sequence[int]],
) -> dict[str, list[int]]:
    """按给定（已拓扑排序的）序列执行产生式，返回完整命名环境。

    不会修改传入的环境；根向量与所有中间项都在返回环境中。
    """
    out: dict[str, list[int]] = {name: [int(x) for x in vec] for name, vec in env.items()}
    for p in steps:
        out[p.target] = eval_concrete_production(p, out, spec)
    return out


@dataclass(frozen=True)
class ConcreteCheckResult:
    check: OutputCheck
    expected: int
    actual: int
    ok: bool


@dataclass(frozen=True)
class ConcreteReport:
    """一份合成明文上的具体复算报告。"""

    plaintext: tuple[int, ...]
    env: dict[str, list[int]]
    check_results: tuple[ConcreteCheckResult, ...]
    zero_violations: tuple[str, ...]
    ok: bool

    def output_value(self, target: str, slot: int) -> int:
        return self.env[target][slot]


@dataclass(frozen=True)
class ReplayResult:
    """``replay_plan`` 的结果：执行环境与逐契约核对报告。"""

    plan: "PlanLike"
    plaintext: tuple[int, ...]
    env: dict[str, list[int]]
    report: ConcreteReport

    @property
    def ok(self) -> bool:
        return self.report.ok


def verify_plaintext(
    spec: Spec,
    steps: Sequence[Production],
    plaintext: Sequence[int],
) -> ConcreteReport:
    """执行序列并用合成明文核对全部契约（含其余槽为零）。"""
    pt = tuple(int(x) for x in plaintext)
    env = execute_steps(spec, steps, concrete_env(spec, pt))

    results: list[ConcreteCheckResult] = []
    zero_violations: list[str] = []
    by_target: dict[str, list[OutputCheck]] = {}
    for o in spec.outputs:
        by_target.setdefault(o.target, []).append(o)

    for target, checks in by_target.items():
        vec = env[target]
        declared = {o.slot for o in checks}
        for o in checks:
            expected = sum(c * pt[j] for j, c in enumerate(o.coefficients))
            actual = vec[o.slot]
            results.append(
                ConcreteCheckResult(
                    check=o, expected=expected, actual=actual, ok=expected == actual
                )
            )
        for s in range(spec.n_slots):
            if s not in declared and vec[s] != 0:
                zero_violations.append(
                    f"{target}[{s}] 应为零，合成明文复算得到 {vec[s]}"
                )

    ok = all(r.ok for r in results) and not zero_violations
    return ConcreteReport(
        plaintext=pt,
        env=env,
        check_results=tuple(results),
        zero_violations=tuple(zero_violations),
        ok=ok,
    )


def replay_plan(plan: "PlanLike", plaintext: Sequence[int]) -> ReplayResult:
    """用合成明文复算一个已生成的 :class:`ringplanner.planner.Plan`。"""
    report = verify_plaintext(plan.spec, plan.steps, plaintext)
    return ReplayResult(
        plan=plan,
        plaintext=tuple(int(x) for x in plaintext),
        env=report.env,
        report=report,
    )

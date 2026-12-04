"""本地合成数据与随机可解规格生成器（仅用标准库 random）。

用途：
* :func:`synthetic_plaintext` 生成可用于复算的合成明文向量；
* :func:`random_circuit_spec` 随机生成一条“已知可解电路”的规格，
  并注入可选替代实现/诱饵候选，供属性测试与交错情况验证。

所有数据都在本地进程内生成，不访问网络、不读取任何凭据。
"""

from __future__ import annotations

import random
from typing import Any, Sequence

from .model import Spec, spec_from_dict
from .symbolic import SymVec


def synthetic_plaintext(
    n_slots: int,
    *,
    kind: str = "random",
    seed: int | None = None,
) -> list[int]:
    """生成长度 ``n_slots`` 的合成整数明文。

    kind:
      * ``"random"``：``[-9, 9]`` 均匀随机小整数（默认，``seed`` 可复现）；
      * ``"group"``：结构化分组数据 ``[10, 20, 30, ...]``；
      * ``"edge"``：边界值（0、1、-1、大整数及其负数交替）。
    """
    if n_slots < 1:
        raise ValueError("n_slots 必须 >= 1")
    if kind == "random":
        rng = random.Random(seed)
        return [rng.randint(-9, 9) for _ in range(n_slots)]
    if kind == "group":
        return [10 * (i + 1) for i in range(n_slots)]
    if kind == "edge":
        edge_values = [0, 1, -1, 2**30, -(2**30), 2**31 - 1, -(2**31)]
        return [edge_values[i % len(edge_values)] for i in range(n_slots)]
    raise ValueError(f"未知合成数据 kind={kind!r}")


def _random_mask(rng: random.Random, n: int) -> list[int]:
    while True:
        bits = [rng.randint(0, 1) for _ in range(n)]
        if sum(bits) >= 1:
            return bits


def random_circuit_spec(
    seed: int,
    *,
    n_slots: int | None = None,
    max_productions: int = 12,
    inject_alternatives: bool = True,
) -> Spec:
    """生成一个保证存在合法计划的随机规格。

    生成过程直接在符号层构造一条候选电路，并把其最终向量的全部非零槽
    反推为公开输出契约（因此该电路本身一定满足契约）。随后在不超过
    ``max_productions`` 的前提下追加死分支诱饵与同目标替代实现，
    以考验规划器的穷举与最优性。
    """
    rng = random.Random(seed)
    n = n_slots if n_slots is not None else rng.randint(2, 8)
    if not 1 <= max_productions <= 12:
        raise ValueError("max_productions 必须在 1..12 之间")

    shifts = [s for s in range(-(n - 1), n) if s != 0]
    rng.shuffle(shifts)
    n_keys = rng.randint(2, min(4, len(shifts)))
    key_shifts = shifts[:n_keys]
    keys = [{"name": f"K_{s:+d}", "shift": s} for s in key_shifts]
    key_names = [k["name"] for k in keys]

    productions: list[dict[str, Any]] = []
    sym_env: dict[str, SymVec] = {"ct": SymVec.identity(n)}
    available: list[str] = ["ct"]
    # 目标的规范创建顺序：保证每条电路/替代产生式只引用更早的命名项，
    # 从而合成规格在名称层面也满足题面“依赖无环”前提。
    target_order: dict[str, int] = {"ct": 0}
    pid_counter = 0

    def new_pid() -> str:
        nonlocal pid_counter
        pid_counter += 1
        return f"c{pid_counter:02d}"

    def register_target(name: str) -> None:
        if name not in target_order:
            target_order[name] = len(target_order)

    n_steps = rng.randint(3, 8)
    final_target: str | None = None
    for step in range(n_steps):
        pid = new_pid()
        target = f"v{pid_counter}"
        # 第一步只允许在根向量上做 mask/rotate，保证引用闭合。
        if step == 0:
            kind = rng.choice(["mask", "rotate"])
        else:
            kind = rng.choice(["mask", "rotate", "add"])

        if kind == "mask":
            bits = _random_mask(rng, n)
            ref = rng.choice(available)
            productions.append(
                {"id": pid, "target": target, "op": "mask",
                 "refs": [ref], "mask": bits}
            )
            sym_env[target] = sym_env[ref].masked(bits)
        elif kind == "rotate":
            key = rng.choice(key_names)
            shift = next(k["shift"] for k in keys if k["name"] == key)
            ref = rng.choice(available)
            productions.append(
                {"id": pid, "target": target, "op": "rotate",
                 "refs": [ref], "key": key}
            )
            sym_env[target] = sym_env[ref].rotated(shift % n)
        else:
            k_refs = rng.randint(2, min(3, len(available)))
            refs = rng.sample(available, k_refs)
            productions.append(
                {"id": pid, "target": target, "op": "add", "refs": refs}
            )
            sym_env[target] = SymVec.add_many([sym_env[r] for r in refs])

        available.append(target)
        register_target(target)
        final_target = target

    # 选一个至少有一个非零槽的产物作为契约结果；否则补一个保留槽 0 的 mask。
    assert final_target is not None
    if all(sym_env[final_target].slot_is_zero(s) for s in range(n)):
        pid = new_pid()
        target = f"v{pid_counter}"
        bits = [1] + [0] * (n - 1)
        productions.append(
            {"id": pid, "target": target, "op": "mask", "refs": ["ct"], "mask": bits}
        )
        sym_env[target] = sym_env["ct"].masked(bits)
        available.append(target)
        register_target(target)
        final_target = target

    final_vec = sym_env[final_target]
    outputs: list[dict[str, Any]] = []
    for s in range(n):
        form = final_vec.forms[s]
        if any(c != 0 for c in form):
            outputs.append(
                {"target": final_target, "slot": s, "coefficients": list(form)}
            )
    if not outputs:  # 理论上不会到达（上面已保证非零）
        outputs.append({"target": final_target, "slot": 0,
                        "coefficients": list(final_vec.forms[0])})

    # 追加诱饵/替代，直到候选数上限。
    while len(productions) < max_productions:
        mode = rng.choice(["decoy", "alt"]) if inject_alternatives else ["decoy"]
        pid = new_pid()
        if mode == "alt" and len(productions) >= 1:
            # 为某个已有目标追加一个不同实现（可能可行也可能是错误实现）。
            old = rng.choice(productions)
            target = old["target"]
            target_rank = target_order.get(target, len(target_order))
            # 只引用规范顺序更早的命名项，杜绝自环与名称层环。
            eligible = [r for r in available if target_order.get(r, 0) < target_rank]
            if not eligible:
                eligible = ["ct"]
            kind = rng.choice(["mask", "rotate", "add"])
            if kind == "add" and len(eligible) < 2:
                kind = rng.choice(["mask", "rotate"])
            item: dict[str, Any] = {"id": pid, "target": target, "op": kind}
            if kind == "mask":
                bits = _random_mask(rng, n)
                item.update(refs=[rng.choice(eligible)], mask=bits)
            elif kind == "rotate":
                item.update(refs=[rng.choice(eligible)], key=rng.choice(key_names))
            else:
                k_refs = rng.randint(2, min(3, len(eligible)))
                item.update(refs=rng.sample(eligible, k_refs))
            productions.append(item)
        else:
            # 死分支诱饵：新目标，不被任何步骤引用。
            target = f"d{pid_counter}"
            kind = rng.choice(["mask", "rotate"])
            if kind == "mask":
                productions.append(
                    {"id": pid, "target": target, "op": "mask",
                     "refs": ["ct"], "mask": _random_mask(rng, n)}
                )
            else:
                productions.append(
                    {"id": pid, "target": target, "op": "rotate",
                     "refs": ["ct"], "key": rng.choice(key_names)}
                )

    spec_dict: dict[str, Any] = {
        "name": f"random-circuit-seed-{seed}",
        "n_slots": n,
        "input": "ct",
        "rotation_keys": keys,
        "productions": productions,
        "outputs": outputs,
    }
    return spec_from_dict(spec_dict)

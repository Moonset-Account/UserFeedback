"""操作序列的独立执行与安全校验。

模拟器与规划器互不共享搜索逻辑，只依据机器语义执行操作，因此可以作为
规划结果的独立验收手段。每执行一条操作产生一个快照，校验：

1. 实际权限始终落在“新旧权限并集”内；
2. 持续可读的 (线程, 页组) 对在每个快照（含初始态）都可读；
3. 钉住的页组从不换键；
4. 终态分配/寄存器精确实现目标矩阵。
"""

from .model import (
    NUM_KEYS,
    NONE,
    READ,
    WRITE,
    Prepared,
    prepare,
    normalize_perm,
    SafetyViolation,
)

_PERM_MASK = {NONE: 1, READ: 2, WRITE: 4}
_READABLE = 2 | 4


def _snapshot(prep, alloc, regs):
    """计算当前每个 (线程, 页组) 的实际权限（位掩码与符号）。"""
    eff_mask, eff_perm = {}, {}
    for gi, g in enumerate(prep.groups):
        k = alloc[gi]
        for t in prep.threads:
            p = regs[(t, k)]
            eff_perm[(t, g)] = p
            eff_mask[(t, g)] = _PERM_MASK[p]
    return eff_mask, eff_perm


def _check_snapshot(prep, alloc, regs, step_index):
    eff_mask, eff_perm = _snapshot(prep, alloc, regs)
    for pair, mask in eff_mask.items():
        if mask & prep.allowed_mask[pair] == 0:
            t, g = pair
            raise SafetyViolation(
                f"步骤 {step_index}：线程 {t!r} 对页组 {g!r} 的实际权限 "
                f"{eff_perm[pair]} 超出新旧权限并集 "
                f"(允许掩码 {prep.allowed_mask[pair]:#b})"
            )
    for t, g in prep.require_read:
        if eff_mask[(t, g)] & _READABLE == 0:
            raise SafetyViolation(
                f"步骤 {step_index}：持续可读要求被破坏，线程 {t!r} "
                f"对页组 {g!r} 当前权限为 {eff_perm[(t, g)]}"
            )
    return eff_perm


def simulate(spec, operations):
    """执行并校验操作序列，返回逐步快照与终态核对结果。

    参数:
        spec:       原始输入 dict 或 ``prepare()`` 的结果
        operations: 规划器生成的操作列表
    返回:
        dict，含 initial / steps（每个操作后的快照）/ final / target_ok
    异常:
        InvalidSpec:    输入不合法
        SafetyViolation: 某一步违反安全不变量
    """
    prep = spec if isinstance(spec, Prepared) else prepare(spec)

    alloc = tuple(prep.current_alloc)
    regs = {
        (t, k): prep.current_regs[(t, k)]
        for t in prep.threads for k in range(NUM_KEYS)
    }

    # 初始快照（步骤 0）也必须满足全部约束
    initial_perm = _check_snapshot(prep, alloc, regs, 0)
    steps = [{
        "step": 0,
        "op": None,
        "allocation": {prep.groups[i]: alloc[i] for i in range(prep.n_groups)},
        "registers": {
            t: {k: regs[(t, k)] for k in range(NUM_KEYS)}
            for t in prep.threads
        },
        "effective": {
            f"{t}|{g}": initial_perm[(t, g)]
            for t in prep.threads for g in prep.groups
        },
    }]

    for idx, op in enumerate(operations, start=1):
        kind = op.get("op")
        if kind == "set_register":
            t, k, p = op.get("thread"), op.get("key"), op.get("perm")
            if (t, k) not in regs:
                raise SafetyViolation(f"步骤 {idx}：set_register 目标非法 {op}")
            p = normalize_perm(p)
            regs[(t, k)] = p
        elif kind == "swap_key":
            g = op.get("group")
            if g not in prep.groups:
                raise SafetyViolation(f"步骤 {idx}：未知页组 {g!r}")
            gi = prep.group_index(g)
            old_key, new_key = op.get("old_key"), op.get("new_key")
            if alloc[gi] != old_key:
                raise SafetyViolation(
                    f"步骤 {idx}：页组 {g!r} 当前挂在键 {alloc[gi]}，"
                    f"操作却声称旧键为 {old_key}"
                )
            if g in prep.pinned:
                raise SafetyViolation(
                    f"步骤 {idx}：页组 {g!r} 被钉住，禁止换键"
                )
            if not (isinstance(new_key, int) and 0 <= new_key < NUM_KEYS):
                raise SafetyViolation(f"步骤 {idx}：目的键非法 {new_key!r}")
            alloc = tuple(
                new_key if i == gi else kk for i, kk in enumerate(alloc)
            )
        else:
            raise SafetyViolation(f"步骤 {idx}：未知操作类型 {kind!r}")

        eff_perm = _check_snapshot(prep, alloc, regs, idx)
        steps.append({
            "step": idx,
            "op": dict(op),
            "allocation": {prep.groups[i]: alloc[i] for i in range(prep.n_groups)},
            "registers": {
                t: {k: regs[(t, k)] for k in range(NUM_KEYS)}
                for t in prep.threads
            },
            "effective": {
                f"{t}|{g}": eff_perm[(t, g)]
                for t in prep.threads for g in prep.groups
            },
        })

    # 终态核对：实际权限必须逐格等于目标矩阵
    _, final_perm = _snapshot(prep, alloc, regs)
    target_ok = all(
        final_perm[(t, g)] == prep.target_matrix[(t, g)]
        for t in prep.threads for g in prep.groups
    )
    if not target_ok:
        mismatches = [
            (t, g, final_perm[(t, g)], prep.target_matrix[(t, g)])
            for t in prep.threads for g in prep.groups
            if final_perm[(t, g)] != prep.target_matrix[(t, g)]
        ]
        raise SafetyViolation(f"终态未实现目标矩阵，不匹配项：{mismatches}")

    return {
        "initial": steps[0],
        "steps": steps,
        "final": steps[-1],
        "target_ok": target_ok,
        "n_operations": len(operations),
        "n_swaps": sum(1 for op in operations if op["op"] == "swap_key"),
    }

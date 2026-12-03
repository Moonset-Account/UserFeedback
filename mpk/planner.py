"""最小换键次数的迁移规划器。

搜索思想
--------
把“每个页组挂在哪个键上”的分配作为状态（长度 n<=8 的元组，每维 4
个取值，状态数至多 4^8=65536）。一次换键操作恰好改变一个页组的键，
对应状态图中的一条单位边，因此在该图上做 BFS 得到的路径天然具有
**最少换键次数**。

线程寄存器不是搜索状态：对给定分配，某个键 k 上各线程允许的寄存器值
等于挂在 k 上所有页组“允许集合（新旧权限并集）”的交集；只要交集非
空、且持续可读对在该键上不允许取禁止档，分配就是可栖息的。寄存器可以
随时（0 次换键代价）在允许集合内重调，所以交换页组前先放松目的键、
交换后再收紧，整个过程的每一步实际权限都不会越过新旧权限的并集。
"""

from collections import deque

from .model import (
    NUM_KEYS,
    NONE,
    READ,
    WRITE,
    Prepared,
    prepare,
)

_MASK_TO_PERM = {1: NONE, 2: READ, 4: WRITE}
_PERM_MASK = {NONE: 1, READ: 2, WRITE: 4}
_READABLE = 2 | 4  # 只读或读写都满足“可读”


def _key_feasibility(prep, alloc):
    """计算给定分配下每个 (线程, 键) 可取寄存器值的位掩码交集。

    返回 dict[(thread, key)] -> mask；空掩码（0）表示该分配不可栖息。
    没有挂任何页组的键对所有线程返回全掩码（可自由设置，不受约束）。
    """
    n = prep.n_groups
    groups = prep.groups
    feas = {
        (t, k): 7 for t in prep.threads for k in range(NUM_KEYS)
    }
    for gi in range(n):
        k = alloc[gi]
        g = groups[gi]
        for t in prep.threads:
            feas[(t, k)] &= prep.allowed_mask[(t, g)]
    # 持续可读约束：承载了持续可读页组的键，对相应线程不允许禁止档
    for t, g in prep.require_read:
        k = alloc[prep.group_index(g)]
        feas[(t, k)] &= _READABLE
    return feas


def _is_inhabitable(feas):
    return all(m != 0 for m in feas.values())


def _target_signatures(prep):
    """目标矩阵的列签名：同签名页组在目标态可共享一个键。"""
    sigs = []
    for g in prep.groups:
        sigs.append(tuple(prep.target_matrix[(t, g)] for t in prep.threads))
    return sigs


def _allocation_realizes_target(prep, alloc, sigs):
    """该分配能否通过寄存器设置精确实现目标矩阵。"""
    groups = prep.groups
    # 同一键上的页组必须目标列完全一致
    seen = {}
    for gi, k in enumerate(alloc):
        if k in seen and seen[k] != sigs[gi]:
            return False
        seen[k] = sigs[gi]
    # 每个被使用的键，对各线程的目标权限必须落在允许集合内
    feas = _key_feasibility(prep, alloc)
    for k in range(NUM_KEYS):
        members = [gi for gi, kk in enumerate(alloc) if kk == k]
        if not members:
            continue
        gi = members[0]
        g = groups[gi]
        for t in prep.threads:
            want = _PERM_MASK[prep.target_matrix[(t, g)]]
            if feas[(t, k)] & want == 0:
                return False
    return True


def _pick_register(allowed_mask, current_perm, final_perm):
    """在允许集合内挑选寄存器值。

    优先级：保持当前值 -> 直接取终值 -> 只读 -> 读写 -> 禁止。
    持续可读场景下调用方保证允许集合不含禁止档。
    """
    for cand in (current_perm, final_perm, READ, WRITE, NONE):
        if allowed_mask & _PERM_MASK[cand]:
            return cand
    raise RuntimeError("允许集合为空，理论上不应发生")  # pragma: no cover


def plan_transition(spec):
    """生成达到新策略且页组换键次数最少的操作序列。

    返回 dict：
      status:
        "invalid_input"      输入结构/范围不合法（同时带 error 字段）
        "unrepresentable"    终态在 4 键机器上无法表示
        "unreachable"        终态可表示，但不存在安全过渡（带 reason）
        "reachable"          找到安全序列（带 operations 等字段）
      可达时另有：
        operations:      操作列表，元素为
                         {"op": "set_register", "thread", "key", "perm"}
                         {"op": "swap_key", "group", "old_key", "new_key"}
        swap_count:      页组换键总次数（最小）
        register_writes: 寄存器调整次数
        final_allocation / final_registers: 终态
    """
    if not isinstance(spec, Prepared):
        try:
            prep = prepare(spec)
        except Exception as exc:  # 规范化失败统一归入 invalid_input
            return {"status": "invalid_input", "error": str(exc)}
    else:
        prep = spec

    # ---- 前置检查 1：初始态本身必须满足持续可读要求 ----
    for t, g in prep.require_read:
        if prep.initial_mask[(t, g)] & _READABLE == 0:
            return {
                "status": "unreachable",
                "reason": f"初始态中线程 {t!r} 对页组 {g!r} 已不可读，"
                          "无法满足持续可读",
                "swap_count": None,
            }

    # ---- 前置检查 2：目标态必须满足持续可读要求 ----
    for t, g in prep.require_read:
        if prep.target_mask[(t, g)] & _READABLE == 0:
            return {
                "status": "unreachable",
                "reason": f"目标态中线程 {t!r} 对页组 {g!r} 不可读，"
                          "与持续可读要求冲突",
                "swap_count": None,
            }

    # ---- 前置检查 3：目标矩阵在 4 键机器上是否可表示 ----
    sigs = _target_signatures(prep)
    distinct_cols = len(set(sigs))
    if distinct_cols > NUM_KEYS:
        return {
            "status": "unrepresentable",
            "reason": f"目标矩阵有 {distinct_cols} 种不同的权限列，"
                      f"超过可用保护键数 {NUM_KEYS}（共享键的页组权限列必须一致）",
            "distinct_columns": distinct_cols,
        }

    # ---- 前置检查 4：显式目标分配的自洽性与钉住约束 ----
    if prep.target_alloc is not None:
        ta = prep.target_alloc
        col_by_key = {}
        for gi, k in enumerate(ta):
            if k in col_by_key and col_by_key[k] != sigs[gi]:
                return {
                    "status": "unrepresentable",
                    "reason": "显式目标分配让权限列不同的页组共享了同一个键",
                }
            col_by_key[k] = sigs[gi]
        for g in prep.pinned:
            gi = prep.group_index(g)
            if ta[gi] != prep.current_alloc[gi]:
                return {
                    "status": "unreachable",
                    "reason": f"页组 {g!r} 被钉住在键 {prep.current_alloc[gi]}，"
                              f"但显式目标分配要求换到键 {ta[gi]}",
                    "swap_count": None,
                }
        if not _allocation_realizes_target(prep, ta, sigs):
            return {
                "status": "unrepresentable",
                "reason": "显式目标分配无法在并集约束内实现目标权限矩阵",
            }

    start = prep.current_alloc
    start_feas = _key_feasibility(prep, start)
    if not _is_inhabitable(start_feas):
        # 正常输入下初始寄存器已栖息；此分支防御性保留
        return {
            "status": "unreachable",
            "reason": "初始分配在并集/持续可读约束下不可栖息",
            "swap_count": None,
        }

    def is_goal(alloc):
        if prep.target_alloc is not None:
            return alloc == prep.target_alloc
        return _allocation_realizes_target(prep, alloc, sigs)

    # ---- BFS：节点=分配，边=一次换键 ----
    # 注意：起点本身也可能是“中转分配”（例如钉住页组与可移动页组共键，
    # 需要先把可移动页组搬出去），因此每个出队节点（含起点）都要完整
    # 展开邻居；是否为目标只用于提前终止。
    parents = {start: None}   # alloc -> (prev_alloc, (group_index, new_key))
    queue = deque([start])
    goal_alloc = start if is_goal(start) else None
    while queue and goal_alloc is None:
        alloc = queue.popleft()
        for gi in range(prep.n_groups):
            g = prep.groups[gi]
            if g in prep.pinned:
                continue
            old_key = alloc[gi]
            for new_key in range(NUM_KEYS):
                if new_key == old_key:
                    continue
                cand = list(alloc)
                cand[gi] = new_key
                cand = tuple(cand)
                if cand in parents:
                    continue
                feas = _key_feasibility(prep, cand)
                if not _is_inhabitable(feas):
                    continue
                parents[cand] = (alloc, (gi, new_key))
                queue.append(cand)
                if is_goal(cand):
                    goal_alloc = cand
                    break
            if goal_alloc is not None:
                break

    if goal_alloc is None:
        used_keys = len(set(start))
        reason = "并集/持续可读约束下不存在安全过渡"
        if used_keys == NUM_KEYS:
            reason = (
                "全部保护键均被占用且任两个页组都无法安全共键，"
                "没有空闲键可做周转，形成换键死锁"
            )
        return {
            "status": "unreachable",
            "reason": reason,
            "swap_count": None,
        }

    # ---- 回溯路径 ----
    path_moves = []  # (group_index, old_key, new_key)，按执行顺序
    cur = goal_alloc
    while parents[cur] is not None:
        prev, (gi, new_key) = parents[cur]
        path_moves.append((gi, prev[gi], new_key))
        cur = prev
    path_moves.reverse()

    operations, final_regs, reg_writes = _build_operations(
        prep, goal_alloc, path_moves, sigs
    )

    return {
        "status": "reachable",
        "operations": operations,
        "swap_count": len(path_moves),
        "register_writes": reg_writes,
        "final_allocation": {
            prep.groups[gi]: goal_alloc[gi] for gi in range(prep.n_groups)
        },
        "final_registers": {
            t: {k: final_regs[(t, k)] for k in range(NUM_KEYS)}
            for t in prep.threads
        },
    }


def _build_operations(prep, goal_alloc, path_moves, sigs):
    """把 BFS 路径具体化为“先放松寄存器 -> 换键 -> 终态收紧”的操作。

    返回 (operations, final_registers, register_writes)。
    """
    operations = []
    regs = {
        (t, k): prep.current_regs[(t, k)]
        for t in prep.threads for k in range(NUM_KEYS)
    }
    alloc = tuple(prep.current_alloc)

    # 终态各键的目标寄存器（同一键上的页组目标列一致，取任一成员即可）
    final_key_perm = {}
    members_by_key = {}
    for gi, k in enumerate(goal_alloc):
        members_by_key.setdefault(k, []).append(gi)
    for k, members in members_by_key.items():
        g = prep.groups[members[0]]
        final_key_perm[k] = {
            t: prep.target_matrix[(t, g)] for t in prep.threads
        }

    def write_register(t, k, perm):
        if regs[(t, k)] == perm:
            return
        operations.append({
            "op": "set_register", "thread": t, "key": k, "perm": perm,
        })
        regs[(t, k)] = perm

    for gi, old_key, new_key in path_moves:
        g = prep.groups[gi]
        # 1) 换键前：把目的键各线程的寄存器调到“本页组允许、且目的键
        #    现有成员也允许”的值（先放松，必要时放宽权限）。
        for t in prep.threads:
            allowed = prep.allowed_mask[(t, g)]
            for other_gi, kk in enumerate(alloc):
                if kk == new_key:
                    allowed &= prep.allowed_mask[(t, prep.groups[other_gi])]
            if (t, g) in prep.require_read:
                allowed &= _READABLE
            final_perm = final_key_perm.get(new_key, {}).get(t, regs[(t, new_key)])
            chosen = _pick_register(allowed, regs[(t, new_key)], final_perm)
            write_register(t, new_key, chosen)
        # 2) 原子换键：该步页组的实际权限就是上面设置好的目的键寄存器，
        #    已保证落在并集内；持续可读对已排除禁止档。
        operations.append({
            "op": "swap_key", "group": g,
            "old_key": old_key, "new_key": new_key,
        })
        alloc = tuple(
            new_key if i == gi else k for i, k in enumerate(alloc)
        )

    # 3) 到达目标分配后，把每个在用键收紧到目标权限
    for k in range(NUM_KEYS):
        if k not in members_by_key:
            continue
        for t in prep.threads:
            write_register(t, k, final_key_perm[k][t])

    reg_writes = sum(1 for op in operations if op["op"] == "set_register")
    return operations, regs, reg_writes

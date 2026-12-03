"""MPK 抽象机器模型与输入规范化。

机器约定（题面）：
- 共 ``NUM_KEYS`` 个内存保护键（默认 4），键编号 0..NUM_KEYS-1。
- 每个页组同一时刻只挂一个键；多个页组可挂同一个键（共享键的寄存器
  约束对这些页组同时生效）。
- 每个线程对每个键的寄存器取值为：禁止 / 只读 / 读写。
- 线程对页组的“实际权限”等于该线程对页组所挂键的寄存器值。

权限用三档离散量表示：``NONE``（禁止）、``READ``（只读）、``WRITE``
（读写，读写隐含可读）。
"""

from dataclasses import dataclass, field

NUM_KEYS = 4
MAX_GROUPS = 8

# 权限三档（对外的规范取值）
NONE = "N"
READ = "R"
WRITE = "W"

# 内部用位掩码，便于做“并集 / 交集”集合运算
_MASK = {NONE: 1, READ: 2, WRITE: 4}
PERM_MASK = _MASK  # 公开别名，供测试与外部工具复用
READABLE_MASK = 2 | 4  # 只读/读写均满足“可读”

_ALIASES = {
    "N": NONE, "NONE": NONE, "NO": NONE, "0": NONE, "禁止": NONE,
    "R": READ, "READ": READ, "RO": READ, "1": READ, "只读": READ,
    "W": WRITE, "WRITE": WRITE, "RW": WRITE, "R/W": WRITE,
    "2": WRITE, "读写": WRITE,
}


def perm_mask(perm):
    """单个权限 -> 位掩码。"""
    return _MASK[normalize_perm(perm)]


def normalize_perm(perm):
    """把各种写法（``N/R/W``、小写、中文等）规范成 ``N/R/W``。"""
    if not isinstance(perm, str):
        raise InvalidSpec(f"权限必须是字符串，收到 {perm!r}")
    key = perm.strip().upper()
    if key not in _ALIASES:
        raise InvalidSpec(f"未知权限 {perm!r}，允许 N(禁止)/R(只读)/W(读写)")
    return _ALIASES[key]


class InvalidSpec(ValueError):
    """输入规格本身不合法（结构/范围错误）。"""


class SafetyViolation(RuntimeError):
    """操作序列在某一步违反了安全不变量。"""


@dataclass
class Prepared:
    """规范化后的完整输入（内部表示，也作为公开的检查结果对象）。"""

    threads: list                      # 线程 id 列表（保留输入顺序）
    groups: list                       # 页组 id 列表
    current_alloc: tuple               # (group -> key)，下标与 groups 对齐
    current_regs: dict                 # (thread, key) -> 权限 N/R/W
    target_matrix: dict                # (thread, group) -> 权限
    target_alloc: tuple | None         # 显式目标分配，None 表示由编排器选择
    pinned: frozenset                  # 暂时不能换键的页组
    require_read: frozenset            # 必须持续可读的 (thread, group) 对
    # 每个 (thread, group) 迁移期间允许出现的权限集合（新旧并集），位掩码
    allowed_mask: dict = field(default_factory=dict)
    # 目标矩阵中每个 (thread, group) 要求的权限位掩码
    target_mask: dict = field(default_factory=dict)
    # 初始实际权限位掩码 (thread, group)
    initial_mask: dict = field(default_factory=dict)

    @property
    def n_groups(self):
        return len(self.groups)

    @property
    def n_threads(self):
        return len(self.threads)

    def key_of(self, group):
        return self.current_alloc[self.groups.index(group)]

    def group_index(self, group):
        return self.groups.index(group)


def prepare(spec):
    """规范化并校验输入。

    输入字段（``spec`` 为 dict）：
      groups:          页组 id 列表，1..8 个
      threads:         线程 id 列表，至少 1 个
      current:         {"allocation": {group: key},
                        "registers": {thread: {key: perm}}}
      new_policy:      {"matrix": {thread: {group: perm}},
                        "allocation": {group: key}  # 可选
      pinned_groups:   可选，暂时不能换键的页组列表
      require_read:    可选，持续可读要求，支持
                       {"pairs": [(thread, group), ...]} 或
                       {"threads": [...], "groups": [...]}（笛卡尔积）
    """
    if not isinstance(spec, dict):
        raise InvalidSpec("spec 必须是 dict")

    groups = list(spec.get("groups", []))
    threads = list(spec.get("threads", []))
    if not groups:
        raise InvalidSpec("至少需要 1 个页组")
    if len(groups) > MAX_GROUPS:
        raise InvalidSpec(f"页组至多 {MAX_GROUPS} 个，收到 {len(groups)} 个")
    if not threads:
        raise InvalidSpec("至少需要 1 个线程")
    if len(set(groups)) != len(groups):
        raise InvalidSpec("groups 中存在重复 id")
    if len(set(threads)) != len(threads):
        raise InvalidSpec("threads 中存在重复 id")

    current = spec.get("current")
    if not isinstance(current, dict):
        raise InvalidSpec("current 必须是 dict，含 allocation 与 registers")
    alloc_raw = current.get("allocation")
    regs_raw = current.get("registers")
    if not isinstance(alloc_raw, dict) or not isinstance(regs_raw, dict):
        raise InvalidSpec("current.allocation / current.registers 必须是 dict")

    gidx = {g: i for i, g in enumerate(groups)}
    current_alloc = [0] * len(groups)
    for g, k in alloc_raw.items():
        if g not in gidx:
            raise InvalidSpec(f"current.allocation 含未知页组 {g!r}")
        if not isinstance(k, int) or not (0 <= k < NUM_KEYS):
            raise InvalidSpec(f"键编号必须是 0..{NUM_KEYS - 1} 的整数，收到 {k!r}")
        current_alloc[gidx[g]] = k
    if len(alloc_raw) != len(groups):
        raise InvalidSpec("current.allocation 必须给每个页组指定一个键")

    current_regs = {}
    for t in threads:
        row = regs_raw.get(t)
        if not isinstance(row, dict):
            raise InvalidSpec(f"线程 {t!r} 缺少寄存器配置 registers")
        for k, p in row.items():
            if not isinstance(k, int) or not (0 <= k < NUM_KEYS):
                raise InvalidSpec(f"寄存器键编号非法：{k!r}")
            current_regs[(t, k)] = normalize_perm(p)
        if len(row) != NUM_KEYS:
            raise InvalidSpec(
                f"线程 {t!r} 的寄存器必须覆盖全部 {NUM_KEYS} 个键"
            )

    policy = spec.get("new_policy")
    if not isinstance(policy, dict) or not isinstance(policy.get("matrix"), dict):
        raise InvalidSpec("new_policy.matrix 必须是 dict：{thread: {group: perm}}")
    matrix_raw = policy["matrix"]
    target_matrix = {}
    for t in threads:
        row = matrix_raw.get(t)
        if not isinstance(row, dict):
            raise InvalidSpec(f"新策略缺少线程 {t!r} 的权限行")
        for g in groups:
            if g not in row:
                raise InvalidSpec(f"新策略缺少 ({t!r}, {g!r}) 的权限")
            target_matrix[(t, g)] = normalize_perm(row[g])
        if len(row) != len(groups):
            raise InvalidSpec(f"新策略中线程 {t!r} 出现了未知页组")
    if len(matrix_raw) != len(threads):
        raise InvalidSpec("新策略出现了未知线程，或缺少线程行")

    target_alloc = None
    if policy.get("allocation") is not None:
        ta_raw = policy["allocation"]
        if not isinstance(ta_raw, dict):
            raise InvalidSpec("new_policy.allocation 必须是 dict")
        target_alloc = [0] * len(groups)
        for g, k in ta_raw.items():
            if g not in gidx:
                raise InvalidSpec(f"new_policy.allocation 含未知页组 {g!r}")
            if not isinstance(k, int) or not (0 <= k < NUM_KEYS):
                raise InvalidSpec(f"目标键编号非法：{k!r}")
            target_alloc[gidx[g]] = k
        if len(ta_raw) != len(groups):
            raise InvalidSpec("new_policy.allocation 必须覆盖每个页组")
        target_alloc = tuple(target_alloc)

    pinned_raw = spec.get("pinned_groups", []) or []
    if not isinstance(pinned_raw, (list, tuple, set, frozenset)):
        raise InvalidSpec("pinned_groups 必须是列表")
    pinned = frozenset(pinned_raw)
    unknown = pinned - frozenset(groups)
    if unknown:
        raise InvalidSpec(f"pinned_groups 含未知页组：{sorted(unknown, key=str)}")

    rr = spec.get("require_read", {}) or {}
    if not isinstance(rr, dict):
        raise InvalidSpec("require_read 必须是 dict")
    pairs = set()
    if "pairs" in rr:
        if not isinstance(rr["pairs"], (list, tuple, set)):
            raise InvalidSpec("require_read.pairs 必须是列表")
        for pair in rr["pairs"]:
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                raise InvalidSpec(f"require_read 对必须是 (thread, group)：{pair!r}")
            pairs.add(tuple(pair))
    if "threads" in rr or "groups" in rr:
        rr_threads = rr.get("threads", threads)
        rr_groups = rr.get("groups", groups)
        for t in rr_threads:
            for g in rr_groups:
                pairs.add((t, g))
    for t, g in pairs:
        if t not in set(threads):
            raise InvalidSpec(f"require_read 含未知线程 {t!r}")
        if g not in gidx:
            raise InvalidSpec(f"require_read 含未知页组 {g!r}")
    require_read = frozenset(pairs)

    prepared = Prepared(
        threads=list(threads),
        groups=list(groups),
        current_alloc=tuple(current_alloc),
        current_regs=current_regs,
        target_matrix=target_matrix,
        target_alloc=target_alloc,
        pinned=pinned,
        require_read=require_read,
    )

    # 预计算：初始实际权限 / 目标权限 / 允许集合（新旧并集）
    for t in threads:
        for gi, g in enumerate(groups):
            init_p = current_regs[(t, current_alloc[gi])]
            prepared.initial_mask[(t, g)] = _MASK[init_p]
            tgt_p = target_matrix[(t, g)]
            prepared.target_mask[(t, g)] = _MASK[tgt_p]
            prepared.allowed_mask[(t, g)] = (
                prepared.initial_mask[(t, g)] | prepared.target_mask[(t, g)]
            )

    return prepared

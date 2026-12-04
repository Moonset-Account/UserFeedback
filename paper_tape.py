"""双轨穿孔纸带联合解码。

纸带模型
========
* 纸带由若干"列"组成，每列两位 (左轨, 右轨)，位取值为 0 / 1；
  读数中某位无法辨认时用 None（对应字符串形式的 ``?``）表示。
* 原文是一个句子：若干字符依次排列，字符之间插入已知的定界列（可多列），
  不带前导/尾随定界列。
* 每个字符由码表中的定长码字（若干列）给出，码表内所有码字等长。

两次读数
========
读头可从任一方向装入：

* 正向：观察序列即纸带列顺序；
* 反向：纸带逆序，且每列左右轨互换（即 (a, b) -> (b, a) 后逆序）。

每次扫描允许漏读整列（纸带中的某列在观察序列中整体消失，受各自预算
``budget`` 限制）；也可能只看清一边，表现为观察列中的 ``None`` 位。
观察列与纸带列相容的条件：对每个非 None 的观察位，纸带对应轨位值相同。

联合解码
========
枚举出与两次读数都相容的全部语法合法原文，返回它们在每个字符位置上的
共识：所有相容原文都含该位置且字符相同则固定，否则标记为待定（None）。

* 两次扫描各自都能解出句子，但不存在同时相容的原文 -> 证物不一致
  （status = "inconsistent"）；
* 连各自单独成句都做不到，或没有任何相容原文 -> 无法解码
  （status = "undecodable"）；
* 存在联合相容原文 -> status = "ok"。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

__all__ = [
    "DecodeResult",
    "joint_decode",
    "parse_reading",
    "parse_column",
    "parse_code_table",
]

# 一列：两位，None 表示该位未读到。
Column = Tuple[Optional[int], Optional[int]]
State = Tuple[int, int]  # (已匹配观察列数 j, 已漏读列数 d)


# ---------------------------------------------------------------------------
# 字符串解析辅助
# ---------------------------------------------------------------------------

def parse_column(text: str) -> Column:
    """解析单列，如 ``"10"``、``"?1"``、``"??"``。"""
    text = text.strip()
    if len(text) != 2:
        raise ValueError(f"列必须恰好两位，得到: {text!r}")
    return tuple(_parse_bit(ch) for ch in text)  # type: ignore[return-value]


def _parse_bit(ch: str) -> Optional[int]:
    if ch in ("0", "1"):
        return int(ch)
    if ch in ("?", "x", "X", "-"):
        return None
    raise ValueError(f"非法位字符: {ch!r}")


def parse_reading(text: str) -> List[Column]:
    """解析整条读数。

    接受空白或逗号分隔的两位单元，例如 ``"10 01 ?0"`` 或 ``"10,01"``；
    空串表示空读数。
    """
    tokens = text.replace(",", " ").split()
    return [parse_column(tok) for tok in tokens]


def parse_code_table(
    mapping: Dict[str, str], delim: str
) -> Tuple[Dict[str, List[Column]], List[Column]]:
    """把字符串形式的码表/定界列解析为列序列形式。

    例如 ``{"A": "10 01", "B": "11 00"}``，``delim="00"``。
    """
    if not mapping:
        raise ValueError("码表不能为空")
    code = {ch: parse_reading(words) for ch, words in mapping.items()}
    return code, parse_reading(delim)


# ---------------------------------------------------------------------------
# 结果
# ---------------------------------------------------------------------------

@dataclass
class DecodeResult:
    """联合解码结果。

    属性
    ----
    status:
        ``"ok"`` / ``"inconsistent"`` / ``"undecodable"``。
    positions:
        逐字符位置的共识：固定字符为该字符，待定位置为 None。
        长度等于所有相容原文的最大长度。
    min_length / max_length:
        相容原文的字符数范围（无解时为 0）。
    witness_joint:
        一条联合相容原文（用于复核），无解为 None。
    witness_tape:
        该见证原文对应的完整纸带列（含定界列）。注意同一字符句子在
        不同列数/定界安排下可能对应不同纸带，因此复核相容性时应使用
        本字段而非自行重建。
    witness_reading1 / witness_reading2:
        各读数单独可解出的一条原文；单独不可解时为 None。
    solo_count1 / solo_count2:
        各读数单独相容的不同原文数量。
    joint_count:
        联合相容的不同原文数量。
    """

    status: str
    positions: List[Optional[str]]
    min_length: int = 0
    max_length: int = 0
    witness_joint: Optional[List[str]] = None
    witness_tape: Optional[List[Column]] = None
    witness_reading1: Optional[List[str]] = None
    witness_reading2: Optional[List[str]] = None
    solo_count1: int = 0
    solo_count2: int = 0
    joint_count: int = 0

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "positions": list(self.positions),
            "min_length": self.min_length,
            "max_length": self.max_length,
            "witness_joint": list(self.witness_joint)
            if self.witness_joint is not None
            else None,
            "witness_tape": [list(col) for col in self.witness_tape]
            if self.witness_tape is not None
            else None,
            "witness_reading1": list(self.witness_reading1)
            if self.witness_reading1 is not None
            else None,
            "witness_reading2": list(self.witness_reading2)
            if self.witness_reading2 is not None
            else None,
            "solo_count1": self.solo_count1,
            "solo_count2": self.solo_count2,
            "joint_count": self.joint_count,
        }


# ---------------------------------------------------------------------------
# 读数 NFA（正向）
#
# 状态 (j, d)：已匹配 j 个观察列、已漏读 d 个纸带列。
# 每个具体纸带列有两类转移：
#   1) 漏读：(j, d) -> (j, d+1)，受 budget 限制；
#   2) 匹配：当观察列 reading[j] 与纸带列相容时，(j, d) -> (j+1, d)。
# 接受条件：j == m（观察列全部消费；允许还有剩余漏读预算）。
# ---------------------------------------------------------------------------

def _matches(observed: Column, tape_col: Column) -> bool:
    """观察列（可含 None）与具体纸带列是否相容。"""
    for ob, tb in zip(observed, tape_col):
        if ob is not None and ob != tb:
            return False
    return True


def _step_forward(
    states: frozenset,
    col: Column,
    reading: Sequence[Column],
    budget: int,
) -> frozenset:
    """正向装入：纸带列 col 作用于 NFA 状态集。"""
    m = len(reading)
    out: set = set()
    for j, d in states:
        if d < budget:  # 该纸带列被整列漏读
            out.add((j, d + 1))
        if j < m and _matches(reading[j], col):  # 匹配并消费一个观察列
            out.add((j + 1, d))
    return frozenset(out)


# ---------------------------------------------------------------------------
# 反向装入
#
# 物理纸带 t_0..t_{L-1}，反向装入时读头依次经过
#   swap(t_{L-1}), swap(t_{L-2}), ..., swap(t_0)
# （swap 表示左右轨互换）。令 H_c 为"交换后的列 c"在同一读数 NFA 上的
# 转移函数，则反向运行的整体效果为
#   H_{t_0} ∘ H_{t_1} ∘ ... ∘ H_{t_{L-1}}   （作用于 (0,0)）。
# DFS 从左到右构建纸带，维护前缀映射
#   G_k(s) = (H_{t_0} ∘ ... ∘ H_{t_{k-1}})(s)
# 追加新列 t_k 时：G_{k+1}(s) = G_k( H_{t_k}(s) )。
# 状态空间大小为 (m+1)*(b+1)，直接以一维元组表示该映射。
# ---------------------------------------------------------------------------

def _state_index(j: int, d: int, width: int) -> int:
    return j * width + d


def _initial_reverse_map(reading_len: int, budget: int) -> Tuple[frozenset, ...]:
    width = budget + 1
    return tuple(
        frozenset({(j, d)})
        for j in range(reading_len + 1)
        for d in range(width)
    )


def _step_reverse_map(
    gmap: Tuple[frozenset, ...],
    col: Column,
    reading: Sequence[Column],
    budget: int,
) -> Tuple[frozenset, ...]:
    """追加物理纸带列 col 后的反向映射 G_{k+1}。"""
    m = len(reading)
    width = budget + 1
    swapped: Column = (col[1], col[0])  # 反向装入时左右轨互换
    out: List[frozenset] = []
    for j in range(m + 1):
        for d in range(width):
            nxt = _step_forward(frozenset({(j, d)}), swapped, reading, budget)
            merged: set = set()
            for (qj, qd) in nxt:
                merged.update(gmap[_state_index(qj, qd, width)])
            out.append(frozenset(merged))
    return tuple(out)


def _reverse_accepts(
    gmap: Tuple[frozenset, ...], reading_len: int, budget: int
) -> bool:
    """反向运行（起点 (0,0)）是否能消费完全部观察列。"""
    width = budget + 1
    start = _state_index(0, 0, width)
    return any(j == reading_len for (j, _d) in gmap[start])


def _reverse_alive(
    gmap: Tuple[frozenset, ...],
    reading_len: int,
    budget: int,
    remaining: int,
) -> bool:
    """反向方向的健全剪枝。

    反向读入时，当前前缀是最后经过读头的：起点 (0,0) 先经过后缀（至多
    remaining 列）到达状态 (j,d)，再经前缀映射 G_k。要让 G_k(j,d) 含
    接受态（qj == reading_len），(j,d) 必须能由某个后缀到达：后缀至少
    要把 j 从 0 推进到 j，即 j <= remaining（每列至多推进一个观察列）；
    同时 d 不超过预算。抽象掉具体匹配条件，因此是健全剪枝。
    """
    width = budget + 1
    for j in range(reading_len + 1):
        if j > remaining:
            continue
        for d in range(width):
            image = gmap[_state_index(j, d, width)]
            if any(qj == reading_len for (qj, _qd) in image):
                return True
    return False


def _can_finish(state: State, reading_len: int, budget: int, remaining: int) -> bool:
    """正向方向的抽象可行性：从该状态出发，再追加 0..remaining 个纸带列，
    能否到接受态。

    还需消费 need = reading_len-j 个观察列。若最终恰好追加 t 个纸带列，
    则其中 need 个匹配、t-need 个漏读，要求 need <= t 且
    d+(t-need) <= budget。存在这样的 t（0 <= t <= remaining）当且仅当
    need <= remaining（取 t=need 时漏读为 0，必满足预算）。
    抽象化具体匹配条件，因此这是健全的"不可行才剪枝"判据。
    """
    j, d = state
    if d > budget:
        return False
    need = reading_len - j
    return 0 <= need <= remaining


def _forward_alive(
    states: frozenset, reading_len: int, budget: int, remaining: int
) -> bool:
    return any(
        _can_finish(st, reading_len, budget, remaining) for st in states
    )


def _is_accepting(states: frozenset, reading_len: int) -> bool:
    return any(j == reading_len for j, _ in states)


# ---------------------------------------------------------------------------
# 语法 DFS 枚举
# ---------------------------------------------------------------------------

@dataclass
class _Collector:
    char_sets: List[set] = field(default_factory=list)
    min_len: Optional[int] = None
    max_len: int = 0
    count: int = 0
    witness: Optional[List[str]] = None
    witness_tape: Optional[List[Column]] = None

    def record(self, sentence: List[str], tape: List[Column]) -> None:
        self.count += 1
        if self.witness is None:
            self.witness = list(sentence)
            self.witness_tape = list(tape)
        n = len(sentence)
        if self.min_len is None or n < self.min_len:
            self.min_len = n
        if n > self.max_len:
            self.max_len = n
            self.char_sets.extend(set() for _ in range(n - len(self.char_sets)))
        for i, ch in enumerate(sentence):
            self.char_sets[i].add(ch)


def _check_concrete(col: Column) -> None:
    if len(col) != 2 or any(b not in (0, 1) for b in col):
        raise ValueError(f"码表/定界列必须是确定的两位 0/1 列: {col!r}")


def _validate_inputs(
    code: Dict[str, List[Column]],
    delim: List[Column],
    max_columns: int,
) -> None:
    if not code:
        raise ValueError("码表不能为空")
    widths = {len(words) for words in code.values()}
    if len(widths) != 1 or 0 in widths:
        raise ValueError("码表中所有码字必须等长且非空")
    if not delim:
        raise ValueError("定界列不能为空")
    for words in code.values():
        for col in words:
            _check_concrete(col)
    for col in delim:
        _check_concrete(col)
    if not isinstance(max_columns, int) or max_columns <= 0:
        raise ValueError("max_columns 必须为正整数")


def _check_reading(reading: Sequence[Column], budget: int, name: str) -> None:
    for col in reading:
        if len(col) != 2 or any(b is not None and b not in (0, 1) for b in col):
            raise ValueError(f"{name} 中存在非法列: {col!r}")
    if not isinstance(budget, int) or budget < 0:
        raise ValueError(f"{name} 的漏读预算必须为非负整数")


def _enumerate(
    readers: List[Tuple[Sequence[Column], int]],
    code: Dict[str, List[Column]],
    delim: List[Column],
    max_columns: int,
) -> _Collector:
    """枚举与所有给定读数（每个读数方向任选）相容的语法合法原文。"""
    collector = _Collector()
    m_vals = [len(r) for r, _ in readers]
    word_len = len(next(iter(code.values())))

    f0 = tuple(frozenset({(0, 0)}) for _ in readers)           # 正向状态集
    g0 = tuple(                                                 # 反向映射
        _initial_reverse_map(m, b)
        for (_r, b), m in zip(readers, m_vals)
    )

    def reader_alive(
        f_states: Tuple[frozenset, ...],
        g_maps: Tuple[Tuple[frozenset, ...], ...],
        remaining: int,
    ) -> bool:
        for idx, (reading, budget) in enumerate(readers):
            m = m_vals[idx]
            ok_forward = _forward_alive(f_states[idx], m, budget, remaining)
            ok_reverse = _reverse_alive(g_maps[idx], m, budget, remaining)
            if not ok_forward and not ok_reverse:
                return False
        return True

    def append_block(
        block: Sequence[Column],
        f_states: Tuple[frozenset, ...],
        g_maps: Tuple[Tuple[frozenset, ...], ...],
    ) -> Tuple[Tuple[frozenset, ...], Tuple[Tuple[frozenset, ...], ...]]:
        nf = list(f_states)
        ng = list(g_maps)
        for col in block:
            for idx, (reading, budget) in enumerate(readers):
                nf[idx] = _step_forward(nf[idx], col, reading, budget)
                ng[idx] = _step_reverse_map(ng[idx], col, reading, budget)
        return tuple(nf), tuple(ng)

    def dfs(
        length: int,
        at_boundary: bool,
        sentence: List[str],
        tape: List[Column],
        f_states: Tuple[frozenset, ...],
        g_maps: Tuple[Tuple[frozenset, ...], ...],
    ) -> None:
        # at_boundary=True：纸带前缀恰在字符边界（空纸带或刚追加完字符），
        #   本身即可成句；继续扩展时先追加定界列。
        # at_boundary=False：刚追加完定界列，下一个块只能是字符码字。
        remaining = max_columns - length
        if not reader_alive(f_states, g_maps, remaining):
            return

        if at_boundary and length > 0:
            if length > max_columns:  # 防御性不变量：登记纸带绝不越界
                raise RuntimeError("内部错误：枚举超出 max_columns 上界")
            # 完整句子（无前导/尾随定界列）：每个读数在任一方向接受即可。
            accepted = True
            for idx, (reading, budget) in enumerate(readers):
                m = m_vals[idx]
                ok_forward = _is_accepting(f_states[idx], m)
                ok_reverse = _reverse_accepts(g_maps[idx], m, budget)
                if not ok_forward and not ok_reverse:
                    accepted = False
                    break
            if accepted:
                collector.record(sentence, tape)

        if at_boundary:
            # 分支 1：在字符边界直接追加字符（句首或句子继续成句的另一选择）。
            for ch, word in code.items():
                new_len = length + len(word)
                if new_len > max_columns:
                    continue
                nf, ng = append_block(word, f_states, g_maps)
                sentence.append(ch)
                tape.extend(word)
                dfs(new_len, True, sentence, tape, nf, ng)
                sentence.pop()
                del tape[len(tape) - len(word):]
            # 分支 2：先补定界列，进入"定界后"状态，再由后续调用补字符。
            # 定界节点本身不成句，必须保证其后还能放下至少一个码字，
            # 否则只会产生无法完成的悬空定界，直接剪枝。
            if length > 0 and length + len(delim) + word_len <= max_columns:
                nf, ng = append_block(delim, f_states, g_maps)
                tape.extend(delim)
                dfs(length + len(delim), False, sentence, tape, nf, ng)
                del tape[len(tape) - len(delim):]
        else:
            # 定界之后必须且只能追加一个字符码字。
            for ch, word in code.items():
                new_len = length + len(word)
                if new_len > max_columns:
                    continue
                nf, ng = append_block(word, f_states, g_maps)
                sentence.append(ch)
                tape.extend(word)
                dfs(new_len, True, sentence, tape, nf, ng)
                sentence.pop()
                del tape[len(tape) - len(word):]

    dfs(0, True, [], [], f0, g0)
    return collector


# ---------------------------------------------------------------------------
# 对外主入口
# ---------------------------------------------------------------------------

def joint_decode(
    reading1: Sequence[Sequence],
    budget1: int,
    reading2: Sequence[Sequence],
    budget2: int,
    code: Dict[str, List[Column]],
    delim: Sequence[Column],
    max_columns: int,
) -> DecodeResult:
    """联合解码两次纸带读数。

    参数
    ----
    reading1, reading2:
        两次扫描的观察列序列；每列为两位元组，位取值 0/1/None。
    budget1, budget2:
        各自允许漏读的整列数（非负）。
    code:
        字符 -> 定长码字（列序列）的码表。
    delim:
        字符间定界列（一列或多列，确定的 0/1）。
    max_columns:
        原始纸带最大列数（搜索上界）。

    返回
    ----
    DecodeResult
    """
    delim = list(delim)
    _validate_inputs(code, delim, max_columns)
    _check_reading(reading1, budget1, "reading1")
    _check_reading(reading2, budget2, "reading2")

    r1 = [tuple(col) for col in reading1]
    r2 = [tuple(col) for col in reading2]

    solo1 = _enumerate([(r1, budget1)], code, delim, max_columns)
    solo2 = _enumerate([(r2, budget2)], code, delim, max_columns)
    joint = _enumerate(
        [(r1, budget1), (r2, budget2)], code, delim, max_columns
    )

    if joint.count > 0:
        positions: List[Optional[str]] = []
        for i in range(joint.max_len):
            choices = joint.char_sets[i]
            positions.append(next(iter(choices)) if len(choices) == 1 else None)
        return DecodeResult(
            status="ok",
            positions=positions,
            min_length=joint.min_len if joint.min_len is not None else 0,
            max_length=joint.max_len,
            witness_joint=joint.witness,
            witness_tape=joint.witness_tape,
            witness_reading1=solo1.witness,
            witness_reading2=solo2.witness,
            solo_count1=solo1.count,
            solo_count2=solo2.count,
            joint_count=joint.count,
        )

    if solo1.count > 0 and solo2.count > 0:
        status = "inconsistent"
    else:
        status = "undecodable"
    return DecodeResult(
        status=status,
        positions=[],
        witness_reading1=solo1.witness,
        witness_reading2=solo2.witness,
        solo_count1=solo1.count,
        solo_count2=solo2.count,
        joint_count=0,
    )

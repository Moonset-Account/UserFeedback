"""测试公共辅助：构造纸带、合成带噪扫描，以及独立的朴素枚举验证器。

这些工具只服务于 tests/ 下的单元测试，不属于库的公开 API。
"""

from __future__ import annotations

import random
from itertools import product
from typing import Dict, List, Optional, Sequence, Tuple

from paper_tape import Column

# ---------------------------------------------------------------------------
# 纸带构造与扫描合成
# ---------------------------------------------------------------------------

def build_tape(
    sentence: Sequence[str],
    code: Dict[str, List[Column]],
    delim: List[Column],
) -> List[Column]:
    """按"字符 定界 字符 ..."生成原始纸带（无前导/尾随定界列）。"""
    tape: List[Column] = []
    for i, ch in enumerate(sentence):
        if i > 0:
            tape.extend(delim)
        tape.extend(code[ch])
    return tape


def scan(
    tape: Sequence[Column],
    reverse: bool,
    drop: Sequence[int],
    mask: Optional[Dict[int, Tuple[bool, bool]]] = None,
    rng: Optional[random.Random] = None,
) -> List[Column]:
    """合成一次扫描。

    reverse=True 时模拟反向装入：先逆序再左右轨互换。
    drop 为要漏读的列在（方向处理后）观察序列中的下标。
    mask: 观察下标 -> (左轨是否抹成 None, 右轨是否抹成 None)。
    """
    if reverse:
        oriented = [(b, a) for (a, b) in reversed(tape)]
    else:
        oriented = list(tape)
    drop_set = set(drop)
    mask = mask or {}
    out: List[Column] = []
    for idx, col in enumerate(oriented):
        if idx in drop_set:
            continue
        left, right = col
        m_left, m_right = mask.get(idx, (False, False))
        out.append((None if m_left else left, None if m_right else right))
    return out


def random_tape(rng: random.Random, alphabet: Sequence[str], max_chars: int,
                code: Dict[str, List[Column]], delim: List[Column]) -> List[Column]:
    n = rng.randint(1, max_chars)
    sentence = [rng.choice(list(alphabet)) for _ in range(n)]
    return build_tape(sentence, code, delim)


# ---------------------------------------------------------------------------
# 独立朴素验证器：暴力枚举所有语法合法纸带，逐纸带做对齐检查
# ---------------------------------------------------------------------------

def _exact_match(observed: Column, tape_col: Column) -> bool:
    for ob, tb in zip(observed, tape_col):
        if ob is not None and ob != tb:
            return False
    return True


def reading_compatible(
    tape: Sequence[Column], reading: Sequence[Column], budget: int
) -> bool:
    """纸带与一次读数是否相容（正向对齐的精确 DP，漏读发生在纸带侧）。"""
    m = len(reading)
    # dp[j] = 消费到第 j 个观察列时，最小的纸带漏读数。
    INF = 10**9
    dp = [INF] * (m + 1)
    dp[0] = 0
    for col in tape:
        ndp = [INF] * (m + 1)
        for j in range(m + 1):
            if dp[j] == INF:
                continue
            # 漏读该纸带列
            if dp[j] + 1 <= budget:
                ndp[j] = min(ndp[j], dp[j] + 1)
            # 匹配下一个观察列
            if j < m and _exact_match(reading[j], col):
                ndp[j + 1] = min(ndp[j + 1], dp[j])
        dp = ndp
    return dp[m] <= budget


def _reverse_reading(reading: Sequence[Column]) -> List[Column]:
    """把反向装入的观察序列换算为"正向纸带"上的等价观察序列。

    反向装入：oriented = swap(reverse(tape))，即
    oriented[k] = swap(tape[L-1-k])。
    要在正向对齐检查中复用，取 reverse(swap(oriented)) 即得 tape 顺序视角。
    """
    return [(b, a) for (a, b) in reversed(reading)]


def tape_matches_reader(
    tape: Sequence[Column], reading: Sequence[Column], budget: int
) -> bool:
    if reading_compatible(tape, reading, budget):
        return True
    flipped = _reverse_reading(reading)
    return reading_compatible(tape, flipped, budget)


def brute_force_consensus(
    reading1: Sequence[Column],
    budget1: int,
    reading2: Sequence[Column],
    budget2: int,
    code: Dict[str, List[Column]],
    delim: List[Column],
    max_columns: int,
):
    """枚举所有列数 <= max_columns 的语法合法纸带，独立计算共识。

    返回 (joint_tapes, solo1_count, solo2_count)，
    joint_tapes 为 (句子字符列表, 纸带列) 的列表。
    """
    joint_tapes: List[Tuple[List[str], List[Column]]] = []
    solo1 = 0
    solo2 = 0
    seen_tapes: set = set()

    word_len = len(next(iter(code.values())))

    def rec(tape: List[Column], at_boundary: bool, sentence: List[str]) -> None:
        # 语法树（每条纸带恰好一条生成路径）：
        #   字符边界 at_boundary=True：可成句；只追加字符（进入下一字符边界），
        #     或在非空且其后还能放下一个码字时追加定界（at_boundary=False）。
        #   定界之后 at_boundary=False：只能追加字符回到字符边界。
        nonlocal solo1, solo2
        if at_boundary and tape:
            if len(tape) > max_columns:
                raise RuntimeError("暴力枚举器内部错误：超出 max_columns")
            key = tuple(tape)
            if key not in seen_tapes:
                seen_tapes.add(key)
                ok1 = tape_matches_reader(tape, reading1, budget1)
                ok2 = tape_matches_reader(tape, reading2, budget2)
                if ok1:
                    solo1 += 1
                if ok2:
                    solo2 += 1
                if ok1 and ok2:
                    joint_tapes.append((list(sentence), list(tape)))
        if at_boundary:
            for ch, word in code.items():
                if len(tape) + len(word) <= max_columns:
                    tape.extend(word)
                    sentence.append(ch)
                    rec(tape, True, sentence)
                    sentence.pop()
                    del tape[len(tape) - len(word):]
            if (
                tape
                and len(tape) + len(delim) + word_len <= max_columns
            ):
                tape.extend(delim)
                rec(tape, False, sentence)
                del tape[len(tape) - len(delim):]
        else:
            for ch, word in code.items():
                if len(tape) + len(word) <= max_columns:
                    tape.extend(word)
                    sentence.append(ch)
                    rec(tape, True, sentence)
                    sentence.pop()
                    del tape[len(tape) - len(word):]

    rec([], True, [])
    return joint_tapes, solo1, solo2


def consensus_of(tapes: List[List[str]]) -> List[Optional[str]]:
    if not tapes:
        return []
    max_len = max(len(t) for t in tapes)
    out: List[Optional[str]] = []
    for i in range(max_len):
        vals = {t[i] for t in tapes if i < len(t)}
        out.append(next(iter(vals)) if len(vals) == 1 else None)
    return out

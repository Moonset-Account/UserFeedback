"""前缀扫描规划器（prefix scan planner）。

场景：数据库文本索引按“权重序列”排序（类似排序规则/collation 的 sort key），
而模式匹配必须按原文字符进行。本模块根据模式的字面开头推导需要访问的
权重区间，跳过不可能匹配的整段，再对候选行按原文核实。

模型：
- 有限字符表：每个字符有一个基础权重（按字符表顺序编号，从 1 开始）。
- 合并字母规则（contraction）：多个字符合并为一个权重，分词时最长优先。
- 展开规则（expansion）：一个字符展开为多个权重。
- 约定每项映射至少产出一个权重（展开规则的权重序列不能为空）。
- 索引按 (权重序列, 原文, 行号) 排序，即以原文和行号打破同序。

模式语法：
- ``\\`` 转义下一个字符（使其成为字面量）；
- ``?`` 匹配任意单个字符；
- ``*`` 匹配任意长后缀（任意长度的字符序列，含空）。

公开 API：
- :class:`Collation` —— 排序规则（字符表、合并规则、展开规则）。
- :class:`TextIndex` —— 按权重序列排序的索引。
- :func:`parse_pattern` / :func:`match_tokens` —— 模式解析与原文核实。
- :func:`plan_scan` / :func:`scan` —— 区间规划与执行扫描。
- :class:`ScanRange` / :class:`ScanResult` —— 扫描范围与结果。
"""

from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass

# 模式词法单元的种类
LIT = "lit"          # 字面字符
ANY_ONE = "any_one"  # 任意单字符 ?
ANY_MANY = "any_many"  # 任意长后缀 *

_CONTRACTION = "contraction"
_CHAR = "char"


class Collation:
    """排序规则：有限字符表 + 最长优先合并规则 + 单字符展开规则。

    参数：
        alphabet: 有序字符表（可迭代的单字符字符串），顺序即基础权重顺序。
        contractions: 合并规则。可以是 ``{多字符 token: 权重}`` 映射，
            也可以是 token 可迭代对象（此时自动在基础权重之后分配权重）。
        expansions: ``{单字符: 权重序列}`` 映射；权重序列必须非空
            （每项映射至少产出一个权重）。
    """

    def __init__(self, alphabet, contractions=None, expansions=None):
        chars = list(alphabet)
        if not chars:
            raise ValueError("alphabet must be non-empty")
        if any(not isinstance(c, str) or len(c) != 1 for c in chars):
            raise ValueError("alphabet entries must be single characters")
        if len(set(chars)) != len(chars):
            raise ValueError("alphabet contains duplicate characters")
        self.alphabet = tuple(chars)
        self.base_weight = {c: i + 1 for i, c in enumerate(chars)}

        self.contractions: dict[str, int] = {}
        if contractions:
            if hasattr(contractions, "items"):
                items = list(contractions.items())
            else:
                items = [
                    (tok, len(chars) + 1 + i) for i, tok in enumerate(contractions)
                ]
            for token, weight in items:
                if not isinstance(token, str) or len(token) < 2:
                    raise ValueError(
                        f"contraction token must have length >= 2: {token!r}"
                    )
                unknown = [c for c in token if c not in self.base_weight]
                if unknown:
                    raise ValueError(
                        f"contraction {token!r} uses characters outside the "
                        f"alphabet: {unknown!r}"
                    )
                if not isinstance(weight, int):
                    raise ValueError("contraction weight must be an int")
                self.contractions[token] = weight

        self.expansions: dict[str, tuple[int, ...]] = {}
        if expansions:
            for ch, weights in expansions.items():
                if not isinstance(ch, str) or len(ch) != 1:
                    raise ValueError(f"expansion key must be a single char: {ch!r}")
                if ch not in self.base_weight:
                    raise ValueError(
                        f"expansion char {ch!r} is not in the alphabet"
                    )
                weights = tuple(weights)
                if not weights:
                    raise ValueError(
                        "each mapping must yield at least one weight: "
                        f"expansion of {ch!r} is empty"
                    )
                if any(not isinstance(w, int) for w in weights):
                    raise ValueError("expansion weights must be ints")
                self.expansions[ch] = weights

        # 最长优先：按长度降序尝试合并规则
        self._contractions_longest_first = sorted(
            self.contractions, key=len, reverse=True
        )

    def tokenize(self, text):
        """按最长优先规则把原文分词为 ('contraction'|'char', token) 序列。"""
        tokens = []
        i, n = 0, len(text)
        while i < n:
            hit = None
            for tok in self._contractions_longest_first:
                if len(tok) <= n - i and text.startswith(tok, i):
                    hit = tok
                    break
            if hit is not None:
                tokens.append((_CONTRACTION, hit))
                i += len(hit)
            else:
                ch = text[i]
                if ch not in self.base_weight:
                    raise ValueError(f"character not in alphabet: {ch!r}")
                tokens.append((_CHAR, ch))
                i += 1
        return tokens

    def token_weights(self, token):
        """单个分词映射出的权重序列（至少一个权重）。"""
        kind, text = token
        if kind == _CONTRACTION:
            return (self.contractions[text],)
        return self.expansions.get(text, (self.base_weight[text],))

    def sort_key(self, text):
        """原文的完整权重序列。"""
        out = []
        for token in self.tokenize(text):
            out.extend(self.token_weights(token))
        return tuple(out)

    def weight_prefixes(self, prefix):
        """推导“原文以 prefix 开头”的所有可能权重前缀。

        最长优先分词下，prefix 内部的分词是确定的；只有最后一个分词
        可能因后续原文补全出更长的合并 token 而不同（例如 prefix 为
        "c" 时，原文 "ch..." 的首权重是合并规则 "ch" 的权重而非 "c"
        的权重）。因此最后一个分词要枚举所有以它为真前缀的合并规则。
        """
        if not prefix:
            return [()]
        tokens = self.tokenize(prefix)
        fixed: list[int] = []
        for token in tokens[:-1]:
            fixed.extend(self.token_weights(token))
        fixed_t = tuple(fixed)

        last_kind, last_text = tokens[-1]
        variants = [tuple(self.token_weights(tokens[-1]))]
        for tok, weight in self.contractions.items():
            if len(tok) > len(last_text) and tok.startswith(last_text):
                variants.append((weight,))

        seen: set[tuple[int, ...]] = set()
        result = []
        for variant in variants:
            full = fixed_t + variant
            if full not in seen:
                seen.add(full)
                result.append(full)
        return result


class TextIndex:
    """按 (权重序列, 原文, 行号) 排序的文本索引。"""

    def __init__(self, collation: Collation, rows=()):
        self.collation = collation
        # entries: (weights, text, rowid)，排序键即索引顺序
        self.entries = sorted(
            (
                (collation.sort_key(text), text, rowid)
                for rowid, text in rows
            ),
            key=lambda e: (e[0], e[1], e[2]),
        )
        self._keys = [e[0] for e in self.entries]

    def __len__(self):
        return len(self.entries)

    def plan(self, pattern, **parse_kwargs):
        """只规划不执行：返回需要访问的 ScanRange 列表。"""
        tokens = parse_pattern(pattern, **parse_kwargs)
        return plan_scan(self, tokens)

    def scan(self, pattern, **parse_kwargs):
        """执行扫描：返回 ScanResult（结果行号 + 实际扫描范围）。"""
        return scan(self, pattern, **parse_kwargs)


def parse_pattern(pattern, escape="\\", any_one="?", any_many="*"):
    """把模式解析为词法单元序列。

    - ``escape`` 后的任意字符成为字面量；模式末尾的孤立转义符报错。
    - ``any_one`` 匹配任意单个字符；``any_many`` 匹配任意长后缀。
    """
    tokens = []
    i, n = 0, len(pattern)
    while i < n:
        c = pattern[i]
        if c == escape:
            i += 1
            if i >= n:
                raise ValueError("dangling escape at end of pattern")
            tokens.append((LIT, pattern[i]))
        elif c == any_one:
            tokens.append((ANY_ONE, ""))
        elif c == any_many:
            tokens.append((ANY_MANY, ""))
        else:
            tokens.append((LIT, c))
        i += 1
    return tokens


def literal_prefix(tokens):
    """模式的字面开头（第一个通配符之前的字面字符）。"""
    chars = []
    for kind, ch in tokens:
        if kind != LIT:
            break
        chars.append(ch)
    return "".join(chars)


def match_tokens(tokens, text):
    """在原文上核实完整模式（glob 语义，整串匹配）。"""
    n = len(text)
    reachable = [False] * (n + 1)
    reachable[0] = True
    for kind, ch in tokens:
        nxt = [False] * (n + 1)
        if kind == LIT:
            for j in range(n):
                if reachable[j] and text[j] == ch:
                    nxt[j + 1] = True
        elif kind == ANY_ONE:
            for j in range(n):
                if reachable[j]:
                    nxt[j + 1] = True
        else:  # ANY_MANY：任意长后缀
            run = False
            for j in range(n + 1):
                if reachable[j]:
                    run = True
                if run:
                    nxt[j] = True
        reachable = nxt
        if not any(reachable):
            return False
    return reachable[n]


@dataclass(frozen=True)
class ScanRange:
    """索引中的一段连续扫描范围（半开区间 [start, stop)）。"""

    start: int
    stop: int
    weight_prefixes: tuple  # 该范围覆盖的权重前缀（tuple of tuple[int, ...]）

    @property
    def size(self):
        return self.stop - self.start


@dataclass(frozen=True)
class ScanResult:
    """扫描结果：命中行号（按索引顺序）、实际扫描范围、扫描行数。"""

    rowids: tuple
    ranges: tuple  # tuple[ScanRange, ...]
    scanned: int


def _prefix_span(index: TextIndex, prefix):
    """权重前缀 prefix 在索引中的半开区间 [lo, hi)。"""
    keys = index._keys
    if not prefix:
        return 0, len(keys)
    lo = bisect_left(keys, prefix)
    # 后继前缀：末位权重 +1，覆盖所有以 prefix 开头的权重序列
    hi = bisect_left(keys, prefix[:-1] + (prefix[-1] + 1,))
    return lo, hi


def plan_scan(index: TextIndex, tokens):
    """根据模式词法单元推导需要访问的索引范围（合并重叠/相邻区间）。

    不可能匹配的整段（权重前缀之间、之外的部分）不出现在结果中，
    即扫描时会被整段跳过。
    """
    prefix = literal_prefix(tokens)
    try:
        prefixes = index.collation.weight_prefixes(prefix)
    except ValueError:
        # 字面开头含有字符表之外的字符：任何原文都不可能匹配
        return []

    spans = []
    for p in prefixes:
        lo, hi = _prefix_span(index, p)
        if lo < hi:
            spans.append((lo, hi, (p,)))
    spans.sort(key=lambda s: s[0])

    merged: list[ScanRange] = []
    for lo, hi, ps in spans:
        if merged and lo <= merged[-1].stop:
            prev = merged[-1]
            merged[-1] = ScanRange(
                prev.start, max(prev.stop, hi), prev.weight_prefixes + ps
            )
        else:
            merged.append(ScanRange(lo, hi, ps))
    return merged


def scan(index: TextIndex, pattern, **parse_kwargs):
    """执行扫描：先按字面开头规划权重区间，再在候选行上按原文核实。"""
    tokens = parse_pattern(pattern, **parse_kwargs)
    ranges = plan_scan(index, tokens)
    rowids = []
    scanned = 0
    for r in ranges:
        for weights, text, rowid in index.entries[r.start : r.stop]:
            scanned += 1
            if match_tokens(tokens, text):
                rowids.append(rowid)
    return ScanResult(tuple(rowids), tuple(ranges), scanned)

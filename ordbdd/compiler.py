"""规则编译器：布尔表达式 -> 多根 ROBDD。

支持两种规则输入：

- 文本表达式（:func:`parse_expression`），支持 ``!`` / ``&`` / ``|`` /
  ``->`` / ``<->``、括号、常量 ``0/1/true/false``，优先级
  ``<->`` < ``->`` < ``|`` < ``&`` < 一元 ``!``；
- 直接传入 AST（:func:`compile_ast`），AST 节点为纯元组/字符串，便于
  在不经过文本解析的情况下合成测试数据。

:class:`BDD` 在固定变量顺序下维护多个具名根，所有构造都经过同一个
:class:`~ordbdd.nodes.NodeFactory`，因此相同子图自动合并。
"""

from __future__ import annotations

import re
from typing import Mapping, Sequence

from .nodes import Node, NodeFactory, evaluate as _evaluate

__all__ = ["BDD", "parse_expression", "compile_ast"]

_TOKEN_RE = re.compile(r"\s*(\(|\)|<->|->|!|&|\||[A-Za-z_][A-Za-z0-9_]*|[01])")


def _tokenize(text: str) -> list[str]:
    tokens: list[str] = []
    pos = 0
    while pos < len(text):
        match = _TOKEN_RE.match(text, pos)
        if not match:
            raise ValueError(f"无法解析的表达式片段: {text[pos:]!r}")
        tokens.append(match.group(1))
        pos = match.end()
    return tokens


_PRECEDENCE = {"<->": 1, "->": 2, "|": 3, "&": 4}


class _Parser:
    """递归下降解析器，文法见模块 docstring。"""

    def __init__(self, tokens: Sequence[str]) -> None:
        self.tokens = list(tokens)
        self.pos = 0

    def _peek(self):
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def _take(self):
        token = self._peek()
        self.pos += 1
        return token

    def parse(self):
        ast = self._parse_binary(0)
        if self._peek() is not None:
            raise ValueError(f"表达式尾部存在多余记号: {self._peek()!r}")
        return ast

    def _parse_binary(self, min_precedence: int):
        left = self._parse_unary()
        while True:
            op = self._peek()
            if op not in _PRECEDENCE or _PRECEDENCE[op] < min_precedence:
                return left
            self._take()
            # 同级用相同下界递归，得到右结合（如 a -> b -> c = a -> (b -> c)）。
            right = self._parse_binary(_PRECEDENCE[op])
            left = (op, left, right)

    def _parse_unary(self):
        token = self._peek()
        if token == "!":
            self._take()
            return ("!", self._parse_unary())
        return self._parse_primary()

    def _parse_primary(self):
        token = self._take()
        if token is None:
            raise ValueError("表达式意外结束")
        if token == "(":
            ast = self._parse_binary(0)
            if self._take() != ")":
                raise ValueError("缺少右括号")
            return ast
        if token in ("0", "1"):
            return ("const", token == "1")
        if token in ("true", "false"):
            return ("const", token == "true")
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", token):
            return token
        raise ValueError(f"意外的记号: {token!r}")


def parse_expression(text: str):
    """把文本布尔表达式解析成 AST。

    AST 约定：字符串表示变量；``("const", bool)`` 为常量；
    ``("!", x)`` 为非；``(op, l, r)`` 中 ``op`` 取自
    ``"&" | "|" | "->" | "<->"``。
    """
    if not isinstance(text, str) or not text.strip():
        raise ValueError("表达式必须是非空字符串")
    return _Parser(_tokenize(text)).parse()


# 二元布尔算子 -> 四元真值表（按 (l,h) ∈ 00,01,10,11 排列）。
_BINARY_OPS = {
    "&": (0, 0, 0, 1),
    "|": (0, 1, 1, 1),
    "->": (1, 1, 0, 1),
    "<->": (1, 0, 0, 1),
}


class BDD:
    """固定变量顺序、可持有多个具名根的 ROBDD。"""

    def __init__(
        self,
        variables: Sequence[str],
        factory: NodeFactory | None = None,
        roots: Mapping[str, Node] | None = None,
    ) -> None:
        if len(variables) == 0:
            raise ValueError("至少需要一个变量")
        if len(set(variables)) != len(variables):
            raise ValueError("变量名不能重复")
        if len(variables) > 7:
            raise ValueError("题目限定最多七个变量")
        self.variables: tuple[str, ...] = tuple(variables)
        self._index = {name: i for i, name in enumerate(self.variables)}
        self.factory = factory if factory is not None else NodeFactory()
        self.roots: dict[str, Node] = dict(roots or {})

    # --- 基本构造 -------------------------------------------------------

    def variable_node(self, name: str) -> Node:
        """返回变量 ``name`` 的单层决策节点（低 FALSE、高 TRUE）。"""
        if name not in self._index:
            raise KeyError(f"未知变量 {name!r}")
        return self.factory.make_node(name, self.factory.FALSE, self.factory.TRUE)

    def const(self, value: bool) -> Node:
        return self.factory.TRUE if value else self.factory.FALSE

    def apply(self, op: str, left: Node, right: Node) -> Node:
        """对两个根施加二元布尔算子，返回归约后的新根。"""
        if op not in _BINARY_OPS:
            raise ValueError(f"不支持的算子 {op!r}")
        table = _BINARY_OPS[op]
        memo: dict[tuple[Node, Node], Node] = {}

        def build(a: Node, b: Node) -> Node:
            key = (a, b)
            cached = memo.get(key)
            if cached is not None:
                return cached

            if a.is_terminal and b.is_terminal:
                result = self.const(bool(table[(a.value << 1) | b.value]))
            else:
                # 决策变量取两者中更靠上（顺序索引更小）的一个；
                # 终端节点视为“在所有变量之下”。
                rank_a = self._index[a.variable] if not a.is_terminal else len(self.variables)
                rank_b = self._index[b.variable] if not b.is_terminal else len(self.variables)
                if rank_a == rank_b:
                    variable = a.variable
                    low = build(a.low, b.low)
                    high = build(a.high, b.high)
                elif rank_a < rank_b:
                    variable = a.variable
                    low = build(a.low, b)
                    high = build(a.high, b)
                else:
                    variable = b.variable
                    low = build(a, b.low)
                    high = build(a, b.high)
                result = self.factory.make_node(variable, low, high)

            memo[key] = result
            return result

        return build(left, right)

    def negate(self, root: Node) -> Node:
        """逻辑非：交换终端，结构复用，全程走唯一表。"""
        memo: dict[Node, Node] = {}

        def build(node: Node) -> Node:
            cached = memo.get(node)
            if cached is not None:
                return cached
            if node.is_terminal:
                result = self.const(not node.value)
            else:
                result = self.factory.make_node(node.variable, build(node.low), build(node.high))
            memo[node] = result
            return result

        return build(root)

    def implies(self, left: Node, right: Node) -> Node:
        return self.apply("->", left, right)

    def iff(self, left: Node, right: Node) -> Node:
        return self.apply("<->", left, right)

    # --- 规则编译 -------------------------------------------------------

    def compile_ast(self, ast) -> Node:
        """编译一个 AST 节点为决策图根。"""
        if isinstance(ast, str):
            return self.variable_node(ast)
        if not isinstance(ast, tuple) or not ast:
            raise ValueError(f"非法 AST 节点: {ast!r}")
        head = ast[0]
        if head == "const":
            return self.const(bool(ast[1]))
        if head == "!":
            if len(ast) != 2:
                raise ValueError("一元 ! 需要恰好一个参数")
            return self.negate(self.compile_ast(ast[1]))
        if head in _BINARY_OPS:
            if len(ast) != 3:
                raise ValueError(f"二元 {head} 需要恰好两个参数")
            return self.apply(head, self.compile_ast(ast[1]), self.compile_ast(ast[2]))
        raise ValueError(f"未知 AST 算子: {head!r}")

    def compile_text(self, text: str) -> Node:
        return self.compile_ast(parse_expression(text))

    def add_rule(self, name: str, ast_or_text) -> Node:
        """编译并登记一条具名规则，返回其根节点。"""
        if not isinstance(name, str) or not name:
            raise ValueError("规则名必须是非空字符串")
        root = self.compile_text(ast_or_text) if isinstance(ast_or_text, str) else self.compile_ast(ast_or_text)
        self.roots[name] = root
        return root

    # --- 求值与等价 -----------------------------------------------------

    def evaluate(self, root: Node, assignment) -> bool:
        return _evaluate(root, assignment, self.variables)


def compile_ast(bdd: BDD, ast) -> Node:
    """模块级便捷封装，等价于 ``bdd.compile_ast(ast)``。"""
    return bdd.compile_ast(ast)

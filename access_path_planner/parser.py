"""Parser for the predicate language.

Grammar (lowest precedence first)::

    or_expr    := and_expr (OR and_expr)*
    and_expr   := not_expr (AND not_expr)*
    not_expr   := NOT not_expr | predicate
    predicate  := value_primary (IS [NOT] NULL | comparison_op value_primary)?
    value_primary := '(' or_expr ')' | NUMBER | ':name' | NULL | identifier

Only the constructs required by the task are accepted: comparisons,
``IS NULL`` and three-valued ``AND``/``OR``/``NOT``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .expressions import (
    And,
    ColumnRef,
    Compare,
    Expr,
    IsNull,
    Literal,
    Not,
    NullLiteral,
    Or,
    ParamRef,
)


class ParseError(ValueError):
    """Raised when a predicate string cannot be parsed."""


@dataclass(frozen=True)
class Token:
    kind: str  # number | param | ident | op | punct | eof
    text: str
    pos: int


_TOKEN_RE = re.compile(
    r"""
    (?P<ws>\s+)
  | (?P<number>\d+)
  | (?P<param>:[A-Za-z_][A-Za-z0-9_]*)
  | (?P<ident>[A-Za-z_][A-Za-z0-9_]*)
  | (?P<op><=|>=|<>|!=|=|<|>|[-+])
  | (?P<punct>[()])
    """,
    re.VERBOSE,
)

_KEYWORDS = {"AND", "OR", "NOT", "IS", "NULL"}
_COMPARE_OPS = {"=", "!=", "<>", "<", "<=", ">", ">="}


def tokenize(text: str) -> list[Token]:
    tokens: list[Token] = []
    pos = 0
    n = len(text)
    while pos < n:
        match = _TOKEN_RE.match(text, pos)
        if match is None:
            raise ParseError(f"unexpected character {text[pos]!r} at position {pos}")
        if match.group("ws") is not None:
            pos = match.end()
            continue
        kind = match.lastgroup or "?"
        raw = match.group(0)
        if kind == "op" and raw == "<>":
            raw = "!="
        tokens.append(Token(kind=kind, text=raw, pos=match.start()))
        pos = match.end()
    tokens.append(Token(kind="eof", text="", pos=n))
    return tokens


class Parser:
    def __init__(self, text: str):
        self.text = text
        self.tokens = tokenize(text)
        self.index = 0

    # -- token helpers -------------------------------------------------
    def peek(self, offset: int = 0) -> Token:
        return self.tokens[min(self.index + offset, len(self.tokens) - 1)]

    def advance(self) -> Token:
        token = self.tokens[self.index]
        if self.index < len(self.tokens) - 1:
            self.index += 1
        return token

    def at_keyword(self, word: str) -> bool:
        token = self.peek()
        return token.kind == "ident" and token.text.upper() == word

    def consume_keyword(self, word: str) -> Token:
        if not self.at_keyword(word):
            got = self.peek().text or "<end of input>"
            raise ParseError(f"expected keyword {word!r} but found {got!r} "
                             f"in {self.text!r}")
        return self.advance()

    # -- grammar --------------------------------------------------------
    def parse(self) -> Expr:
        node = self.parse_or()
        if self.peek().kind != "eof":
            token = self.peek()
            raise ParseError(
                f"unexpected trailing token {token.text!r} at position {token.pos} "
                f"in {self.text!r}"
            )
        return node

    def parse_or(self) -> Expr:
        node = self.parse_and()
        while self.at_keyword("OR"):
            self.advance()
            rhs = self.parse_and()
            node = Or(node, rhs)
        return node

    def parse_and(self) -> Expr:
        node = self.parse_not()
        while self.at_keyword("AND"):
            self.advance()
            rhs = self.parse_not()
            node = And(node, rhs)
        return node

    def parse_not(self) -> Expr:
        if self.at_keyword("NOT"):
            self.advance()
            return Not(self.parse_not())
        return self.parse_atom()

    def parse_atom(self) -> Expr:
        # A parenthesised predicate is a complete atom (logic or comparison).
        token = self.peek()
        if token.kind == "punct" and token.text == "(":
            self.advance()
            node = self.parse_or()
            closing = self.peek()
            if not (closing.kind == "punct" and closing.text == ")"):
                raise ParseError(
                    f"expected ')' at position {closing.pos} in {self.text!r}"
                )
            self.advance()
            return node

        left = self.parse_value_primary()

        if self.at_keyword("IS"):
            self.advance()
            negated = False
            if self.at_keyword("NOT"):
                self.advance()
                negated = True
            self.consume_keyword("NULL")
            return IsNull(operand=left, negated=negated)

        token = self.peek()
        if token.kind == "op" and token.text in _COMPARE_OPS:
            self.advance()
            op = token.text
            right = self.parse_value_primary()
            return Compare(op=op, left=left, right=right)

        raise ParseError(
            f"expected a comparison or 'IS NULL' after {self._token_text(left)!r} "
            f"near {self.peek().text!r} in {self.text!r}"
        )

    def parse_value_primary(self) -> Expr:
        token = self.peek()

        # Unary sign on a numeric literal, e.g. ``x > -1``.
        if token.kind == "op" and token.text in ("-", "+"):
            sign = self.advance().text
            number = self.peek()
            if number.kind != "number":
                raise ParseError(f"expected number after sign in {self.text!r}")
            self.advance()
            value = int(number.text)
            return Literal(-value if sign == "-" else value)

        if token.kind == "number":
            self.advance()
            return Literal(int(token.text))

        if token.kind == "param":
            self.advance()
            return ParamRef(token.text[1:])

        if token.kind == "ident":
            upper = token.text.upper()
            if upper == "NULL":
                self.advance()
                return NullLiteral()
            if upper in _KEYWORDS:
                raise ParseError(
                    f"keyword {token.text!r} cannot be used as a column name in {self.text!r}"
                )
            self.advance()
            return ColumnRef(token.text)

        raise ParseError(f"expected a value expression but found {token.text!r} in {self.text!r}")

    @staticmethod
    def _token_text(node: Expr) -> str:
        from .expressions import render

        return render(node)


def parse_predicate(text: str) -> Expr:
    """Parse a predicate string into an AST."""
    if not isinstance(text, str) or not text.strip():
        raise ParseError("predicate must be a non-empty string")
    return Parser(text).parse()

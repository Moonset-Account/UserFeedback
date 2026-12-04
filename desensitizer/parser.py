"""Recursive-descent parser.

    expr     := add
    add      := postfix ('+' postfix)*
    postfix  := atom ('(' add ')')*
    atom     := NUMBER | STRING | IDENT
              | 'let' IDENT '=' add 'in' add
              | 'fun' IDENT '->' add
              | '(' add ')'
"""

from __future__ import annotations

from typing import List

from . import ast
from .lexer import Token, tokenize


class ParseError(ValueError):
    pass


class Parser:
    def __init__(self, tokens: List[Token]):
        self.toks = tokens
        self.i = 0

    # -- helpers -----------------------------------------------------------
    def peek(self) -> Token:
        return self.toks[self.i]

    def take(self) -> Token:
        tok = self.toks[self.i]
        self.i += 1
        return tok

    def expect(self, kind: str) -> Token:
        tok = self.peek()
        if tok.kind != kind:
            raise ParseError(
                f"expected {kind} at {tok.pos}, got {tok.kind} ({tok.text!r})"
            )
        return self.take()

    # -- grammar -----------------------------------------------------------
    def parse(self) -> ast.Node:
        node = self.parse_add()
        if self.peek().kind != "EOF":
            tok = self.peek()
            raise ParseError(f"trailing tokens at {tok.pos}: {tok.text!r}")
        return node

    def parse_add(self) -> ast.Node:
        node = self.parse_postfix()
        while self.peek().kind == "PLUS":
            op = self.take()
            right = self.parse_postfix()
            node = ast.Add(pos=op.pos, left=node, right=right)
        return node

    def parse_postfix(self) -> ast.Node:
        node = self.parse_atom()
        while self.peek().kind == "LP":
            lp = self.take()
            arg = self.parse_add()
            self.expect("RP")
            node = ast.Call(pos=lp.pos, callee=node, arg=arg)
        return node

    def parse_atom(self) -> ast.Node:
        tok = self.peek()

        if tok.kind == "NUMBER":
            self.take()
            return ast.Number(pos=tok.pos, value=tok.text)

        if tok.kind == "STRING":
            self.take()
            return ast.String(pos=tok.pos, raw=tok.raw)

        if tok.kind == "LP":
            self.take()
            inner = self.parse_add()
            self.expect("RP")
            return inner

        if tok.kind == "LET":
            return self.parse_let()

        if tok.kind == "FUN":
            return self.parse_fun()

        if tok.kind == "IDENT":
            self.take()
            return ast.Variable(pos=tok.pos, name=tok.text)

        raise ParseError(
            f"unexpected token {tok.kind} ({tok.text!r}) at {tok.pos}"
        )

    def parse_let(self) -> ast.Node:
        let_tok = self.expect("LET")
        name_tok = self.expect("IDENT")
        self.expect("EQ")
        rhs = self.parse_add()
        self.expect("IN")
        body = self.parse_add()
        return ast.Let(
            pos=let_tok.pos,
            name=name_tok.text,
            rhs=rhs,
            body=body,
            name_pos=name_tok.pos,
        )

    def parse_fun(self) -> ast.Node:
        fun_tok = self.expect("FUN")
        name_tok = self.expect("IDENT")
        self.expect("ARROW")
        body = self.parse_add()
        return ast.Fun(
            pos=fun_tok.pos,
            param=name_tok.text,
            body=body,
            name_pos=name_tok.pos,
        )


def parse(source: str) -> ast.Node:
    return parse_tokens(tokenize(source))


def parse_tokens(tokens: List[Token]) -> ast.Node:
    return Parser(tokens).parse()

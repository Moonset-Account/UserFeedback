"""Tokenizer for the expression language.

Tokens:
    NUMBER   [0-9]+
    IDENT    [A-Za-z_][A-Za-z0-9_]*   (keywords 'let'/'in'/'fun' are separate)
    STRING   " ... " with escapes \\" \\\\ \\n \\t \\r (raw content retained)
    symbols  ( ) -> + =
    comments ; ... end of line  (skipped)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List

KEYWORDS = {"let", "in", "fun"}
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\"}


class LexError(ValueError):
    pass


@dataclass
class Token:
    kind: str          # NUMBER, IDENT, STRING, LET, IN, FUN, LP, RP, ARROW, PLUS
    text: str          # source text as written (string token keeps its quotes)
    raw: str           # STRING only: un-escaped content; "" otherwise
    pos: int


def tokenize(source: str) -> List[Token]:
    tokens: List[Token] = []
    i = 0
    n = len(source)
    while i < n:
        c = source[i]
        if c in " \t\r\n":
            i += 1
            continue
        if c == ";":  # line comment
            while i < n and source[i] != "\n":
                i += 1
            continue
        if c.isdigit():
            start = i
            while i < n and source[i].isdigit():
                i += 1
            tokens.append(Token("NUMBER", source[start:i], "", start))
            continue
        if c.isalpha() or c == "_":
            start = i
            while i < n and (source[i].isalnum() or source[i] == "_"):
                i += 1
            word = source[start:i]
            kind = {"let": "LET", "in": "IN", "fun": "FUN"}.get(word, "IDENT")
            tokens.append(Token(kind, word, "", start))
            continue
        if c == '"':
            start = i
            i += 1
            raw_parts: List[str] = []
            closed = False
            while i < n:
                ch = source[i]
                if ch == '"':
                    closed = True
                    i += 1
                    break
                if ch == "\\":
                    if i + 1 >= n:
                        raise LexError(f"dangling backslash in string at {i}")
                    nxt = source[i + 1]
                    if nxt not in _ESCAPES:
                        raise LexError(
                            f"invalid escape \\{nxt!r} in string at {i}"
                        )
                    raw_parts.append(_ESCAPES[nxt])
                    i += 2
                    continue
                if ch == "\n":
                    raise LexError(f"unterminated string at {start}")
                raw_parts.append(ch)
                i += 1
            if not closed:
                raise LexError(f"unterminated string at {start}")
            tokens.append(
                Token("STRING", source[start:i], "".join(raw_parts), start)
            )
            continue
        if c == "(":
            tokens.append(Token("LP", c, "", i))
            i += 1
            continue
        if c == ")":
            tokens.append(Token("RP", c, "", i))
            i += 1
            continue
        if c == "+":
            tokens.append(Token("PLUS", c, "", i))
            i += 1
            continue
        if c == "=":
            tokens.append(Token("EQ", c, "", i))
            i += 1
            continue
        if c == "-" and i + 1 < n and source[i + 1] == ">":
            tokens.append(Token("ARROW", "->", "", i))
            i += 2
            continue
        raise LexError(f"unexpected character {c!r} at {i}")
    tokens.append(Token("EOF", "", "", n))
    return tokens

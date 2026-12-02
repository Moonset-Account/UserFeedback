"""Grammar model: Unicode terminals and named nonterminals.

A :class:`Grammar` is a small context-free grammar whose terminal symbols are
Unicode strings.  At decoding time every terminal is encoded as UTF-8 and the
grammar is compiled to a byte-level CFG (see :mod:`constrained_decoding.earley`),
which lets a vocabulary token carry arbitrary byte fragments -- including the
first two bytes of a three-byte Chinese character or bytes that straddle a
terminal / nonterminal boundary.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from typing import Iterable, Sequence

from .errors import GrammarError


@dataclass(frozen=True)
class Terminal:
    """A Unicode terminal string (e.g. ``"你好"`` or ``"hello world"``)."""

    text: str

    def __post_init__(self) -> None:
        if not isinstance(self.text, str):
            raise GrammarError(f"Terminal text must be str, got {type(self.text)!r}")

    @property
    def utf8(self) -> bytes:
        """The UTF-8 byte sequence that this terminal contributes."""
        return self.text.encode("utf-8")

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Terminal({self.text!r})"


@dataclass(frozen=True)
class Nonterminal:
    """A grammar nonterminal identified by its name (e.g. ``"S"``)."""

    name: str

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise GrammarError("Nonterminal name must be a non-empty str")

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Nonterminal({self.name!r})"


Symbol = Terminal | Nonterminal


@dataclass(frozen=True)
class Production:
    """A single production ``lhs -> rhs...``.

    ``rhs`` is a tuple of :class:`Terminal` / :class:`Nonterminal` symbols.
    An empty ``rhs`` denotes an epsilon production.  A list/iterable of
    symbols is accepted and normalized to a tuple.
    """

    lhs: str
    rhs: tuple[Symbol, ...] = field(default=())

    def __post_init__(self) -> None:
        if not isinstance(self.lhs, str) or not self.lhs:
            raise GrammarError("Production lhs must be a non-empty str")
        rhs_tuple = tuple(self.rhs)
        for sym in rhs_tuple:
            if not isinstance(sym, (Terminal, Nonterminal)):
                raise GrammarError(
                    "Production rhs symbols must be Terminal or Nonterminal, "
                    f"got {sym!r}"
                )
        object.__setattr__(self, "rhs", rhs_tuple)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        parts = " ".join(
            sym.text if isinstance(sym, Terminal) else f"<{sym.name}>" for sym in self.rhs
        )
        return f"Production({self.lhs} -> {parts})"


# A token in the compact DSL: a quoted string literal or a run of non-space.
_DSL_TOKEN_RE = re.compile(
    r'''(?P<quoted>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|(?P<bare>\S+)'''
)
_RULE_SPLIT_RE = re.compile(r"\s*(?:\r?\n|;)\s*")
_ARROW_RE = re.compile(r"\s*(?:->|=>|:=|:)\s*")


def _parse_dsl_alternative(alt: str) -> tuple[Symbol, ...]:
    symbols: list[Symbol] = []
    for match in _DSL_TOKEN_RE.finditer(alt):
        quoted = match.group("quoted")
        if quoted is not None:
            try:
                value = ast.literal_eval(quoted)
            except (SyntaxError, ValueError) as exc:
                raise GrammarError(f"invalid quoted terminal {quoted!r}: {exc}") from exc
            if not isinstance(value, str):
                raise GrammarError(f"quoted terminal must be a string: {quoted!r}")
            symbols.append(Terminal(value))
        else:
            bare = match.group("bare")
            # A bare piece may itself contain an arrow if splitting failed; guard.
            if any(arrow in bare for arrow in ("->", "=>", ":=")):
                raise GrammarError(f"could not parse rule near {bare!r}")
            symbols.append(Nonterminal(bare))
    return tuple(symbols)


@dataclass(frozen=True)
class Grammar:
    """A small context-free grammar with Unicode terminals.

    Use :meth:`from_string` for a compact textual form or construct
    :class:`Production` objects directly.
    """

    start: str
    productions: tuple[Production, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.start, str) or not self.start:
            raise GrammarError("Grammar start symbol must be a non-empty str")
        prods = tuple(self.productions)
        if not prods:
            raise GrammarError("Grammar must contain at least one production")
        for prod in prods:
            if not isinstance(prod, Production):
                raise GrammarError(f"grammar entries must be Production, got {prod!r}")
        object.__setattr__(self, "productions", prods)
        self.validate()

    @classmethod
    def from_string(cls, spec: str, start: str | None = None) -> "Grammar":
        """Parse a compact grammar DSL.

        Rules are separated by newlines or ``;``.  Each rule has the form::

            LHS -> alternative | alternative ...

        Quoted pieces (``"..."`` / ``'...'``, Python string escapes allowed)
        are Unicode terminals; every other whitespace-delimited bare word is a
        nonterminal.  Example::

            S -> "你好" Greeting | "hello " Word
            Greeting -> "世界"

        If ``start`` is omitted it defaults to the left-hand side of the first
        rule.
        """
        if not isinstance(spec, str):
            raise GrammarError("grammar spec must be a str")
        productions: list[Production] = []
        first_lhs: str | None = None
        for raw_rule in _RULE_SPLIT_RE.split(spec.strip()):
            rule = raw_rule.strip()
            if not rule or rule.startswith("#"):
                continue
            arrow_match = _ARROW_RE.search(rule)
            if arrow_match is None:
                raise GrammarError(
                    f"rule {rule!r} is missing an arrow (expected '->' or '=>')"
                )
            lhs = rule[: arrow_match.start()].strip()
            rhs_text = rule[arrow_match.end() :]
            if not lhs or not re.fullmatch(r"[^\s\"'()\[\]|]+", lhs):
                raise GrammarError(f"invalid left-hand side {lhs!r}")
            if first_lhs is None:
                first_lhs = lhs
            for alt in rhs_text.split("|"):
                alt = alt.strip()
                if not alt:
                    # Explicit epsilon alternative ("A -> | x") is allowed.
                    productions.append(Production(lhs, ()))
                    continue
                productions.append(Production(lhs, _parse_dsl_alternative(alt)))
        if not productions:
            raise GrammarError("grammar spec contains no productions")
        return cls(start=start or first_lhs or "", productions=productions)

    def validate(self) -> None:
        """Check that the start symbol has productions and RHS names are sane."""
        lhs_names = {p.lhs for p in self.productions}
        if self.start not in lhs_names:
            raise GrammarError(
                f"start symbol {self.start!r} has no production; "
                f"defined lhs names: {sorted(lhs_names)}"
            )
        for prod in self.productions:
            for sym in prod.rhs:
                if isinstance(sym, Nonterminal) and sym.name not in lhs_names:
                    # Undefined nonterminals are allowed?  For a closed grammar we
                    # reject them so mistakes surface early.
                    raise GrammarError(
                        f"production {prod.lhs} -> ... references undefined "
                        f"nonterminal {sym.name!r}"
                    )

    def productions_for(self, lhs: str) -> tuple[Production, ...]:
        return tuple(p for p in self.productions if p.lhs == lhs)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Grammar(start={self.start!r}, productions={len(self.productions)})"


def visible_prefix_text(data: bytes) -> str:
    """Return the visible Unicode text of a consumed byte prefix.

    Vocabulary tokens may end in the middle of a UTF-8 sequence (for example
    the first two bytes ``E6 B1`` of ``汉``).  This decodes only the longest
    leading run of *complete* UTF-8 characters and stops at the first
    truncated or invalid sequence -- the streaming view of what a user can
    already read.  Unlike ``bytes.decode('utf-8', errors='ignore')`` it does
    not silently drop invalid bytes in the middle of the stream.
    """
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise GrammarError("visible_prefix_text expects bytes")
    buf = bytes(data)
    out: list[str] = []
    i = 0
    n = len(buf)
    while i < n:
        b = buf[i]
        if b < 0x80:
            out.append(chr(b))
            i += 1
            continue
        if 0xC2 <= b <= 0xDF:
            width = 2
        elif 0xE0 <= b <= 0xEF:
            width = 3
        elif 0xF0 <= b <= 0xF4:
            width = 4
        else:
            # Stray continuation byte or an illegal lead byte: no complete
            # character can start here.
            break
        if i + width > n:
            break  # truncated multibyte sequence at the end
        chunk = buf[i : i + width]
        try:
            out.append(chunk.decode("utf-8"))
        except UnicodeDecodeError:
            break
        i += width
    return "".join(out)

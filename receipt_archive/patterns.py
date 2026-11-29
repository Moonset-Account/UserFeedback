"""Paper-pattern matching for torn receipt stubs.

A receipt only kept its tear pattern (the printed figure along the tear)
and perhaps the hand-over time span.  A page is a sequence of printed
marks; the pattern is matched as a *contiguous* run of marks somewhere in
that sequence.

Matching deliberately covers **two possibilities** and let the caller
decide which to keep, because the two readings differ:

``overlap``
    The pattern is a run on the page, so pages of any page length can
    match.  A two-mark pattern matches a two-mark page and a three-mark
    page alike.
``strict``
    Page length equals pattern length, i.e. the pattern covers the whole
    page.

Both readings are exposed by :func:`candidate_positions`; the matcher
policy selects which one feeds the archives so the choice is explicit
rather than assumed.

Special mark: ``*`` matches exactly one mark and nothing else.  Every
other mark is compared exactly, case-insensitively.
"""

from __future__ import annotations

from typing import Iterable, Sequence

from .errors import ParseError

WILDCARD = "*"


def normalize_marks(value: Iterable[str], *, path: str | None = None) -> tuple[str, ...]:
    """Validate and normalise an iterable of marks to upper-case tokens."""

    if isinstance(value, (str, bytes)):
        raise ParseError("marks must be a sequence of tokens, not a single string", path=path)
    out: list[str] = []
    for index, mark in enumerate(value):
        if isinstance(mark, bool) or not isinstance(mark, (str, int)):
            raise ParseError(f"mark {index} is not a string or integer", path=path)
        token = str(mark).strip()
        if not token:
            raise ParseError(f"mark {index} is blank", path=path)
        if token != WILDCARD:
            token = token.upper()
        out.append(token)
    return tuple(out)


def _mark_matches(pattern_mark: str, page_mark: str) -> bool:
    if pattern_mark == WILDCARD:
        return True
    return pattern_mark.upper() == page_mark.upper()


def _run_at(pattern: Sequence[str], page: Sequence[str], start: int) -> bool:
    return all(_mark_matches(p, page[start + k]) for k, p in enumerate(pattern))


def candidate_positions(
    pattern: Sequence[str], page: Sequence[str], *, mode: str
) -> list[int]:
    """Return start indices where ``pattern`` matches ``page``.

    ``mode`` is ``"overlap"`` (contiguous run, any page length) or
    ``"strict"`` (whole page must be the pattern).  The caller keeps the
    positions that suit its semantics.
    """

    if mode not in ("overlap", "strict"):
        raise ParseError(f"unknown pattern mode {mode!r}")
    n = len(pattern)
    if n == 0:
        raise ParseError("pattern must contain at least one mark")
    if len(page) < n:
        return []
    if mode == "strict":
        return [0] if len(page) == n and _run_at(pattern, page, 0) else []
    return [start for start in range(len(page) - n + 1) if _run_at(pattern, page, start)]

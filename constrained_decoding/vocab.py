"""Fixed vocabulary of arbitrary byte fragments.

A vocabulary token is an id paired with a ``bytes`` fragment.  Fragments may
be any byte string: full UTF-8 characters, the first two bytes of a
three-byte Han character, a fragment straddling several terminals, or bytes
that are not valid UTF-8 on their own.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Mapping, Sequence

from .errors import GrammarError


@dataclass(frozen=True)
class Token:
    """One vocabulary entry.

    Attributes:
        id: stable integer token id exposed to the model gateway.
        data: the raw byte fragment emitted when this token is chosen.
        label: optional human-readable label (never used by the engine).
    """

    id: int
    data: bytes
    label: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.id, int) or isinstance(self.id, bool):
            raise GrammarError(f"token id must be an int, got {self.id!r}")
        if not isinstance(self.data, (bytes, bytearray, memoryview)):
            raise GrammarError(f"token {self.id} payload must be bytes, got {type(self.data)!r}")
        object.__setattr__(self, "data", bytes(self.data))


class Vocabulary:
    """An ordered, fixed set of byte-fragment tokens.

    Accepted constructor forms:

    * ``Vocabulary([b"你", b"好"])`` -- ids are the positional indices ``0..n-1``.
    * ``Vocabulary({3: b"a", 7: b"b"})`` -- explicit integer ids (sorted).
    * ``Vocabulary([Token(0, b"a"), (1, b"b")])`` -- :class:`Token` or
      ``(id, bytes)`` pairs.
    * ``Vocabulary.from_text(["你好", "世界"])`` -- encode text as UTF-8.

    Token ids must be unique and non-negative.  The independent EOS id passed
    to :class:`~constrained_decoding.Decoder` must not collide with a vocab id.
    """

    def __init__(self, entries: "Iterable[bytes | Token | tuple[int, bytes]] | Mapping[int, bytes]"):
        tokens = self._normalize(entries)
        self._tokens: tuple[Token, ...] = tuple(tokens)
        self._by_id: dict[int, Token] = {t.id: t for t in self._tokens}
        if len(self._by_id) != len(self._tokens):
            raise GrammarError("vocabulary token ids must be unique")

    @staticmethod
    def _normalize(
        entries: "Iterable[bytes | Token | tuple[int, bytes]] | Mapping[int, bytes]",
    ) -> list[Token]:
        if isinstance(entries, Mapping):
            return [Token(int(tid), bytes(payload)) for tid, payload in sorted(entries.items())]

        tokens: list[Token] = []
        positional = 0
        for entry in entries:
            if isinstance(entry, Token):
                tokens.append(entry)
            elif isinstance(entry, bytes):
                tokens.append(Token(positional, entry))
                positional += 1
            elif isinstance(entry, (bytearray, memoryview)):
                tokens.append(Token(positional, bytes(entry)))
                positional += 1
            elif isinstance(entry, tuple) and len(entry) == 2:
                tid, payload = entry
                if not isinstance(tid, int) or isinstance(tid, bool):
                    raise GrammarError(f"token pair id must be int, got {tid!r}")
                tokens.append(Token(tid, bytes(payload)))
            else:
                raise GrammarError(
                    "vocabulary entries must be bytes, Token, or (id, bytes) pairs; "
                    f"got {entry!r}"
                )
        tokens.sort(key=lambda t: t.id)
        return tokens

    @classmethod
    def from_text(cls, texts: "Sequence[str] | Iterable[str]") -> "Vocabulary":
        """Build a vocabulary whose fragments are UTF-8 encodings of texts."""
        return cls([text.encode("utf-8") for text in texts])

    @property
    def tokens(self) -> tuple[Token, ...]:
        """All tokens sorted by id."""
        return self._tokens

    @property
    def ids(self) -> tuple[int, ...]:
        """All token ids in sorted order."""
        return tuple(t.id for t in self._tokens)

    @property
    def byte_strings(self) -> tuple[bytes, ...]:
        """All byte fragments in id-sorted order."""
        return tuple(t.data for t in self._tokens)

    @property
    def id_set(self) -> frozenset[int]:
        return frozenset(self._by_id)

    def get(self, token_id: int) -> Token:
        try:
            return self._by_id[token_id]
        except KeyError as exc:
            raise KeyError(f"unknown vocabulary token id {token_id!r}") from exc

    def __len__(self) -> int:
        return len(self._tokens)

    def __contains__(self, token_id: object) -> bool:
        return token_id in self._by_id

    def __iter__(self):
        return iter(self._tokens)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        preview = ", ".join(f"{t.id}:{t.data[:8]!r}" for t in self._tokens[:5])
        return f"Vocabulary(n={len(self._tokens)}, [{preview}{'...' if len(self._tokens) > 5 else ''}])"

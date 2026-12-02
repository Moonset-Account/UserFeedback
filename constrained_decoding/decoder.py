"""Forkable decoding state and the gateway-facing decoder API.

A :class:`DecodeState` is a node in a prefix tree of token choices.  Each node
immutably records the concatenated byte prefix, its parent and the token id
used to reach it; children are cached per node, so repeatedly forking the
same token from the same state returns the *same* state object.  Because the
:class:`~constrained_decoding.CompletionOracle` and its caches live on the
:class:`Decoder`, analyses and feasibility results are additionally shared
across different tokenizations that produce the same bytes.

:class:`Session` is a small cursor over that tree with ``advance`` (fork and
move), ``back`` (withdraw) and ``finish`` (choose the independent EOS).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence

from .engine import CompletionOracle
from .errors import EosNotAllowed, SessionEnded, TokenNotAllowed
from .grammar import Grammar, visible_prefix_text
from .vocab import Vocabulary


@dataclass(frozen=True)
class AllowedTokens:
    """The allowed action set at one prefix.

    Attributes:
        token_ids: allowed byte-vocabulary token ids in vocabulary order.
        eos_id: the independent end-token id configured on the decoder.
        eos_allowed: whether EOS is selectable now (prefix is a complete
            grammar sentence).
    """

    token_ids: tuple[int, ...]
    eos_id: int
    eos_allowed: bool

    @property
    def all_ids(self) -> tuple[int, ...]:
        """All allowed ids including EOS when it is currently legal."""
        if self.eos_allowed:
            return self.token_ids + (self.eos_id,)
        return self.token_ids

    def as_set(self) -> frozenset[int]:
        return frozenset(self.all_ids)

    def mask_for_ids(self, ids: Sequence[int]) -> list[bool]:
        """Boolean mask for an arbitrary model id sequence."""
        allowed = self.as_set()
        return [tid in allowed for tid in ids]

    def __contains__(self, token_id: object) -> bool:
        if token_id == self.eos_id:
            return self.eos_allowed
        return token_id in self.token_ids

    def __iter__(self):
        yield from self.token_ids
        if self.eos_allowed:
            yield self.eos_id

    def __len__(self) -> int:
        return len(self.token_ids) + (1 if self.eos_allowed else 0)

    def __bool__(self) -> bool:
        return len(self) > 0


class DecodeState:
    """A cached node in the token-prefix tree."""

    __slots__ = (
        "decoder",
        "data",
        "path",
        "parent",
        "last_token_id",
        "external",
        "_children",
        "_allowed",
    )

    def __init__(
        self,
        decoder: "Decoder",
        data: bytes,
        path: tuple[int, ...] = (),
        parent: "DecodeState | None" = None,
        last_token_id: int | None = None,
        external: bool = False,
    ) -> None:
        self.decoder = decoder
        self.data: bytes = bytes(data)
        #: Token-id path from the tree root (empty for a resumed prefix).
        self.path: tuple[int, ...] = tuple(path)
        self.parent: DecodeState | None = parent
        self.last_token_id: int | None = last_token_id
        #: True for states created from an arbitrary byte prefix via
        #: :meth:`Decoder.state_from_bytes` (a "continue" entry point).
        self.external: bool = external
        self._children: dict[int, DecodeState] = {}
        self._allowed: AllowedTokens | None = None

    # ------------------------------------------------------------- views
    @property
    def bytes_used(self) -> int:
        return len(self.data)

    @property
    def remaining_bytes(self) -> int:
        """Bytes still available under the decoder's output byte budget."""
        return max(0, self.decoder.max_output_bytes - len(self.data))

    @property
    def analysis(self):
        return self.decoder.engine.analyze(self.data)

    @property
    def is_complete(self) -> bool:
        """Whether the consumed bytes form a complete grammar sentence."""
        return self.analysis.accepts

    @property
    def grammar_viable(self) -> bool:
        """Whether a grammar continuation exists at the parse level."""
        return self.decoder.engine.grammar_viable(self.data)

    @property
    def visible_text(self) -> str:
        """Streaming-visible text: complete UTF-8 characters of ``data``."""
        return visible_prefix_text(self.data)

    @property
    def strict_text(self) -> str:
        """Strict UTF-8 decode; raises if the prefix ends mid-character."""
        return self.data.decode("utf-8")

    # ------------------------------------------------------------- mask
    def allowed(self) -> AllowedTokens:
        """Return (and cache) the allowed action set for this state."""
        if self._allowed is None:
            byte_ids = self.decoder.engine.allowed_byte_ids(self.data)
            eos_ok = self.is_complete
            self._allowed = AllowedTokens(
                token_ids=byte_ids,
                eos_id=self.decoder.eos_id,
                eos_allowed=eos_ok,
            )
        return self._allowed

    def vocab_mask(self) -> list[bool]:
        """Boolean mask aligned with ``decoder.vocab.ids`` (byte tokens only)."""
        return self.allowed().mask_for_ids(self.decoder.vocab.ids)

    # ------------------------------------------------------------- tree
    def fork(self, token_id: int) -> "DecodeState":
        """Return the cached child obtained by appending ``token_id``.

        Unlike :meth:`Session.advance`, this low-level operation does not
        enforce the mask -- callers exploring the tree (including the search
        routines) may fork any known vocabulary id.  The child for a given
        ``(self, token_id)`` is created once and reused.
        """
        token = self.decoder.vocab.get(token_id)
        child = self._children.get(token_id)
        if child is None:
            child = DecodeState(
                decoder=self.decoder,
                data=self.data + token.data,
                path=self.path + (token_id,),
                parent=self,
                last_token_id=token_id,
            )
            self._children[token_id] = child
        return child

    def undo(self) -> "DecodeState | None":
        """Return the parent state (withdraw the last fork), or ``None``."""
        return self.parent

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"DecodeState(path={self.path!r}, bytes={len(self.data)}, "
            f"complete={self.is_complete}, visible={self.visible_text!r})"
        )


class Decoder:
    """Constrained decoding configuration and state factory.

    Args:
        grammar: the small Unicode-terminal CFG.
        vocab: the fixed arbitrary-byte-fragment vocabulary.
        eos_id: the independent end token's model id; must not collide with
            a vocabulary id.
        max_output_bytes: hard bound on total emitted bytes used by the
            bounded completion search.
    """

    def __init__(
        self,
        grammar: Grammar,
        vocab: Vocabulary,
        eos_id: int,
        max_output_bytes: int = 64,
    ) -> None:
        if not isinstance(eos_id, int) or isinstance(eos_id, bool):
            raise TypeError("eos_id must be an int")
        if eos_id in vocab.id_set:
            raise ValueError(
                f"eos_id {eos_id} collides with a vocabulary token id; "
                "the end token must be independent"
            )
        self.grammar = grammar
        self.vocab = vocab
        self.eos_id = eos_id
        self.max_output_bytes = max_output_bytes
        self.engine = CompletionOracle(grammar, vocab, max_output_bytes)
        self._root = DecodeState(self, b"", path=())

    @property
    def root(self) -> DecodeState:
        """The empty-prefix root state (singleton per decoder)."""
        return self._root

    def state_from_bytes(self, data: bytes | bytearray | memoryview) -> DecodeState:
        """Create a continuation state for an arbitrary already-emitted prefix.

        This is the "继续" entry point: e.g. resuming from text produced by
        another component or loaded from history.  The prefix is counted
        against ``max_output_bytes`` and shares all engine caches.
        """
        if not isinstance(data, (bytes, bytearray, memoryview)):
            raise TypeError("prefix data must be bytes")
        return DecodeState(self, bytes(data), path=(), parent=None, external=True)

    def session(self, state: DecodeState | None = None) -> "Session":
        """Create a cursor session, optionally positioned at ``state``."""
        return Session(self, state if state is not None else self._root)

    def analyze(self, data: bytes):
        """Public access to the cached Earley analysis (reuse inspection)."""
        return self.engine.analyze(data)

    def allowed_for_bytes(self, data: bytes) -> AllowedTokens:
        """Convenience: allowed actions for an arbitrary byte prefix."""
        return self.state_from_bytes(data).allowed()

    def with_budget(self, max_output_bytes: int) -> "Decoder":
        """Return a sibling decoder with a different byte budget.

        Grammar/vocab/EOS are unchanged; the new decoder owns fresh search
        caches.  Useful for comparing two beams/runs that share visible text
        but have different remaining byte budgets.
        """
        return Decoder(self.grammar, self.vocab, self.eos_id, max_output_bytes)

    def cache_stats(self) -> dict[str, int]:
        return self.engine.cache_stats()

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return (
            f"Decoder(grammar={self.grammar!r}, vocab={self.vocab!r}, "
            f"eos_id={self.eos_id}, max_output_bytes={self.max_output_bytes})"
        )


class Session:
    """A cursor over a :class:`DecodeState` prefix tree.

    ``advance``/``back`` return *new* sessions; the underlying states are
    cached and shared, so forking two branches from a common prefix reuses
    that prefix's state and mask.
    """

    def __init__(self, decoder: Decoder, state: DecodeState | None = None, ended: bool = False) -> None:
        self.decoder = decoder
        self.state = state if state is not None else decoder.root
        self.ended = ended

    @classmethod
    def continue_from(
        cls,
        decoder: Decoder,
        data: bytes,
    ) -> "Session":
        """Start a session resumed from an arbitrary byte prefix."""
        return cls(decoder, decoder.state_from_bytes(data))

    def allowed(self) -> AllowedTokens:
        return self.state.allowed()

    @property
    def visible_text(self) -> str:
        return self.state.visible_text

    @property
    def path(self) -> tuple[int, ...]:
        return self.state.path

    def advance(self, token_id: int, *, strict: bool = True) -> "Session":
        """Fork by choosing ``token_id`` and move the cursor to the child.

        With ``strict=True`` (default) a token outside the current mask raises
        :class:`TokenNotAllowed`; with ``strict=False`` the raw tree edge is
        taken anyway (used by internal search).
        """
        if self.ended:
            raise SessionEnded("cannot advance a session that has emitted EOS")
        if strict and token_id not in self.state.allowed():
            raise TokenNotAllowed(token_id, self.state)
        return Session(self.decoder, self.state.fork(token_id), ended=False)

    def finish(self) -> "Session":
        """Choose the independent EOS; legal only at a complete prefix."""
        if self.ended:
            raise SessionEnded("session has already finished")
        if not self.state.allowed().eos_allowed:
            raise EosNotAllowed(
                f"EOS {self.decoder.eos_id} is not allowed at prefix "
                f"{self.state.data!r}: sentence is not complete"
            )
        return Session(self.decoder, self.state, ended=True)

    def back(self) -> "Session":
        """Withdraw the last action.

        From a finished session this withdraws EOS (returning to the complete
        state); otherwise it moves to the parent prefix.  At a root /
        externally resumed state without parent it raises ``AtRoot``-style
        :class:`ConstrainedDecodingError`.
        """
        if self.ended:
            return Session(self.decoder, self.state, ended=False)
        parent = self.state.parent
        if parent is None:
            from .errors import ConstrainedDecodingError

            raise ConstrainedDecodingError("cannot backtrack from a root/resumed state")
        return Session(self.decoder, parent, ended=False)

    def fork(self, token_id: int) -> "Session":
        """Return a new session at the cached child without moving this one."""
        if self.ended:
            raise SessionEnded("cannot fork a session that has emitted EOS")
        return Session(self.decoder, self.state.fork(token_id), ended=False)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        status = "finished" if self.ended else "active"
        return f"Session({status}, path={self.path!r}, visible={self.visible_text!r})"


def allowed_tokens(
    grammar: Grammar,
    vocab: Vocabulary,
    prefix: bytes,
    *,
    eos_id: int,
    max_output_bytes: int = 64,
) -> AllowedTokens:
    """Functional gateway API: mask for an arbitrary byte prefix.

    Equivalent to ``Decoder(grammar, vocab, eos_id, max_output_bytes)
    .allowed_for_bytes(prefix)`` but convenient for one-shot callers.  For
    interactive generation prefer a long-lived :class:`Decoder` so parse and
    feasibility caches are reused across steps and forks.
    """
    decoder = Decoder(grammar, vocab, eos_id=eos_id, max_output_bytes=max_output_bytes)
    return decoder.allowed_for_bytes(prefix)

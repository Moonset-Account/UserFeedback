"""Exception types for the constrained decoding library."""

from __future__ import annotations


class ConstrainedDecodingError(Exception):
    """Base class for all errors raised by this library."""


class GrammarError(ConstrainedDecodingError):
    """The supplied grammar is malformed or cannot be compiled."""


class TokenNotAllowed(ConstrainedDecodingError):
    """A session was asked to choose a token that the constraint mask rejects."""

    def __init__(self, token_id: int, state: object | None = None):
        self.token_id = token_id
        self.state = state
        super().__init__(f"token id {token_id!r} is not allowed at the current prefix")


class EosNotAllowed(ConstrainedDecodingError):
    """EOS was requested before the current prefix forms a complete sentence."""


class SessionEnded(ConstrainedDecodingError):
    """An operation was attempted on a session that has already emitted EOS."""

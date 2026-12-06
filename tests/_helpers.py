"""Shared synthetic-data helpers and an *independent* replay oracle.

The oracle below is written directly against :mod:`hashlib` (it does not
import ``boot_measure.verifier``), so tests compare the implementation
against a separately expressed version of the extension formula
``R' = H_alg(R || event_digest)``.
"""

from __future__ import annotations

import hashlib
import os
from typing import Any

WORKSPACE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def h(algorithm: str, *chunks: bytes | str) -> bytes:
    """Hash the concatenation of ``chunks`` with ``algorithm``."""
    digest = hashlib.new(algorithm)
    for chunk in chunks:
        if isinstance(chunk, str):
            chunk = chunk.encode("utf-8")
        digest.update(chunk)
    return digest.digest()


def event_digest_for(algorithm: str, event: dict[str, Any]) -> bytes | None:
    """Independent resolution of an event digest under one algorithm."""
    if event.get("payload") is not None:
        payload = bytes.fromhex(event["payload"]) if isinstance(event["payload"], str) else event["payload"]
        return h(algorithm, payload)
    digests = event.get("digests") or {}
    if algorithm in digests:
        value = digests[algorithm]
        return bytes.fromhex(value) if isinstance(value, str) else bytes(value)
    return None


def extend(algorithm: str, old_register: bytes, event_digest: bytes) -> bytes:
    """The canonical extension step: H(old_register || event_digest)."""
    return h(algorithm, old_register, event_digest)


def zero_register(algorithm: str) -> bytes:
    return b"\x00" * hashlib.new(algorithm).digest_size


def oracle_replay(
    libraries: dict[str, str],
    initial: dict[tuple[str, str], bytes],
    events: list[dict[str, Any]],
) -> dict[tuple[str, str], bytes]:
    """Straightforward independent replay with no gap/reset handling.

    Used only for scenarios where every coordinate has full material and
    no resets (the happy-path oracle).  Returns final register values.
    """
    state = dict(initial)
    for event in events:
        if event.get("kind", "normal") in ("marker", "标记", "marker类"):
            continue
        if event.get("kind") == "reset":
            for key, value in (event.get("values") or {}).items():
                lib, reg = key if isinstance(key, tuple) else tuple(key.split(":", 1))
                state[(lib, reg)] = bytes.fromhex(value) if isinstance(value, str) else value
            continue
        regs = event.get("registers") or ([event["register"]] if event.get("register") else [])
        for lib_name in event.get("libraries", []):
            algorithm = libraries[lib_name]
            for reg in regs:
                coord = (lib_name, reg)
                digest = event_digest_for(algorithm, event)
                assert digest is not None, f"oracle lacks material for {coord} at {event.get('id')}"
                state[coord] = extend(algorithm, state[coord], digest)
    return state


def hex_bytes(value: bytes) -> str:
    return value.hex()

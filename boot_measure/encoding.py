"""Encoding / parsing helpers for boot-measurement verification.

The module is intentionally dependency-free: it only uses the Python
standard library (``hashlib``, ``dataclasses``, ...).
"""

from __future__ import annotations

import hashlib
from typing import Any

__all__ = [
    "BootVerificationError",
    "parse_hex",
    "to_hex",
    "parse_signoff",
    "parse_coord",
    "normalize_coord_mapping",
    "check_algorithm",
]


class BootVerificationError(ValueError):
    """Raised when a boot measurement input is structurally invalid.

    Missing *material* for an otherwise well-formed event is **not** an
    error: it is reported as an evidence gap instead (see
    :class:`boot_measure.model.GapFinding`).
    """


def check_algorithm(algorithm: str, *, what: str = "digest library") -> str:
    """Validate that ``algorithm`` is usable by :mod:`hashlib`."""
    if not isinstance(algorithm, str) or not algorithm.strip():
        raise BootVerificationError(f"{what}: algorithm must be a non-empty string")
    name = algorithm.strip()
    try:
        hashlib.new(name)
    except (ValueError, TypeError) as exc:
        raise BootVerificationError(
            f"{what}: unsupported hash algorithm {algorithm!r}; "
            f"available: {', '.join(sorted(hashlib.algorithms_available))}"
        ) from exc
    return name


def parse_hex(value: Any, *, field: str = "value") -> bytes:
    """Decode a hex string (or bytes/bytearray) into raw bytes.

    Accepted string forms: optional ``0x`` prefix, whitespace, ``:`` and
    ``-`` separators (e.g. ``"00:11:22"``).  An empty string decodes to
    ``b""``.  Malformed input raises :class:`BootVerificationError`.
    """
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    if value is None:
        raise BootVerificationError(f"{field}: value is None")
    if isinstance(value, int) and not isinstance(value, bool):
        if value < 0:
            raise BootVerificationError(f"{field}: negative integer value")
        return value.to_bytes((value.bit_length() + 7) // 8, byteorder="big")
    if not isinstance(value, str):
        raise BootVerificationError(
            f"{field}: expected hex string or bytes, got {type(value).__name__}"
        )
    text = value.strip()
    if text[:2].lower() == "0x":
        text = text[2:]
    for ch in (" ", "\t", "\n", "\r", ":", "-"):
        text = text.replace(ch, "")
    if text == "":
        return b""
    if len(text) % 2 == 1:
        raise BootVerificationError(f"{field}: odd-length hex string: {value!r}")
    try:
        return bytes.fromhex(text)
    except ValueError as exc:
        raise BootVerificationError(f"{field}: invalid hexadecimal data: {value!r}") from exc


def to_hex(data: bytes | bytearray | None) -> str | None:
    """Return the lowercase hex representation of ``data`` (``None`` -> ``None``)."""
    if data is None:
        return None
    return bytes(data).hex()


_SIGNOFF_TRUE = {
    "signed",
    "acknowledged",
    "acked",
    "confirmed",
    "attested",
    "verified",
    "true",
    "yes",
    "1",
    "ok",
}
_SIGNOFF_FALSE = {
    "unsigned",
    "unacknowledged",
    "unconfirmed",
    "not-signed",
    "false",
    "no",
    "0",
    "",
}


def parse_signoff(value: Any, default: bool = False) -> bool:
    """Normalize a sign-off / acknowledgment status flag.

    Booleans and integers pass through; common string forms
    (``"signed"``/``"unsigned"``/``"true"``/...) are understood.
    Any unrecognized value falls back to ``default`` (conservative:
    ``False``).
    """
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        token = value.strip().lower()
        if token in _SIGNOFF_TRUE:
            return True
        if token in _SIGNOFF_FALSE:
            return False
    return default


def parse_coord(key: Any, sep: str = ":") -> tuple[str, str]:
    """Parse a ``(library, register)`` coordinate key.

    Accepts a 2-tuple/list or a string of the form ``"library{sep}register"``
    (first separator split, so register names may themselves contain the
    separator).
    """
    if isinstance(key, (tuple, list)):
        if len(key) != 2:
            raise BootVerificationError(
                f"coordinate key {key!r}: expected exactly (library, register)"
            )
        return str(key[0]), str(key[1])
    if isinstance(key, str):
        if sep in key:
            library, register = key.split(sep, 1)
            if not library or not register:
                raise BootVerificationError(
                    f"coordinate key {key!r}: both library and register must be non-empty"
                )
            return library, register
        raise BootVerificationError(
            f"coordinate key {key!r}: expected 'library{sep}register' or "
            f"(library, register); nested dict form is also accepted"
        )
    raise BootVerificationError(f"coordinate key {key!r}: unsupported type {type(key).__name__}")


def normalize_coord_mapping(
    data: Any, *, field: str = "values", sep: str = ":"
) -> dict[tuple[str, str], bytes]:
    """Normalize all supported coordinate-value mappings.

    Supported shapes::

        {("lib-a", "PCR0"): b"..."}          # Python tuple keys
        {"lib-a:PCR0": "00ab..."}            # flat string keys + hex
        {"lib-a": {"PCR0": "00ab..."}}       # nested library -> register

    Values are decoded with :func:`parse_hex`.
    """
    result: dict[tuple[str, str], bytes] = {}
    if data is None:
        return result
    if not isinstance(data, dict):
        raise BootVerificationError(f"{field}: expected a mapping, got {type(data).__name__}")
    for raw_key, raw_value in data.items():
        if isinstance(raw_key, str) and sep not in raw_key and isinstance(raw_value, dict):
            library = raw_key
            for raw_register, register_value in raw_value.items():
                coord = (str(library), str(raw_register))
                result[coord] = parse_hex(
                    register_value, field=f"{field}[{library!r}][{raw_register!r}]"
                )
            continue
        coord = parse_coord(raw_key, sep=sep)
        result[coord] = parse_hex(raw_value, field=f"{field}[{raw_key!r}]")
    return result

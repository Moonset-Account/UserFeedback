"""Versioned registry tying a business domain, reserved set and HMAC key to a
stable version id.

A version is immutable once registered under a given id.  To change the
reserved area or the key you register a *new* version id; the registry keeps
every old configuration, so export records tagged with an old version id can
always be decoded with that original version.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .domain import LicenseDomain
from .errors import (
    ExportFormatError,
    PseudonymError,
    UnknownVersionError,
    VersionExistsError,
)
from .feistel import forward_walk, reverse_walk

EXPORT_FORMAT = "pseudonym-perm-export/1"
VERSIONS_FILE_FORMAT = "pseudonym-perm-versions/1"


@dataclass(frozen=True)
class VersionConfig:
    """Immutable configuration of one pseudonym version."""

    version: str
    lo: int
    hi: int
    reserved: tuple[int, ...]
    key: bytes
    domain: LicenseDomain

    def fingerprint(self) -> str:
        """Stable identity of the configuration *contents* (excluding id)."""
        import hashlib

        canonical = json.dumps(
            {
                "lo": self.lo,
                "hi": self.hi,
                "reserved": list(self.reserved),
                "key_hex": self.key.hex(),
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(canonical).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "lo": self.lo,
            "hi": self.hi,
            "reserved": list(self.reserved),
            "key_hex": self.key.hex(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "VersionConfig":
        try:
            key_hex = data["key_hex"]
            key = bytes.fromhex(key_hex)
            cfg = cls(
                version=str(data["version"]),
                lo=int(data["lo"]),
                hi=int(data["hi"]),
                reserved=tuple(int(n) for n in data.get("reserved", ())),
                key=key,
                domain=LicenseDomain(
                    lo=int(data["lo"]),
                    hi=int(data["hi"]),
                    reserved=data.get("reserved", ()),
                ),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ExportFormatError(f"版本配置缺少字段或类型错误：{exc}", data) from exc
        if not cfg.version:
            raise ExportFormatError("版本号不能为空", data)
        return cfg


class PseudonymLibrary:
    """Registry of pseudonym versions and the public encode/decode facade."""

    def __init__(self) -> None:
        self._versions: dict[str, VersionConfig] = {}

    # -- version management ------------------------------------------------

    def add_version(
        self,
        version: str,
        lo: int,
        hi: int,
        reserved: tuple[int, ...] | list[int] | frozenset[int] = (),
        key: bytes | bytearray | str = b"",
    ) -> VersionConfig:
        """Register a new immutable version.

        * ``version``: stable, non-empty version id (carried by export records).
        * ``lo``/``hi``: inclusive contiguous business license range.
        * ``reserved``: numbers inside the range that are never assignable.
        * ``key``: per-version HMAC-SHA256 key (``bytes``; a ``str`` is encoded
          as UTF-8).  Use a fresh random key when rotating.

        Re-registering the same id with byte-identical configuration returns the
        existing config.  Re-registering the same id with different reserved
        set/range/key raises :class:`VersionExistsError`; choose a new id.
        """
        if not isinstance(version, str) or not version.strip():
            raise PseudonymError("版本号必须是非空字符串")
        if isinstance(key, str):
            key_bytes = key.encode("utf-8")
        elif isinstance(key, (bytes, bytearray)):
            key_bytes = bytes(key)
        else:
            raise PseudonymError("HMAC 密钥必须是 bytes/bytearray 或 UTF-8 字符串")

        domain = LicenseDomain(lo=lo, hi=hi, reserved=reserved)
        cfg = VersionConfig(
            version=version,
            lo=domain.lo,
            hi=domain.hi,
            reserved=domain.reserved,
            key=key_bytes,
            domain=domain,
        )

        existing = self._versions.get(version)
        if existing is not None:
            if existing.fingerprint() == cfg.fingerprint():
                return existing
            raise VersionExistsError(version)
        self._versions[version] = cfg
        return cfg

    # Backwards-friendly alias for the registry-style naming.
    register_version = add_version

    def get_version(self, version: str) -> VersionConfig:
        try:
            return self._versions[version]
        except KeyError:
            raise UnknownVersionError(version) from None

    def versions(self) -> tuple[str, ...]:
        return tuple(sorted(self._versions))

    def __contains__(self, version: object) -> bool:
        return version in self._versions

    # -- core number transformation --------------------------------------

    def encode(self, version: str, license_number: int) -> int:
        """Map a real business license number to its reversible pseudonym.

        The returned pseudonym is always an assignable number in the same
        business range (never reserved).  Reserved/out-of-range inputs raise
        the documented errors.
        """
        cfg = self.get_version(version)
        rank = cfg.domain.rank_of(license_number, version=version)
        result = forward_walk(rank, cfg.domain, cfg.key)
        return cfg.domain.number_of_rank(result.final)

    def decode(self, version: str, pseudonym_number: int) -> int:
        """Inverse of :meth:`encode` for the same version."""
        cfg = self.get_version(version)
        pseudonym_rank = cfg.domain.rank_of(pseudonym_number, version=version)
        result = reverse_walk(pseudonym_rank, cfg.domain, cfg.key)
        return cfg.domain.number_of_rank(result.final)

    def encode_walk(self, version: str, license_number: int):
        """Like :meth:`encode` but returns the full :class:`WalkResult` trace."""
        cfg = self.get_version(version)
        rank = cfg.domain.rank_of(license_number, version=version)
        return forward_walk(rank, cfg.domain, cfg.key)

    def decode_walk(self, version: str, pseudonym_number: int):
        """Like :meth:`decode` but returns the full reverse :class:`WalkResult`."""
        cfg = self.get_version(version)
        pseudonym_rank = cfg.domain.rank_of(pseudonym_number, version=version)
        return reverse_walk(pseudonym_rank, cfg.domain, cfg.key)

    # -- export records (version-tagged, forward compatible) --------------

    def export_record(self, version: str, license_number: int) -> dict[str, Any]:
        """Create a version-tagged export record for one license number."""
        pseudonym = self.encode(version, license_number)
        return {
            "format": EXPORT_FORMAT,
            "version": version,
            "original": int(license_number),
            "pseudonym": pseudonym,
        }

    def restore_record(self, record: dict[str, Any]) -> int:
        """Recover the original license number from an export record.

        The record's ``version`` must be registered in this library instance;
        this is exactly how old exports are recovered after newer versions are
        added (or after the version store is reloaded from disk).
        """
        if not isinstance(record, dict):
            raise ExportFormatError("记录必须是 JSON 对象", record)
        if record.get("format") != EXPORT_FORMAT:
            raise ExportFormatError(
                f"format 应为 {EXPORT_FORMAT!r}，实际为 {record.get('format')!r}",
                record,
            )
        version = record.get("version")
        pseudonym = record.get("pseudonym")
        if not isinstance(version, str) or not version:
            raise ExportFormatError("缺少非空字符串字段 version", record)
        if not isinstance(pseudonym, int) or isinstance(pseudonym, bool):
            raise ExportFormatError("缺少整数字段 pseudonym", record)
        return self.decode(version, pseudonym)

    # -- whole-registry persistence (local offline use) -------------------

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": VERSIONS_FILE_FORMAT,
            "versions": [cfg.to_dict() for cfg in self._versions.values()],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PseudonymLibrary":
        if not isinstance(data, dict) or data.get("format") != VERSIONS_FILE_FORMAT:
            raise ExportFormatError(
                f"版本文件 format 应为 {VERSIONS_FILE_FORMAT!r}", data
            )
        library = cls()
        entries = data.get("versions")
        if not isinstance(entries, list):
            raise ExportFormatError("versions 必须是列表", data)
        for entry in entries:
            cfg = VersionConfig.from_dict(entry)
            if cfg.version in library._versions:
                raise VersionExistsError(cfg.version)
            library._versions[cfg.version] = cfg
        return library

    def save(self, path: str | os.PathLike[str]) -> None:
        """Write all registered versions (including key hex) to a local JSON file.

        The file contains HMAC keys: keep it in a protected local location and
        never commit it to version control or upload it.  The synthetic demo
        table uses a fixed publicly-known demo key and is not a secret.
        """
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", encoding="utf-8") as handle:
            json.dump(self.to_dict(), handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        try:
            os.chmod(target, 0o600)
        except OSError:  # pragma: no cover - filesystems without chmod
            pass

    @classmethod
    def load(cls, path: str | os.PathLike[str]) -> "PseudonymLibrary":
        with Path(path).open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        return cls.from_dict(data)

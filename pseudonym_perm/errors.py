"""Exception types for the versioned pseudonym permutation library.

All library errors derive from :class:`PseudonymError` so callers can catch the
whole family with one ``except`` clause while still branching on the precise
condition (out-of-range, reserved number, unknown version, ...).
"""

from __future__ import annotations

from typing import Any


class PseudonymError(Exception):
    """Base class for every error raised by this library."""


class DomainConfigurationError(PseudonymError):
    """The business range / reserved set / version configuration is invalid."""


class NumberOutOfRangeError(PseudonymError):
    """A license number is outside the business-given contiguous range."""

    def __init__(self, number: int, lo: int, hi: int) -> None:
        self.number = number
        self.lo = lo
        self.hi = hi
        super().__init__(
            f"编号 {number!r} 不在业务连续整数范围 [{lo}, {hi}] 内"
        )


class ReservedNumberError(PseudonymError):
    """A reserved number was used where an assignable number is required.

    Reserved numbers are part of the business range but are never mapped to a
    rank, never produced as a pseudonym, and never assigned.  The exception
    carries the offending number and the version id so callers can log or
    reject the input deterministically.
    """

    def __init__(
        self,
        number: int,
        version: str | None,
        reserved: tuple[int, ...] | frozenset[int] = (),
    ) -> None:
        self.number = number
        self.version = version
        self.reserved = tuple(sorted(reserved))
        where = f"版本 {version!r} " if version is not None else ""
        super().__init__(
            f"保留号 {number} 在{where}中被禁止分配/查假；"
            f"保留集合为 {list(self.reserved)}"
        )


class UnknownVersionError(PseudonymError):
    """A version id has no registered configuration."""

    def __init__(self, version: str) -> None:
        self.version = version
        super().__init__(
            f"未知版本 {version!r}：当前注册表中没有该版本；"
            "旧导出必须使用其记录中的版本号先注册原配置后才能复原"
        )


class VersionExistsError(PseudonymError):
    """A version id is already bound to a different configuration.

    Changing the reserved set or the HMAC key requires a *new* version id;
    existing version configurations are immutable so old exports stay
    recoverable.
    """

    def __init__(self, version: str) -> None:
        self.version = version
        super().__init__(
            f"版本号 {version!r} 已存在且配置不同；更换保留区或密钥时"
            "必须使用新的版本号，旧版本配置保持不变"
        )


class ExportFormatError(PseudonymError):
    """An export record is missing fields or uses an unsupported format."""

    def __init__(self, detail: str, record: Any = None) -> None:
        self.detail = detail
        self.record = record
        super().__init__(f"导出记录格式无效：{detail}")

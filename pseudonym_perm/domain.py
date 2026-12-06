"""Business license domain: contiguous range minus never-assignable reserved
numbers, compressed to bidirectional contiguous ranks ``0..M-1``.

Byte/bit conventions
--------------------
* License numbers and ranks are plain Python ints.
* Ranks are the zero-based positions of the sorted assignable numbers.  This
  compression is what makes the Feistel width "the even width that just fits
  all ranks": the permutation domain has exactly ``M`` elements, not the full
  length of the business range (which may contain reserved holes).
* The Feistel width ``W`` is the smallest **positive even** integer with
  ``2**W >= M``.  The half width is ``h = W // 2``.
"""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Iterable

from .errors import DomainConfigurationError, NumberOutOfRangeError, ReservedNumberError


def smallest_even_width(count: int) -> int:
    """Return the smallest positive even ``W`` such that ``2**W >= count``.

    Examples: ``M=1 -> 2`` (a zero-bit Feistel half is degenerate),
    ``M=2,3,4 -> 2``, ``M=5..16 -> 4``, ``M=17..64 -> 6``.
    """
    if not isinstance(count, int) or isinstance(count, bool) or count < 1:
        raise DomainConfigurationError(f"可分配编号数量必须是正整数，收到 {count!r}")
    # Number of bits needed to represent rank M-1 (rank values are 0..M-1).
    bits_needed = max(1, (count - 1).bit_length())
    return bits_needed + (bits_needed & 1)  # round up to the next even number


class LicenseDomain:
    """The assignable subset of one business contiguous integer range."""

    __slots__ = (
        "lo",
        "hi",
        "reserved",
        "usable",
        "m",
        "width",
        "half",
        "half_mask",
        "block_len",
        "_reserved_set",
    )

    def __init__(
        self,
        lo: int,
        hi: int,
        reserved: Iterable[int] = (),
    ) -> None:
        if isinstance(lo, bool) or isinstance(hi, bool) or not isinstance(lo, int) or not isinstance(hi, int):
            raise DomainConfigurationError("业务范围端点 lo/hi 必须是整数")
        if lo > hi:
            raise DomainConfigurationError(f"业务范围非法：lo={lo} > hi={hi}")

        reserved_tuple = tuple(sorted(set(int(r) for r in reserved)))
        for r in reserved_tuple:
            if not lo <= r <= hi:
                raise DomainConfigurationError(
                    f"保留号 {r} 落在业务范围 [{lo}, {hi}] 之外"
                )

        usable = tuple(n for n in range(lo, hi + 1) if n not in set(reserved_tuple))
        if not usable:
            raise DomainConfigurationError(
                f"业务范围 [{lo}, {hi}] 的全部 {hi - lo + 1} 个编号均被保留，"
                "没有可分配编号，无法构造假名域"
            )

        self.lo = lo
        self.hi = hi
        self.reserved = reserved_tuple
        self._reserved_set = frozenset(reserved_tuple)
        self.usable = usable
        self.m = len(usable)

        self.width = smallest_even_width(self.m)
        self.half = self.width // 2
        self.half_mask = (1 << self.half) - 1
        # Fixed-length byte block used to serialize a right half for HMAC.
        self.block_len = (self.half + 7) // 8

    # -- membership -------------------------------------------------------

    def in_business_range(self, number: int) -> bool:
        return isinstance(number, int) and not isinstance(number, bool) and self.lo <= number <= self.hi

    def is_reserved(self, number: int) -> bool:
        return number in self._reserved_set

    # -- bidirectional number <-> rank mapping ---------------------------

    def rank_of(self, number: int, *, version: str | None = None) -> int:
        """Map a business license number to its contiguous rank.

        Raises :class:`NumberOutOfRangeError` for numbers outside
        ``[lo, hi]`` and :class:`ReservedNumberError` for reserved numbers.
        """
        if not self.in_business_range(number):
            raise NumberOutOfRangeError(number, self.lo, self.hi)
        if number in self._reserved_set:
            raise ReservedNumberError(number, version, self.reserved)
        index = bisect_left(self.usable, number)
        # bisect is exact because the number passed the range/reserved checks.
        if index >= self.m or self.usable[index] != number:  # pragma: no cover - defensive
            raise DomainConfigurationError(f"编号 {number} 未能映射到秩")
        return index

    def number_of_rank(self, rank: int) -> int:
        """Inverse rank mapping: rank ``0..m-1`` -> assignable license number."""
        if isinstance(rank, bool) or not isinstance(rank, int):
            raise DomainConfigurationError(f"秩必须是整数，收到 {rank!r}")
        if not 0 <= rank < self.m:
            raise DomainConfigurationError(
                f"秩 {rank} 超出连续秩域 [0, {self.m - 1}]"
            )
        return self.usable[rank]

    def __repr__(self) -> str:  # pragma: no cover - debug helper
        return (
            f"LicenseDomain(lo={self.lo}, hi={self.hi}, "
            f"reserved={self.reserved!r}, m={self.m}, W={self.width}, h={self.half})"
        )

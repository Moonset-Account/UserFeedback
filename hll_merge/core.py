"""Exact folding of sparse and high-precision HyperLogLog sketches into one
agreed low-precision register array, with per-shard generation replacement.

Hash layout (``p`` index bits, ``q = 64 - p`` remaining bits)
------------------------------------------------------------
A monitoring agent selects the register from the leading ``p`` bits of the
64-bit hash and stores ``rho = (number of leading zero bits in the remaining
``q`` bits) + 1``.  An all-zero suffix therefore stores ``q + 1``.

Representations
---------------
* *sparse*: a de-duplicated set of full-width (64-bit) hash values, shipped by
  low-traffic shards.
* *dense*: a register array built at some precision ``p``.

Folding ``P`` -> ``p`` (``d = P - p``)
-------------------------------------
The dropped ``d`` low bits of the bucket index become the leading ``d`` bits of
the new suffix.  Every hash in one old bucket shares those ``d`` bits, so the
fold is exact:

* dropped bits not all zero -> ``rho_new = (d - bit_length(dropped)) + 1``;
* dropped bits all zero     -> ``rho_new = rho_old + d``.

Empty buckets (``rho == 0``) hold no hash and are handled independently: they
contribute nothing (treating them as ``rho = d`` would be wrong).

Merging is the register-wise maximum over the *live* reports.  A report with the
same ``shard_id`` delivered later is a new generation and completely replaces
the earlier one, so removing a shard that owned a register maximum can make the
merged registers - and the estimate - go down.

Pure standard library only.
"""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from typing import Iterable, List, Sequence, Tuple

MIN_PRECISION = 1
MAX_PRECISION = 32

_MASK_64 = (1 << 64) - 1

# Register arrays are exact; equality of estimates is compared to this tolerance.
EXACT_REL_TOL = 1e-12


class HLLPrecisionError(ValueError):
    """Raised when a precision or register array is out of range."""


def _check_precision(p: int, name: str = "precision") -> int:
    if not isinstance(p, int) or isinstance(p, bool):
        raise HLLPrecisionError(f"{name} must be an int, got {p!r}")
    if not (MIN_PRECISION <= p <= MAX_PRECISION):
        raise HLLPrecisionError(
            f"{name} must be in [{MIN_PRECISION}, {MAX_PRECISION}], got {p}"
        )
    return p


# --------------------------------------------------------------------------- #
# Hashing and registry-index placement
# --------------------------------------------------------------------------- #


def _seed_key(seed: bytes | str | int) -> bytes:
    if isinstance(seed, bytes):
        raw = seed
    elif isinstance(seed, str):
        raw = seed.encode("utf-8")
    else:
        raw = str(seed).encode("utf-8")
    # blake2b keys are limited to 64 bytes; derive a fixed 32-byte key.
    return hashlib.sha256(b"hll-merge-seed:" + raw).digest()


def hash64(value: bytes | str, seed: bytes | str | int = "hll-merge") -> int:
    """Stable 64-bit hash of ``value`` under a shared seed."""
    if isinstance(value, str):
        data = value.encode("utf-8")
    else:
        data = bytes(value)
    digest = hashlib.blake2b(
        data, digest_size=8, key=_seed_key(seed), person=b"hll-merge"
    ).digest()
    return int.from_bytes(digest, "big")


def placement(hash_value: int, p: int) -> Tuple[int, int]:
    """Return ``(register_index, rho)`` for one hash under registry indexing."""
    _check_precision(p)
    h = int(hash_value) & _MASK_64
    index = h >> (64 - p)
    q = 64 - p
    suffix = h & ((1 << q) - 1)
    if suffix == 0:
        return index, q + 1
    return index, q - suffix.bit_length() + 1


def build_registers(hash_values: Iterable[int], p: int) -> List[int]:
    """Build an ``HLL(p)`` register array directly from raw hash values."""
    _check_precision(p)
    registers = [0] * (1 << p)
    for h in set(int(x) & _MASK_64 for x in hash_values):
        index, rho = placement(h, p)
        if rho > registers[index]:
            registers[index] = rho
    return registers


# --------------------------------------------------------------------------- #
# Exact folding
# --------------------------------------------------------------------------- #


def fold_registers(registers: Sequence[int], p_from: int, p_to: int) -> List[int]:
    """Exactly fold an ``HLL(p_from)`` array down to ``HLL(p_to)``.

    The ``d = p_from - p_to`` dropped bucket-index bits become the leading bits
    of the new suffix.  Empty source buckets are skipped independently.
    """
    _check_precision(p_from, "p_from")
    _check_precision(p_to, "p_to")
    if p_to > p_from:
        raise HLLPrecisionError(
            f"cannot fold upward from p={p_from} to p={p_to}"
        )
    if len(registers) != (1 << p_from):
        raise HLLPrecisionError(
            f"expected {1 << p_from} registers for p_from={p_from}, "
            f"got {len(registers)}"
        )
    d = p_from - p_to
    out = [0] * (1 << p_to)
    low_mask = (1 << d) - 1
    for index, rho in enumerate(registers):
        rho = int(rho)
        if rho == 0:  # empty bucket: independent of the dropped index bits
            continue
        dropped = index & low_mask
        if dropped == 0:
            value = rho + d
        else:
            value = d - dropped.bit_length() + 1
        target = index >> d
        if value > out[target]:
            out[target] = value
    return out


def fold_sparse(hash_values: Iterable[int], p: int) -> List[int]:
    """Place de-duplicated full-width hashes directly at precision ``p``."""
    return build_registers(hash_values, p)


# --------------------------------------------------------------------------- #
# Shard reports
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class ShardReport:
    """One shard's contribution to a tenant/window.

    ``precision is None`` marks a sparse report (``registers`` must be ``None``
    and ``hashes`` holds the de-duplicated 64-bit values).  A dense report has a
    register array at ``precision``.  ``hashes`` may additionally carry the
    provenance hashes so callers can cross-check against a direct build.

    ``shard_id`` identifies the source; a later report with the same id replaces
    this one entirely (new generation).

    ``seed`` and ``window`` scope the report.  Folding is only meaningful when
    every contribution was produced with the same hash seed inside the same
    window; merging reports with conflicting non-``None`` scopes is rejected.
    """

    shard_id: str
    precision: int | None
    registers: Tuple[int, ...] | None
    hashes: Tuple[int, ...] | None
    seed: str | None = None
    window: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.shard_id, str):
            raise TypeError("shard_id must be a str")
        hashes = None
        if self.hashes is not None:
            hashes = tuple(sorted(set(int(h) & _MASK_64 for h in self.hashes)))
            object.__setattr__(self, "hashes", hashes)
        if self.precision is None:
            if self.registers is not None:
                raise HLLPrecisionError("a sparse report must not carry registers")
            if hashes is None:
                raise HLLPrecisionError("a sparse report must carry hashes")
            return
        _check_precision(self.precision, "report precision")
        if self.registers is None:
            raise HLLPrecisionError("a dense report must carry registers")
        regs = tuple(int(r) for r in self.registers)
        if len(regs) != (1 << self.precision):
            raise HLLPrecisionError(
                f"report needs {1 << self.precision} registers for "
                f"p={self.precision}, got {len(regs)}"
            )
        if any(r < 0 for r in regs):
            raise HLLPrecisionError("register values must be non-negative")
        object.__setattr__(self, "registers", regs)
        if hashes is not None and regs != tuple(build_registers(hashes, self.precision)):
            raise HLLPrecisionError(
                "provided hashes do not reproduce the supplied register array"
            )

    @property
    def is_sparse(self) -> bool:
        return self.precision is None

    def as_registers(self, p: int) -> List[int]:
        """Represent this report exactly at precision ``p`` (``p <= precision``)."""
        _check_precision(p, "target precision")
        if self.precision is None:
            return build_registers(self.hashes or (), p)
        if p > self.precision:
            raise HLLPrecisionError(
                f"cannot represent p={self.precision} report at higher p={p}: "
                "folding only removes index bits; raw hashes are needed to add them"
            )
        if p == self.precision:
            return [int(r) for r in self.registers or ()]
        return fold_registers(self.registers or (), self.precision, p)


def sparse_report(
    shard_id: str,
    hashes: Iterable[int],
    *,
    seed: str | None = None,
    window: str | None = None,
) -> ShardReport:
    """Low-traffic shard: de-duplicated full-width hash values."""
    return ShardReport(
        shard_id=shard_id,
        precision=None,
        registers=None,
        hashes=tuple(hashes),
        seed=seed,
        window=window,
    )


def dense_report(
    shard_id: str,
    hashes: Iterable[int],
    precision: int,
    *,
    seed: str | None = None,
    window: str | None = None,
) -> ShardReport:
    """High-precision shard: register array built from its hash values."""
    hashes_t = tuple(hashes)
    return ShardReport(
        shard_id=shard_id,
        precision=precision,
        registers=tuple(build_registers(hashes_t, precision)),
        hashes=hashes_t,
        seed=seed,
        window=window,
    )


def report_from_registers(
    shard_id: str,
    registers: Sequence[int],
    precision: int,
    hashes: Iterable[int] | None = None,
    *,
    seed: str | None = None,
    window: str | None = None,
) -> ShardReport:
    """Dense report whose hashes may be unknown (verification then unavailable)."""
    return ShardReport(
        shard_id=shard_id,
        precision=precision,
        registers=tuple(registers),
        hashes=None if hashes is None else tuple(hashes),
        seed=seed,
        window=window,
    )


# --------------------------------------------------------------------------- #
# Merging
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class MergedSketch:
    """Merged low-precision registers plus provenance for cross-checking."""

    precision: int
    registers: Tuple[int, ...]
    live_shards: Tuple[str, ...]
    live_hashes: Tuple[int, ...] | None

    def estimate(self) -> float:
        return estimate(self.registers)

    @property
    def verifiable(self) -> bool:
        return self.live_hashes is not None


def _live_reports(
    reports: Sequence[ShardReport], replace: bool
) -> List[ShardReport]:
    for report in reports:
        if not isinstance(report, ShardReport):
            raise TypeError(f"expected ShardReport, got {report!r}")
    if not replace:
        live = list(reports)
    else:
        latest: dict[str, ShardReport] = {}
        for report in reports:
            latest[report.shard_id] = report  # later delivery supersedes entirely
        live = list(latest.values())
    seeds = {r.seed for r in live if r.seed is not None}
    windows = {r.window for r in live if r.window is not None}
    if len(seeds) > 1:
        raise HLLPrecisionError(f"cannot merge reports from different seeds: {sorted(seeds)}")
    if len(windows) > 1:
        raise HLLPrecisionError(
            f"cannot merge reports from different windows: {sorted(windows)}"
        )
    return live


def max_mergeable_precision(reports: Sequence[ShardReport]) -> int:
    """Highest precision every live report can be expressed at.

    Dense reports cannot be refined by folding, so the agreed target precision
    is the smallest dense report precision.  With no dense reports (only sparse
    full-width hashes) the theoretical bound is :data:`MAX_PRECISION`; remember
    that an ``HLL(p)`` array has ``2**p`` registers, so merging all-sparse
    reports at a very high ``p`` allocates accordingly.
    """
    dense = [r.precision for r in reports if r.precision is not None]
    return min(dense) if dense else MAX_PRECISION


def merge_reports(
    reports: Sequence[ShardReport],
    p_low: int,
    *,
    replace: bool = True,
) -> MergedSketch:
    """Fold every report to ``p_low`` and merge them.

    ``replace=True`` (the default) models shard generations: a report delivered
    later with the same ``shard_id`` completely replaces the earlier one, so a
    replacement can lower the result.  ``replace=False`` keeps every report
    (plain accumulation), which is useful for contrast.

    ``p_low`` must not exceed the precision of any live dense report, because
    folding only removes index bits.
    """
    _check_precision(p_low)
    live = _live_reports(reports, replace)
    registers = [0] * (1 << p_low)
    hash_union: set[int] = set()
    provenance_complete = True
    for report in live:
        try:
            folded = report.as_registers(p_low)
        except HLLPrecisionError as exc:
            raise HLLPrecisionError(
                f"shard {report.shard_id!r}: {exc} "
                f"(highest agreed precision is {max_mergeable_precision(live)})"
            ) from None
        registers = [max(a, b) for a, b in zip(registers, folded)]
        if report.hashes is None:
            provenance_complete = False
        else:
            hash_union.update(report.hashes)
    return MergedSketch(
        precision=p_low,
        registers=tuple(registers),
        live_shards=tuple(sorted(r.shard_id for r in live)),
        live_hashes=tuple(sorted(hash_union)) if provenance_complete else None,
    )


# --------------------------------------------------------------------------- #
# Estimation and cross-checks
# --------------------------------------------------------------------------- #

_ALPHA = {16: 0.673, 32: 0.697, 64: 0.709}


def estimate(registers: Sequence[int]) -> float:
    """Canonical HyperLogLog estimate (with small/large range corrections)."""
    m = len(registers)
    if m == 0:
        raise ValueError("register array must not be empty")
    p = m.bit_length() - 1
    if m != (1 << p):
        raise ValueError("register array length must be a power of two")
    alpha = _ALPHA.get(m, 0.7213 / (1.0 + 1.079 / m))
    inverse_sum = sum(2.0 ** (-int(r)) for r in registers)
    raw = alpha * m * m / inverse_sum
    if raw <= 2.5 * m:
        zeros = sum(1 for r in registers if int(r) == 0)
        if zeros:
            return m * math.log(m / zeros)
    two64 = float(1 << 64)
    if raw > two64 / 30.0:
        ratio = raw / two64
        if ratio >= 1.0:
            return float("inf")
        return -two64 * math.log1p(-ratio)
    return raw


def compare_with_direct(merged: MergedSketch) -> dict:
    """Cross-check a merge against a direct build from its provenance hashes.

    Raises when any live report carried no provenance hashes.  Reports exact
    register equality and both estimates.
    """
    if merged.live_hashes is None:
        raise ValueError("cannot cross-check: some live reports lack hashes")
    direct = build_registers(merged.live_hashes, merged.precision)
    merged_est = estimate(merged.registers)
    direct_est = estimate(direct)
    regs_equal = tuple(merged.registers) == tuple(direct)
    est_equal = abs(merged_est - direct_est) <= EXACT_REL_TOL * max(1.0, abs(direct_est))
    return {
        "registers_equal": regs_equal,
        "estimates_equal": est_equal,
        "merged_estimate": merged_est,
        "direct_estimate": direct_est,
        "match": regs_equal and est_equal,
    }


def verify_merge_against_hashes(
    reports: Sequence[ShardReport],
    p_low: int,
    *,
    replace: bool = True,
    rel_tol: float = EXACT_REL_TOL,
) -> dict:
    """Merge and compare with a direct build from the union of live hashes."""
    merged = merge_reports(reports, p_low, replace=replace)
    if merged.live_hashes is None:
        raise ValueError("cannot cross-check: some live reports lack hashes")
    direct = build_registers(merged.live_hashes, p_low)
    merged_est = estimate(merged.registers)
    direct_est = estimate(direct)
    return {
        "registers_equal": tuple(merged.registers) == tuple(direct),
        "estimates_equal": abs(merged_est - direct_est)
        <= rel_tol * max(1.0, abs(direct_est)),
        "merged_estimate": merged_est,
        "direct_estimate": direct_est,
        "live_hashes": merged.live_hashes,
    }

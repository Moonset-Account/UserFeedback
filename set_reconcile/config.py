"""Shared configuration: bucket rule and the three-cell mapping.

Both brokers must use the same :class:`ReconcileConfig` (or at least the same
fingerprint) for a round; the fingerprint is carried in every summary and
checked before decoding.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from .errors import ConfigError
from .hashing import MASK64, canonical_dumps, default_check, mapping_hash, sha256_hex


def _require_positive_int(name: str, value: Any, *, minimum: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{name} must be an int, got {type(value)!r}")
    if value < minimum:
        raise ConfigError(f"{name} must be >= {minimum}, got {value}")
    return value


def _kth_unused(rank: int, used: set[int], size: int) -> int:
    """Return the ``rank``-th index in ``[0, size)`` not in ``used``."""
    if rank < 0:
        raise ConfigError("negative rank")
    for index in range(size):
        if index in used:
            continue
        if rank == 0:
            return index
        rank -= 1
    raise ConfigError("could not pick an unused cell index")


@runtime_checkable
class BucketRule(Protocol):
    kind: str
    num_buckets: int

    def bucket_for(self, id_value: int) -> int: ...

    def to_dict(self) -> dict[str, Any]: ...


@dataclass(frozen=True)
class ModuloBucketRule:
    """Known default rule: ``bucket = (id + salt) mod num_buckets``."""

    num_buckets: int = 16
    salt: int = 0
    kind: str = "modulo"

    def __post_init__(self) -> None:
        _require_positive_int("num_buckets", self.num_buckets)
        if isinstance(self.salt, bool) or not isinstance(self.salt, int):
            raise ConfigError("salt must be an int")

    def bucket_for(self, id_value: int) -> int:
        return (int(id_value) + self.salt) % self.num_buckets

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "num_buckets": self.num_buckets, "salt": self.salt}


@dataclass(frozen=True)
class HashBucketRule:
    """Distribution-friendly rule: ``splitmix64(id ^ salt) mod num_buckets``."""

    num_buckets: int = 16
    salt: int = 0
    kind: str = "hash"

    def __post_init__(self) -> None:
        _require_positive_int("num_buckets", self.num_buckets)
        if isinstance(self.salt, bool) or not isinstance(self.salt, int):
            raise ConfigError("salt must be an int")

    def bucket_for(self, id_value: int) -> int:
        return mapping_hash(id_value, 0, 0, self.salt) % self.num_buckets

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "num_buckets": self.num_buckets, "salt": self.salt}


@runtime_checkable
class CellMapping(Protocol):
    kind: str

    def cells_for(self, bucket: int, id_value: int) -> tuple[int, int, int]: ...

    def to_dict(self) -> dict[str, Any]: ...


@dataclass(frozen=True)
class HashThreeCellMapping:
    """Map an id to three distinct cell indices inside its bucket.

    Three independent SplitMix streams are used; the second and third picks
    are rank-mapped onto the indices not already chosen, which guarantees
    three distinct cells whenever ``cells_per_bucket >= 3``.
    """

    cells_per_bucket: int = 8
    seed: int = 0
    kind: str = "hash3"

    def __post_init__(self) -> None:
        _require_positive_int("cells_per_bucket", self.cells_per_bucket, minimum=3)
        if isinstance(self.seed, bool) or not isinstance(self.seed, int):
            raise ConfigError("seed must be an int")

    def cells_for(self, bucket: int, id_value: int) -> tuple[int, int, int]:
        n = self.cells_per_bucket
        bucket = int(bucket)
        x = int(id_value)
        c0 = mapping_hash(x, bucket, 0, self.seed) % n
        r1 = mapping_hash(x, bucket, 1, self.seed) % (n - 1)
        c1 = _kth_unused(r1, {c0}, n)
        r2 = mapping_hash(x, bucket, 2, self.seed) % (n - 2)
        c2 = _kth_unused(r2, {c0, c1}, n)
        return (c0, c1, c2)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "cells_per_bucket": self.cells_per_bucket,
            "seed": self.seed & MASK64,
        }


@dataclass(frozen=True)
class ConstantThreeCellMapping:
    """Testing mapping: every id in every bucket uses the same three cells."""

    cells: tuple[int, int, int] = (0, 1, 2)
    kind: str = "constant3"

    def __post_init__(self) -> None:
        if len(self.cells) != 3 or len(set(self.cells)) != 3:
            raise ConfigError("ConstantThreeCellMapping needs three distinct cells")
        if any(isinstance(c, bool) or not isinstance(c, int) or c < 0 for c in self.cells):
            raise ConfigError("cell indices must be non-negative ints")

    def cells_for(self, bucket: int, id_value: int) -> tuple[int, int, int]:
        return tuple(self.cells)  # type: ignore[return-value]

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "cells": list(self.cells)}


@dataclass(frozen=True)
class ExplicitThreeCellMapping:
    """Given mapping: ``id -> (cell_a, cell_b, cell_c)`` for exactly three cells."""

    mapping: dict[int, tuple[int, int, int]] = field(default_factory=dict)
    kind: str = "explicit"

    def __post_init__(self) -> None:
        if not isinstance(self.mapping, dict):
            raise ConfigError("ExplicitThreeCellMapping.mapping must be a dict")
        for id_value, cells in self.mapping.items():
            if isinstance(id_value, bool) or not isinstance(id_value, int):
                raise ConfigError("mapping keys must be int ids")
            if len(cells) != 3 or len(set(cells)) != 3:
                raise ConfigError(f"id {id_value} must map to three distinct cells")
            if any(isinstance(c, bool) or not isinstance(c, int) or c < 0 for c in cells):
                raise ConfigError(f"id {id_value} has invalid cell indices {cells!r}")

    def cells_for(self, bucket: int, id_value: int) -> tuple[int, int, int]:
        try:
            return tuple(self.mapping[id_value])  # type: ignore[return-value]
        except KeyError as exc:
            raise KeyError(f"no explicit cell mapping for id {id_value}") from exc

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "mapping": {str(int(k)): [int(c) for c in v] for k, v in self.mapping.items()},
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ExplicitThreeCellMapping":
        return cls(
            mapping={
                int(k): (int(v[0]), int(v[1]), int(v[2]))
                for k, v in data.get("mapping", {}).items()
            }
        )


_RULE_REGISTRY = {
    "modulo": ModuloBucketRule,
    "hash": HashBucketRule,
}

_MAPPING_REGISTRY = {
    "hash3": HashThreeCellMapping,
    "constant3": ConstantThreeCellMapping,
    "explicit": ExplicitThreeCellMapping,
}


@dataclass(frozen=True)
class ReconcileConfig:
    """Shared reconciliation parameters.

    ``num_buckets`` and ``cells_per_bucket`` are the primary knobs; the bucket
    rule and cell mapping default to the standard deterministic choices and
    can be injected (for example an :class:`ExplicitThreeCellMapping` in
    tests).
    """

    num_buckets: int = 16
    cells_per_bucket: int = 8
    check_seed: int = 0x5EED_1234_5678_9ABC
    id_bits: int = 64
    bucket_rule: BucketRule | None = None
    cell_mapping: CellMapping | None = None

    def __post_init__(self) -> None:
        _require_positive_int("num_buckets", self.num_buckets)
        _require_positive_int("cells_per_bucket", self.cells_per_bucket, minimum=3)
        if isinstance(self.check_seed, bool) or not isinstance(self.check_seed, int):
            raise ConfigError("check_seed must be an int")
        if not isinstance(self.id_bits, int) or not 1 <= self.id_bits <= 64:
            raise ConfigError("id_bits must be an int in [1, 64]")

        rule = self.bucket_rule or ModuloBucketRule(self.num_buckets)
        mapping = self.cell_mapping or HashThreeCellMapping(self.cells_per_bucket)

        rule_buckets = getattr(rule, "num_buckets", self.num_buckets)
        if rule_buckets != self.num_buckets:
            raise ConfigError(
                f"bucket rule has num_buckets={rule_buckets} but config has "
                f"num_buckets={self.num_buckets}"
            )
        mapping_cells = getattr(mapping, "cells_per_bucket", self.cells_per_bucket)
        if mapping_cells != self.cells_per_bucket:
            raise ConfigError(
                f"cell mapping has cells_per_bucket={mapping_cells} but config has "
                f"cells_per_bucket={self.cells_per_bucket}"
            )

        # Validate the mapping.  Total mappings (hash/constant) are probed
        # with sample ids; an explicit mapping is validated entry-by-entry
        # because it only defines cells for the ids it was given.
        if getattr(mapping, "kind", "") == "explicit":
            for id_value, cells in mapping.mapping.items():
                if any(not 0 <= c < self.cells_per_bucket for c in cells):
                    raise ConfigError(
                        f"explicit mapping for id {id_value} uses cells {cells!r} "
                        f"outside cells_per_bucket={self.cells_per_bucket}"
                    )
        else:
            for bucket in range(min(self.num_buckets, 4)):
                for probe_id in (0, 1, 2, 42, 0x1234_5678):
                    cells = mapping.cells_for(bucket, probe_id)
                    if len(cells) != 3 or len(set(cells)) != 3:
                        raise ConfigError(
                            f"mapping did not return three distinct cells for "
                            f"bucket={bucket} id={probe_id}: {cells!r}"
                        )
                    if any(not 0 <= c < self.cells_per_bucket for c in cells):
                        raise ConfigError(
                            f"mapping returned out-of-range cells {cells!r} for "
                            f"cells_per_bucket={self.cells_per_bucket}"
                        )

        object.__setattr__(self, "bucket_rule", rule)
        object.__setattr__(self, "cell_mapping", mapping)

    @property
    def mask(self) -> int:
        return (1 << self.id_bits) - 1

    def check_value(self, id_value: int) -> int:
        return default_check(int(id_value), self.check_seed, self.mask)

    def to_dict(self) -> dict[str, Any]:
        return {
            "num_buckets": self.num_buckets,
            "cells_per_bucket": self.cells_per_bucket,
            "check_seed": self.check_seed & MASK64,
            "id_bits": self.id_bits,
            "bucket_rule": self.bucket_rule.to_dict(),
            "cell_mapping": self.cell_mapping.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ReconcileConfig":
        rule_data = dict(data.get("bucket_rule") or {"kind": "modulo"})
        mapping_data = dict(data.get("cell_mapping") or {"kind": "hash3"})
        rule_kind = rule_data.get("kind", "modulo")
        mapping_kind = mapping_data.get("kind", "hash3")
        try:
            rule_cls = _RULE_REGISTRY[rule_kind]
            mapping_cls = _MAPPING_REGISTRY[mapping_kind]
        except KeyError as exc:
            raise ConfigError(f"unknown config component kind: {exc.args[0]!r}") from exc

        if rule_kind == "modulo":
            rule = rule_cls(num_buckets=int(rule_data["num_buckets"]), salt=int(rule_data.get("salt", 0)))
        elif rule_kind == "hash":
            rule = rule_cls(num_buckets=int(rule_data["num_buckets"]), salt=int(rule_data.get("salt", 0)))
        else:  # pragma: no cover - registry is closed
            rule = rule_cls(**{k: v for k, v in rule_data.items() if k != "kind"})

        if mapping_kind == "hash3":
            mapping = mapping_cls(
                cells_per_bucket=int(mapping_data["cells_per_bucket"]),
                seed=int(mapping_data.get("seed", 0)),
            )
        elif mapping_kind == "constant3":
            mapping = mapping_cls(cells=tuple(mapping_data.get("cells", [0, 1, 2])))
        elif mapping_kind == "explicit":
            mapping = mapping_cls.from_dict(mapping_data)
        else:  # pragma: no cover
            mapping = mapping_cls(**{k: v for k, v in mapping_data.items() if k != "kind"})

        return cls(
            num_buckets=int(data["num_buckets"]),
            cells_per_bucket=int(data["cells_per_bucket"]),
            check_seed=int(data.get("check_seed", 0)),
            id_bits=int(data.get("id_bits", 64)),
            bucket_rule=rule,
            cell_mapping=mapping,
        )

    def fingerprint(self) -> str:
        """Stable 16-hex-char fingerprint of the full shared configuration."""
        return sha256_hex(canonical_dumps(self.to_dict()).encode("utf-8"))[:16]

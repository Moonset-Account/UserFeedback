"""Domain model for the line configurator.

A transmission line consists of frequency-ordered sub-carriers.  Every
carrier has a *measured power table* mapping integer bit tiers (the number of
bits carried per symbol on that carrier) to the measured power consumed at
that tier.  Tier ``0`` is the off state and consumes no power.

The optimizer chooses one tier per carrier so that the total number of bits
per symbol is maximized subject to:

* a total power budget;
* per frequency-band power limits;
* a maximum absolute difference between the tiers of adjacent,
  non-masked carriers (masked carriers cut the adjacency chain; band
  boundaries do not);
* masked carriers are fixed at tier 0 and take no part in the chain.

Ties are resolved deterministically: smaller total power first, then the
lexicographically smallest tier vector in ascending frequency order.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from numbers import Real
from typing import Any, Mapping, Sequence

Number = Real


class ConfigError(ValueError):
    """Raised when a configuration problem or table is invalid."""


def _is_number(value: Any) -> bool:
    return isinstance(value, Real) and not isinstance(value, bool)


class PowerTable:
    """Measured power table of one sub-carrier.

    Parameters
    ----------
    powers:
        Sequence of measured powers aligned with ``levels``.  When ``levels``
        is omitted the sequence index is the integer bit tier, i.e.
        ``powers[b]`` is the power at tier ``b``.
    levels:
        Optional explicit integer tier labels.  They do not have to be
        contiguous, but ``0`` (off) must be present.
    mapping:
        Alternative construction as ``{tier: power}``.  Takes precedence over
        ``powers``/``levels``.

    The table is immutable; use :meth:`with_replaced_tiers` to obtain a new
    table with a segment of measured rows replaced.
    """

    __slots__ = ("_levels", "_powers", "_by_level")

    def __init__(
        self,
        powers: Sequence[Number] = (),
        levels: Sequence[int] | None = None,
        *,
        mapping: Mapping[int, Number] | None = None,
    ) -> None:
        if mapping is not None:
            items = sorted(mapping.items(), key=lambda kv: int(kv[0]))
            raw_levels = [int(k) for k, _ in items]
            raw_powers = [v for _, v in items]
        else:
            raw_powers = list(powers)
            if levels is None:
                raw_levels = list(range(len(raw_powers)))
            else:
                raw_levels = [int(x) for x in levels]

        if len(raw_levels) != len(raw_powers):
            raise ConfigError(
                "PowerTable: levels and powers must have the same length "
                f"({len(raw_levels)} vs {len(raw_powers)})"
            )
        if len(set(raw_levels)) != len(raw_levels):
            raise ConfigError("PowerTable: tier labels must be unique")
        if 0 not in raw_levels:
            raise ConfigError(
                "PowerTable: tier 0 (off) must be present in every measured table"
            )
        for lv, pw in zip(raw_levels, raw_powers):
            if not _is_number(pw):
                raise ConfigError(
                    f"PowerTable: power for tier {lv} must be a real number, "
                    f"got {pw!r}"
                )
            if pw < 0:
                raise ConfigError(
                    f"PowerTable: power for tier {lv} must be non-negative, got {pw}"
                )

        order = sorted(range(len(raw_levels)), key=lambda j: raw_levels[j])
        levels_tuple = tuple(raw_levels[j] for j in order)
        powers_tuple = tuple(raw_powers[j] for j in order)

        zero_pos = levels_tuple.index(0)
        if powers_tuple[zero_pos] != 0:
            raise ConfigError(
                "PowerTable: tier 0 is the off state and its measured power "
                f"must be 0, got {powers_tuple[zero_pos]}"
            )

        self._levels: tuple[int, ...] = levels_tuple
        self._powers: tuple[Number, ...] = powers_tuple
        self._by_level: dict[int, Number] = dict(zip(levels_tuple, powers_tuple))

    # ---- basic access -------------------------------------------------
    @property
    def levels(self) -> tuple[int, ...]:
        """Sorted available integer tiers (ascending)."""
        return self._levels

    @property
    def powers(self) -> tuple[Number, ...]:
        """Measured powers aligned with :attr:`levels`."""
        return self._powers

    @property
    def max_level(self) -> int:
        return self._levels[-1]

    def __len__(self) -> int:
        return len(self._levels)

    def __contains__(self, level: object) -> bool:
        return level in self._by_level

    def power(self, level: int) -> Number:
        """Measured power at ``level`` (raises :class:`ConfigError` if absent)."""
        try:
            return self._by_level[int(level)]
        except KeyError:
            raise ConfigError(f"PowerTable: tier {level!r} is not measured") from None

    def __getitem__(self, level: int) -> Number:
        return self.power(level)

    def items(self) -> tuple[tuple[int, Number], ...]:
        return tuple(zip(self._levels, self._powers))

    def as_mapping(self) -> dict[int, Number]:
        return dict(self._by_level)

    def next_level(self, level: int) -> int | None:
        """Next available tier strictly above ``level``, or ``None``."""
        level = int(level)
        for lv in self._levels:
            if lv > level:
                return lv
        return None

    def previous_level(self, level: int) -> int | None:
        prev = None
        for lv in self._levels:
            if lv < int(level):
                prev = lv
            else:
                break
        return prev

    def marginal(self, from_level: int, to_level: int | None = None) -> Number:
        """Power increment of moving ``from_level`` to the next tier (or ``to_level``)."""
        if to_level is None:
            nxt = self.next_level(from_level)
            if nxt is None:
                raise ConfigError(
                    f"PowerTable: no tier above {from_level} to compute a marginal"
                )
            to_level = nxt
        return self.power(to_level) - self.power(from_level)

    # ---- table replacement --------------------------------------------
    def with_replaced_tiers(
        self, replacements: Mapping[int, Number] | Sequence[tuple[int, Number]]
    ) -> "PowerTable":
        """Return a copy with the given tier rows replaced.

        ``replacements`` maps tier labels to new measured powers.  Replacing a
        *segment* of the measured table means passing the contiguous range of
        tiers whose rows were re-measured.  Tier ``0`` must keep power ``0``.
        """
        if isinstance(replacements, Mapping):
            updates = {int(k): v for k, v in replacements.items()}
        else:
            updates = {int(k): v for k, v in replacements}
        mapping = self.as_mapping()
        for lv, pw in updates.items():
            if lv not in mapping:
                raise ConfigError(
                    f"PowerTable: cannot replace unknown tier {lv}; "
                    "add it via a full table construction instead"
                )
            mapping[lv] = pw
        return PowerTable(mapping=mapping)

    def with_replaced_segment(
        self, start_level: int, new_powers: Sequence[Number]
    ) -> "PowerTable":
        """Replace the contiguous tier segment starting at ``start_level``.

        ``new_powers`` aligns with the available tiers ``>= start_level`` in
        ascending order; the first value replaces the row at
        ``start_level`` itself.
        """
        start_level = int(start_level)
        segment = [lv for lv in self._levels if lv >= start_level]
        if len(new_powers) != len(segment):
            raise ConfigError(
                "PowerTable.with_replaced_segment: expected "
                f"{len(segment)} new power values for tiers {segment}, got "
                f"{len(new_powers)}"
            )
        return self.with_replaced_tiers(dict(zip(segment, new_powers)))

    def to_dict(self) -> dict[str, Any]:
        return {
            "levels": list(self._levels),
            "powers": [_json_number(p) for p in self._powers],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "PowerTable":
        if "mapping" in data:
            return cls(mapping={int(k): v for k, v in data["mapping"].items()})
        return cls(powers=data.get("powers", ()), levels=data.get("levels"))

    def __repr__(self) -> str:
        rows = ", ".join(f"{lv}:{pw}" for lv, pw in self.items())
        return f"PowerTable({{{rows}}})"

    def __eq__(self, other: object) -> bool:
        return (
            isinstance(other, PowerTable)
            and self._levels == other._levels
            and tuple(self._powers) == tuple(other._powers)
        )

    def __hash__(self) -> int:
        return hash((self._levels, tuple(self._powers)))


def _json_number(value: Number) -> Any:
    """Convert numeric table values to JSON-friendly int/float."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    return float(value)


@dataclass(frozen=True)
class Carrier:
    """One sub-carrier.

    ``frequency`` is the sort key used for the ascending-frequency vector
    order and for resolving frequency-based bands.  ``masked`` carriers are
    shielded: they are forced to tier 0, consume no power, carry no bits and
    cut the adjacency chain on both sides.
    """

    frequency: float
    table: PowerTable
    name: str = ""
    masked: bool = False

    def __post_init__(self) -> None:
        if not _is_number(self.frequency):
            raise ConfigError("Carrier.frequency must be a real number")
        if not isinstance(self.table, PowerTable):
            raise ConfigError("Carrier.table must be a PowerTable")
        if self.masked and self.table.power(0) != 0:  # pragma: no cover - guarded
            raise ConfigError("masked carrier table must have zero power at tier 0")

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "frequency": _json_number(self.frequency),
            "masked": self.masked,
            "table": self.table.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Carrier":
        table_data = data.get("table", data)
        return cls(
            frequency=data["frequency"],
            table=PowerTable.from_dict(table_data),
            name=data.get("name", ""),
            masked=bool(data.get("masked", False)),
        )


@dataclass(frozen=True)
class Band:
    """A frequency band with a total measured-power limit.

    Membership is specified in one of three equivalent ways:

    * ``indices``: explicit positions in the frequency-sorted carrier vector;
    * ``start``/``end``: half-open position range ``[start, end)``;
    * ``f_start``/``f_end``: frequency range ``[f_start, f_end)``
      (either bound may be ``None`` for an unbounded side).

    Band boundaries group power accounting only; they never truncate the
    adjacency constraint chain.
    """

    name: str
    power_limit: Number
    indices: tuple[int, ...] | None = None
    start: int | None = None
    end: int | None = None
    f_start: float | None = None
    f_end: float | None = None

    def __post_init__(self) -> None:
        if not _is_number(self.power_limit) or self.power_limit < 0:
            raise ConfigError(
                f"Band {self.name!r}: power_limit must be a non-negative number"
            )
        specs = [self.indices is not None, self.start is not None or self.end is not None,
                 self.f_start is not None or self.f_end is not None]
        if sum(specs) > 1:
            raise ConfigError(
                f"Band {self.name!r}: specify only one of indices / start-end / "
                "f_start-f_end membership"
            )
        if self.start is not None and self.end is not None and self.start > self.end:
            raise ConfigError(f"Band {self.name!r}: start > end")

    def resolve_indices(self, frequencies: Sequence[float], n: int) -> tuple[int, ...]:
        """Resolve this band to positions in the frequency-sorted vector."""
        if self.indices is not None:
            idx = tuple(int(i) for i in self.indices)
            for i in idx:
                if not 0 <= i < n:
                    raise ConfigError(
                        f"Band {self.name!r}: carrier index {i} out of range [0, {n})"
                    )
            return tuple(sorted(set(idx)))
        if self.start is not None or self.end is not None:
            lo = 0 if self.start is None else int(self.start)
            hi = n if self.end is None else int(self.end)
            if lo < 0 or hi > n or lo > hi:
                raise ConfigError(
                    f"Band {self.name!r}: range [{lo}, {hi}) out of range [0, {n})"
                )
            return tuple(range(lo, hi))
        if self.f_start is not None or self.f_end is not None:
            lo = self.f_start
            hi = self.f_end
            out = []
            for i, f in enumerate(frequencies):
                if lo is not None and f < lo:
                    continue
                if hi is not None and f >= hi:
                    continue
                out.append(i)
            return tuple(out)
        # No membership specification: empty band (limit still validated).
        return ()

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"name": self.name, "power_limit": _json_number(self.power_limit)}
        if self.indices is not None:
            d["indices"] = list(self.indices)
        if self.start is not None:
            d["start"] = self.start
        if self.end is not None:
            d["end"] = self.end
        if self.f_start is not None:
            d["f_start"] = _json_number(self.f_start)
        if self.f_end is not None:
            d["f_end"] = _json_number(self.f_end)
        return d

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Band":
        return cls(
            name=data["name"],
            power_limit=data["power_limit"],
            indices=tuple(data["indices"]) if "indices" in data else None,
            start=data.get("start"),
            end=data.get("end"),
            f_start=data.get("f_start"),
            f_end=data.get("f_end"),
        )


@dataclass(frozen=True)
class Solution:
    """Result of a configuration search.

    ``levels`` is the chosen integer tier per carrier in ascending-frequency
    order (masked carriers are ``0``).  ``band_powers`` aligns with
    :attr:`ConfigProblem.bands`.
    """

    levels: tuple[int, ...]
    bits: int
    power: Number
    band_powers: tuple[Number, ...]
    status: str = "optimal"
    method: str = "exact-pareto-dp"
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def level_vector(self) -> tuple[int, ...]:
        return self.levels

    def band_power(self, band_name: str, problem: "ConfigProblem") -> Number:
        for k, band in enumerate(problem.bands):
            if band.name == band_name:
                return self.band_powers[k]
        raise ConfigError(f"unknown band {band_name!r}")

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "method": self.method,
            "levels": list(self.levels),
            "bits": self.bits,
            "power": _json_number(self.power),
            "band_powers": [_json_number(p) for p in self.band_powers],
            "notes": list(self.notes),
        }


class ConfigProblem:
    """A complete line configuration instance.

    Carriers are stored sorted by ascending frequency (ties keep input order);
    all vector indices, band ranges and the tie-break vector refer to this
    order.
    """

    def __init__(
        self,
        carriers: Sequence[Carrier],
        total_power: Number,
        max_level_diff: int = 0,
        bands: Sequence[Band] = (),
        name: str = "",
    ) -> None:
        if not carriers:
            raise ConfigError("ConfigProblem requires at least one carrier")
        for c in carriers:
            if not isinstance(c, Carrier):
                raise ConfigError("carriers must be Carrier instances")
        if not _is_number(total_power) or total_power < 0:
            raise ConfigError("total_power must be a non-negative real number")
        if not isinstance(max_level_diff, int) or isinstance(max_level_diff, bool):
            raise ConfigError("max_level_diff must be an integer")
        if max_level_diff < 0:
            raise ConfigError("max_level_diff must be non-negative")

        # Frequency ascending; stable sort preserves input order on ties.
        ordered = sorted(
            enumerate(carriers), key=lambda pair: (float(pair[1].frequency), pair[0])
        )
        self._carriers: tuple[Carrier, ...] = tuple(c for _, c in ordered)
        self._frequency_order: tuple[int, ...] = tuple(orig for orig, _ in ordered)
        self._frequencies: tuple[float, ...] = tuple(
            float(c.frequency) for c in self._carriers
        )
        self.total_power: Number = total_power
        self.max_level_diff: int = max_level_diff
        self.bands: tuple[Band, ...] = tuple(bands)
        self.name: str = name

        self._band_indices: tuple[tuple[int, ...], ...] = tuple(
            band.resolve_indices(self._frequencies, self.n) for band in self.bands
        )
        membership: list[list[int]] = [[] for _ in range(self.n)]
        for bk, idxs in enumerate(self._band_indices):
            for i in idxs:
                membership[i].append(bk)
        self._carrier_bands: tuple[tuple[int, ...], ...] = tuple(
            tuple(m) for m in membership
        )

        active_edges: set[tuple[int, int]] = set()
        for i in range(self.n - 1):
            if not self._carriers[i].masked and not self._carriers[i + 1].masked:
                active_edges.add((i, i + 1))
        self._active_edges: frozenset[tuple[int, int]] = frozenset(active_edges)
        # Neighbour positions in ascending frequency order, limited to edges
        # whose adjacency constraint is active (masked carriers cut chains).
        self._neighbors: tuple[tuple[int, ...], ...] = tuple(
            tuple(
                x
                for x in (i - 1, i + 1)
                if 0 <= x < self.n
                and (min(i, x), max(i, x)) in self._active_edges
            )
            for i in range(self.n)
        )

    # ---- properties ----------------------------------------------------
    @property
    def carriers(self) -> tuple[Carrier, ...]:
        return self._carriers

    @property
    def n(self) -> int:
        return len(self._carriers)

    @property
    def frequencies(self) -> tuple[float, ...]:
        return self._frequencies

    @property
    def frequency_order(self) -> tuple[int, ...]:
        """Original input positions corresponding to the sorted carriers."""
        return self._frequency_order

    @property
    def band_indices(self) -> tuple[tuple[int, ...], ...]:
        return self._band_indices

    @property
    def carrier_band_membership(self) -> tuple[tuple[int, ...], ...]:
        return self._carrier_bands

    @property
    def active_edges(self) -> frozenset[tuple[int, int]]:
        """Adjacency edges whose constraint is active (both ends unmasked)."""
        return self._active_edges

    @property
    def neighbors(self) -> tuple[tuple[int, ...], ...]:
        return self._neighbors

    @property
    def masked_positions(self) -> tuple[int, ...]:
        return tuple(i for i, c in enumerate(self._carriers) if c.masked)

    def carrier(self, position: int) -> Carrier:
        return self._carriers[position]

    # ---- table replacement / recompute support -------------------------
    def with_table(
        self, position: int, table: PowerTable | Sequence[Number]
    ) -> "ConfigProblem":
        """Return a new problem with the table at ``position`` replaced.

        A ``PowerTable`` is used directly; a plain sequence is interpreted as
        the contiguous per-tier powers (index == integer tier).
        """
        pos = int(position)
        if not 0 <= pos < self.n:
            raise ConfigError(f"carrier position {pos} out of range [0, {self.n})")
        new_table = table if isinstance(table, PowerTable) else PowerTable(powers=table)
        carriers = list(self._carriers)
        old = carriers[pos]
        carriers[pos] = Carrier(
            frequency=old.frequency,
            table=new_table,
            name=old.name,
            masked=old.masked,
        )
        return ConfigProblem(
            carriers,
            total_power=self.total_power,
            max_level_diff=self.max_level_diff,
            bands=self.bands,
            name=self.name,
        )

    def with_tables(
        self, replacements: Mapping[int, PowerTable | Sequence[Number]]
    ) -> "ConfigProblem":
        """Return a new problem replacing several carrier tables by position."""
        problem = self
        for pos, table in replacements.items():
            problem = problem.with_table(pos, table)
        return problem

    def replace_table_segment(
        self, position: int, start_level: int, new_powers: Sequence[Number]
    ) -> "ConfigProblem":
        """Replace a contiguous segment of one carrier's measured table."""
        old_table = self._carriers[int(position)].table
        new_table = old_table.with_replaced_segment(start_level, new_powers)
        return self.with_table(position, new_table)

    # ---- serialization --------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "total_power": _json_number(self.total_power),
            "max_level_diff": self.max_level_diff,
            "carriers": [c.to_dict() for c in self._carriers],
            "bands": [b.to_dict() for b in self.bands],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ConfigProblem":
        carriers = [Carrier.from_dict(c) for c in data["carriers"]]
        bands = [Band.from_dict(b) for b in data.get("bands", ())]
        return cls(
            carriers,
            total_power=data["total_power"],
            max_level_diff=int(data.get("max_level_diff", 0)),
            bands=bands,
            name=data.get("name", ""),
        )

    def __repr__(self) -> str:
        return (
            f"ConfigProblem(n={self.n}, total_power={self.total_power!r}, "
            f"D={self.max_level_diff}, bands={len(self.bands)}, "
            f"masked={self.masked_positions})"
        )

"""Data model for the sealed-box evidence reconciliation module.

All masses are integers expressed in the smallest measurement unit of the
scales (the *unit*).  Nothing in this package uses floating point: readings,
tolerances, tare masses, precision and known item masses are all ``int``.

Vocabulary
----------
``item_id``    stable identifier of a piece of evidence.
``box_id``     stable identifier of a sealed box.
``seal_id``    the seal number written on the seal.  A box may be opened and
               re-sealed with the *same* seal number, so one seal id can
               appear on several weighing records of the same box.
``tare_id``    identifier of a physical empty box ("皮重").  A tare is
               registered for exactly one box and its mass may be known
               exactly, known within a tolerance, or unknown.
``scale_id``   identifier of a scale.  A scale has a characterised bias
               (systematic offset) per item slot and a display precision.
``weighing``   one gross-weight reading of a box.
``leg``        one hand-over action moving one item across the box boundary:
               ``OUT`` (from the box to the bench) or ``IN`` (back into the
               box).
``chain``      the ordered hand-over chain of one box, interleaved with the
               weighings taken between legs.

Measurement model
-----------------
A gross reading ``R`` of a box on scale ``s`` with tare ``T`` and true
contents ``C`` is::

    R = C + T + b_s + r

where

* ``b_s`` is the scale bias: one integer, fixed for the whole record set and
  identical for *every* reading taken on scale ``s`` (this is how "复称沿用
  同一台秤的偏差" is modelled);
* ``r`` is the display residue of that single reading, an integer in
  ``[-p//2, p//2]`` for a scale of precision ``p`` (rounding to the nearest
  multiple of ``p``).  ``p == 1`` means the reading is exact.

Solving for the contents gives ``C = R - T - b_s - r``; tare, bias and
reading resolution therefore all matter.  A single-item weighing uses the
same model with ``T = 0``.

The model contains no notion of "tampering" or "attack"; it only expresses
the conservation statement "each item has one invariant mass" and asks which
readings are jointly consistent with it.  Everything reported is a
consequence of the supplied records.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, List, Optional, Tuple

#: A leg moves the item from inside the box to the bench.
OUT = "OUT"
#: A leg moves the item from the bench back into the box.
IN = "IN"
DIRECTIONS = (OUT, IN)


class ModelError(ValueError):
    """Raised when the input record set is structurally malformed."""


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


@dataclass(frozen=True)
class Scale:
    """A scale, its allowed bias range and its reading precision.

    ``bias_bounds`` is a **set of closed integer intervals**
    ``((lo, hi), ...)``.  The true bias ``b`` must lie in at least one of
    them.  A single interval is the ordinary case; several intervals express
    a non-convex allowed range, such as "either dead-on or clearly offset":
    ``((-1, 1), (8, 12))``.

    ``precision`` ``p`` is the display resolution in units: a reading ``R``
    is consistent with a true gross mass ``G`` when ``|G - R| <= p // 2``.
    ``p == 1`` therefore means the reading is exact.  Every reading on a
    scale carries the *same* bias ``b`` (this is how a re-weighing that
    "沿用同一台秤的偏差" is modelled).
    """

    scale_id: str
    bias_bounds: Tuple[Tuple[int, int], ...] = ((0, 0),)
    precision: int = 1
    #: Scales that are declared to share one bias value use the same
    #: ``bias_group``.  ``None`` means "this scale's bias is its own".
    #: Re-weighings that continue on the same physical scale already share a
    #: ``scale_id``; this field expresses the further statement "this other
    #: scale carries the same systematic offset".
    bias_group: Optional[str] = None
    remark: str = ""

    @property
    def bias_key(self) -> str:
        return self.bias_group if self.bias_group is not None else self.scale_id

    def __post_init__(self) -> None:
        if not self.scale_id or not isinstance(self.scale_id, str):
            raise ModelError("scale_id must be a non-empty string")
        if not _is_int(self.precision) or self.precision < 1:
            raise ModelError(
                f"scale {self.scale_id!r}: precision must be an int >= 1, "
                f"got {self.precision!r}"
            )
        if not self.bias_bounds:
            raise ModelError(f"scale {self.scale_id!r}: bias_bounds must not be empty")
        seen = set()
        for interval in self.bias_bounds:
            if not isinstance(interval, tuple) or len(interval) != 2:
                raise ModelError(f"scale {self.scale_id!r}: each bound must be (lo, hi)")
            lo, hi = interval
            if not _is_int(lo) or not _is_int(hi):
                raise ModelError(f"scale {self.scale_id!r}: bounds must be ints")
            if lo > hi:
                raise ModelError(
                    f"scale {self.scale_id!r}: interval ({lo}, {hi}) is inverted"
                )
            if interval in seen:
                raise ModelError(
                    f"scale {self.scale_id!r}: duplicate interval {interval}"
                )
            seen.add(interval)

    @property
    def residual_bounds(self) -> Tuple[int, int]:
        """Allowed rounding residue ``r`` for one reading (closed interval)."""
        half = self.precision // 2
        return (-half, half)

    def each_bias(self) -> Iterable[int]:
        for lo, hi in self.bias_bounds:
            yield from range(lo, hi + 1)

    def allows(self, bias: int) -> bool:
        return any(lo <= bias <= hi for lo, hi in self.bias_bounds)

    def nearest_bias(self, bias: int) -> int:
        """A permitted bias with the smallest distance to ``bias``.

        On an exact tie between two intervals the one listed first wins.
        """
        best = None
        best_d = None
        for lo, hi in self.bias_bounds:
            cand = lo if bias < lo else hi if bias > hi else bias
            d = abs(cand - bias)
            if best is None or d < best_d:
                best, best_d = cand, d
        assert best is not None
        return best


@dataclass(frozen=True)
class Tare:
    """A physical empty box with its known / bounded / unknown mass.

    * ``mass`` given and ``tolerance == 0``: exact tare.
    * ``mass`` given and ``tolerance > 0``: tare in ``mass ± tolerance``.
    * ``mass is None``: unknown non-negative tare; the records determine it.

    A tare id belongs to one box.  Re-using one tare id across a re-seal
    asserts "the empty box was the same", which is exactly the assertion a
    changed liner ("换内衬") breaks.
    """

    tare_id: str
    box_id: str
    mass: Optional[int] = None
    tolerance: int = 0

    def __post_init__(self) -> None:
        if not self.tare_id or not isinstance(self.tare_id, str):
            raise ModelError("tare_id must be a non-empty string")
        if not self.box_id or not isinstance(self.box_id, str):
            raise ModelError(f"tare {self.tare_id!r}: box_id must be a non-empty string")
        if self.mass is not None:
            if not _is_int(self.mass) or self.mass < 0:
                raise ModelError(f"tare {self.tare_id!r}: mass must be an int >= 0 or None")
        if not _is_int(self.tolerance) or self.tolerance < 0:
            raise ModelError(f"tare {self.tare_id!r}: tolerance must be an int >= 0")
        if self.mass is None and self.tolerance != 0:
            raise ModelError(
                f"tare {self.tare_id!r}: tolerance is meaningless when mass is unknown"
            )


@dataclass(frozen=True)
class KnownItemMass:
    """A single piece of evidence weighed on its own (outside any box).

    ``scale_id is None``: ``mass`` is an exact certificate value.
    ``scale_id`` set: ``mass`` is the *reading* of a one-item weighing on that
    scale, so the scale bias and precision apply and the true item mass is
    constrained rather than fixed.
    """

    item_id: str
    mass: int
    scale_id: Optional[str] = None

    def __post_init__(self) -> None:
        if not self.item_id or not isinstance(self.item_id, str):
            raise ModelError("known item mass needs a non-empty item_id")
        if not _is_int(self.mass) or self.mass < 0:
            raise ModelError(
                f"known item mass {self.item_id!r}: mass must be an int >= 0"
            )


@dataclass(frozen=True)
class Weighing:
    """One gross-weight reading of a box."""

    record_id: str
    box_id: str
    seal_id: str
    tare_id: str
    scale_id: str
    reading: int

    def __post_init__(self) -> None:
        for name in ("record_id", "box_id", "seal_id", "tare_id", "scale_id"):
            value = getattr(self, name)
            if not value or not isinstance(value, str):
                raise ModelError(
                    f"weighing {self.record_id!r}: {name} must be a non-empty string"
                )
        if not _is_int(self.reading) or self.reading < 0:
            raise ModelError(
                f"weighing {self.record_id!r}: reading must be an int >= 0"
            )


@dataclass(frozen=True)
class Leg:
    """One hand-over action for one item.

    ``qty`` pins the item's mass when the hand-over record states it.  Two
    legs that pin the same item to different masses make the record set
    inconsistent; the report then names both legs.  ``qty`` is a non-negative
    mass; the sign follows from ``direction``.
    """

    leg_id: str
    item_id: str
    direction: str
    qty: Optional[int] = None
    note: str = ""

    def __post_init__(self) -> None:
        if not self.leg_id or not isinstance(self.leg_id, str):
            raise ModelError("leg_id must be a non-empty string")
        if not self.item_id or not isinstance(self.item_id, str):
            raise ModelError(f"leg {self.leg_id!r}: item_id must be a non-empty string")
        if self.direction not in DIRECTIONS:
            raise ModelError(
                f"leg {self.leg_id!r}: direction must be one of {DIRECTIONS}, "
                f"got {self.direction!r}"
            )
        if self.qty is not None:
            if not _is_int(self.qty) or self.qty < 0:
                raise ModelError(f"leg {self.leg_id!r}: qty must be an int >= 0 or None")


@dataclass(frozen=True)
class Chain:
    """Membership and hand-over order of one box.

    ``initial_members`` lists the item ids inside the box when the chain
    starts.  ``legs`` is the ordered hand-over chain.  ``boundaries`` pairs
    "number of legs already performed" with the weighing taken at that point:
    ``boundaries=((0, W0), (2, W1))`` means "weigh before any leg, perform two
    legs, weigh again".

    ``base_mass`` is the mass of any contents that stay inside the box for
    the whole chain and are not itemised as members (defaults to 0).  It lets
    a box carry packaging or dunnage without inventing an item id.
    """

    box_id: str
    seal_id: str
    legs: Tuple[Leg, ...] = ()
    boundaries: Tuple[Tuple[int, Weighing], ...] = ()
    initial_members: Tuple[str, ...] = ()
    base_mass: int = 0

    def __post_init__(self) -> None:
        if not self.box_id or not isinstance(self.box_id, str):
            raise ModelError("chain box_id must be a non-empty string")
        if not self.seal_id or not isinstance(self.seal_id, str):
            raise ModelError(f"chain {self.box_id!r}: seal_id must be a non-empty string")
        if not _is_int(self.base_mass) or self.base_mass < 0:
            raise ModelError(f"chain {self.box_id!r}: base_mass must be an int >= 0")
        if len(set(self.initial_members)) != len(self.initial_members):
            raise ModelError(f"chain {self.box_id!r}: duplicate initial member")
        inside = set(self.initial_members)
        seen_legs = set()
        for leg in self.legs:
            if not isinstance(leg, Leg):
                raise ModelError("chain legs must be Leg instances")
            if leg.leg_id in seen_legs:
                raise ModelError(f"chain {self.box_id!r}: duplicate leg_id {leg.leg_id!r}")
            seen_legs.add(leg.leg_id)
            if leg.direction == OUT:
                if leg.item_id not in inside:
                    raise ModelError(
                        f"chain {self.box_id!r}: leg {leg.leg_id!r} takes out "
                        f"{leg.item_id!r}, which is not inside the box"
                    )
                inside.remove(leg.item_id)
            else:
                if leg.item_id in inside:
                    raise ModelError(
                        f"chain {self.box_id!r}: leg {leg.leg_id!r} puts in "
                        f"{leg.item_id!r}, which is already inside the box"
                    )
                inside.add(leg.item_id)
        counts: List[int] = []
        seen_records = set()
        for count, weigh in self.boundaries:
            if not isinstance(weigh, Weighing):
                raise ModelError("chain boundaries must hold Weighing instances")
            if not _is_int(count) or not (0 <= count <= len(self.legs)):
                raise ModelError(
                    f"chain {self.box_id!r}: boundary leg-count {count!r} out of range"
                )
            if weigh.box_id != self.box_id:
                raise ModelError(
                    f"chain {self.box_id!r}: weighing {weigh.record_id!r} belongs "
                    f"to box {weigh.box_id!r}"
                )
            if weigh.record_id in seen_records:
                raise ModelError(
                    f"chain {self.box_id!r}: duplicate record {weigh.record_id!r}"
                )
            seen_records.add(weigh.record_id)
            counts.append(count)
        if counts != sorted(counts):
            raise ModelError(
                f"chain {self.box_id!r}: boundaries must be listed in hand-over order"
            )
        if len(set(counts)) != len(counts):
            raise ModelError(
                f"chain {self.box_id!r}: two weighings share the same boundary slot"
            )

    def contents_at(self, index: int) -> frozenset:
        """Item ids inside the box after exactly ``index`` hand-over legs."""
        if not _is_int(index) or not (0 <= index <= len(self.legs)):
            raise ModelError(
                f"chain {self.box_id!r}: leg index {index!r} out of range "
                f"0..{len(self.legs)}"
            )
        inside = set(self.initial_members)
        for leg in self.legs[:index]:
            if leg.direction == OUT:
                inside.remove(leg.item_id)
            else:
                inside.add(leg.item_id)
        return frozenset(inside)

    def leg_index(self, leg_id: str) -> int:
        for i, leg in enumerate(self.legs):
            if leg.leg_id == leg_id:
                return i
        raise ModelError(f"chain {self.box_id!r}: unknown leg_id {leg_id!r}")

    def legs_between(self, first_count: int, last_count: int) -> Tuple[Leg, ...]:
        """Legs performed strictly after ``first_count`` up to ``last_count``."""
        if first_count > last_count:
            first_count, last_count = last_count, first_count
        return tuple(self.legs[first_count:last_count])


@dataclass
class Scenario:
    """A complete, self-contained record set.

    The four collections are the public input API: scales (bias range and
    precision, one per physical scale), tares, a few single-item weighings,
    and the per-box hand-over chains with their gross readings.
    """

    scales: Tuple[Scale, ...] = ()
    tares: Tuple[Tare, ...] = ()
    known_item_masses: Tuple[KnownItemMass, ...] = ()
    chains: Tuple[Chain, ...] = ()

    def __post_init__(self) -> None:
        self.scales = tuple(self.scales)
        self.tares = tuple(self.tares)
        self.known_item_masses = tuple(self.known_item_masses)
        self.chains = tuple(self.chains)

        scale_ids = [s.scale_id for s in self.scales]
        if len(set(scale_ids)) != len(scale_ids):
            raise ModelError("duplicate scale_id in scenario")
        tare_ids = [t.tare_id for t in self.tares]
        if len(set(tare_ids)) != len(tare_ids):
            raise ModelError("duplicate tare_id in scenario")
        box_ids = [c.box_id for c in self.chains]
        if len(set(box_ids)) != len(box_ids):
            raise ModelError("duplicate chain box_id in scenario")

        known_ids = set()
        for k in self.known_item_masses:
            if k.item_id in known_ids:
                raise ModelError(f"duplicate known item mass for {k.item_id!r}")
            known_ids.add(k.item_id)
            if k.scale_id is not None and k.scale_id not in scale_ids:
                raise ModelError(
                    f"known item mass {k.item_id!r}: unknown scale {k.scale_id!r}"
                )

        tare_by_id = {t.tare_id: t for t in self.tares}
        record_ids = set()
        for chain in self.chains:
            for _count, weigh in chain.boundaries:
                if weigh.record_id in record_ids:
                    raise ModelError(
                        f"duplicate record_id {weigh.record_id!r} in scenario"
                    )
                record_ids.add(weigh.record_id)
                if weigh.scale_id not in scale_ids:
                    raise ModelError(
                        f"weighing {weigh.record_id!r}: unknown scale {weigh.scale_id!r}"
                    )
                tare = tare_by_id.get(weigh.tare_id)
                if tare is None:
                    raise ModelError(
                        f"weighing {weigh.record_id!r}: unknown tare {weigh.tare_id!r}"
                    )
                if tare.box_id != weigh.box_id:
                    raise ModelError(
                        f"weighing {weigh.record_id!r}: tare {tare.tare_id!r} belongs "
                        f"to box {tare.box_id!r}, not {weigh.box_id!r}"
                    )

    @property
    def scale_map(self) -> dict:
        return {s.scale_id: s for s in self.scales}

    @property
    def tare_map(self) -> dict:
        return {t.tare_id: t for t in self.tares}

    @property
    def known_map(self) -> dict:
        return {k.item_id: k for k in self.known_item_masses}

    @property
    def chain_map(self) -> dict:
        return {c.box_id: c for c in self.chains}

    def all_weighings(self) -> List[Weighing]:
        out: List[Weighing] = []
        for chain in self.chains:
            for _count, weigh in chain.boundaries:
                out.append(weigh)
        return out

    def weighing_map(self) -> dict:
        return {w.record_id: w for w in self.all_weighings()}

    def item_ids(self) -> List[str]:
        items = set()
        for chain in self.chains:
            items.update(chain.initial_members)
            for leg in chain.legs:
                items.add(leg.item_id)
                if leg.qty is not None:
                    items.add(leg.item_id)
        items.update(k.item_id for k in self.known_item_masses)
        return sorted(items)

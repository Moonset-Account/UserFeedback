"""Translate a :class:`~evidence_recon.models.Scenario` into integer
constraints, optionally splitting one item's mass at a specified out-and-back
event.

Variable naming
---------------
``m:<item>``       mass of an evidence item (invariant across the records)
``t:<tare>``       effective tare mass of one physical empty box
``b:<group>``      bias of one scale (or of a group of scales declared to
                   share a bias)

The split model (used only to evaluate one in/out event) replaces the single
``m:<item>`` of the queried item with ``m:<item>:pre`` and
``m:<item>:post``.

Constraint form
---------------
Each gross reading becomes one constraint::

    lo <= t:<tare> + sum(m:<item> for items inside) + b:<group> <= hi

with ``lo = reading - base_mass - half_precision`` and
``hi = reading - base_mass + half_precision``.  The per-reading rounding
residue has been folded into the ``+/- half_precision`` slack, so no residue
variables are needed.  A single-item weighing is the same with no tare.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from .models import ModelError, Scenario
from .solver import Constraint, Segments, normalize

# variable name helpers -----------------------------------------------------
def item_var(item_id: str) -> str:
    return f"m:{item_id}"


def tare_var(tare_id: str) -> str:
    return f"t:{tare_id}"


def bias_var(group: str) -> str:
    return f"b:{group}"


def bias_group_of(scale) -> str:
    return scale.bias_key


def intersect_segments(a: Segments, b: Segments) -> Segments:
    out: List[Tuple[int, int]] = []
    i = j = 0
    while i < len(a) and j < len(b):
        lo = max(a[i][0], b[j][0])
        hi = min(a[i][1], b[j][1])
        if lo <= hi:
            out.append((lo, hi))
        if a[i][1] < b[j][1]:
            i += 1
        else:
            j += 1
    return normalize(out)


def _as_segments(intervals) -> Segments:
    return normalize(intervals)


def _intersect(a: Segments, b: Segments) -> Segments:
    """Intersection of two normalised segment sets."""
    out: List[Tuple[int, int]] = []
    i = j = 0
    while i < len(a) and j < len(b):
        lo = max(a[i][0], b[j][0])
        hi = min(a[i][1], b[j][1])
        if lo <= hi:
            out.append((lo, hi))
        if a[i][1] < b[j][1]:
            i += 1
        else:
            j += 1
    return normalize(out)


@dataclass
class ConstraintMeta:
    """Provenance of one constraint, for reporting."""

    kind: str                      # "weighing" | "known"
    record_id: str
    box_id: str = ""
    seal_id: str = ""
    leg_count: int = -1
    reading: int = 0
    items: Tuple[str, ...] = ()
    tare_id: str = ""
    scale_id: str = ""
    bias_group: str = ""

    def describe(self) -> str:
        if self.kind == "weighing":
            return (
                f"{self.record_id} (box {self.box_id}, seal {self.seal_id}, "
                f"after {self.leg_count} hand-over(s), reading {self.reading})"
            )
        return f"{self.record_id} (single-item weighing, reading {self.reading})"


@dataclass
class BuiltModel:
    domains: Dict[str, Segments]
    constraints: List[Constraint]
    meta: List[ConstraintMeta]
    scale_map: dict
    tare_map: dict
    #: implied "difference" constraints between consecutive weighings of one
    #: chain, each tagged with the record ids it is derived from.  They are
    #: redundant (implied by the record constraints) and only exist to make
    #: propagation strong; they never change the solution set.
    aux: List[Tuple[Constraint, Tuple[str, ...]]] = field(default_factory=list)
    pre_name: Optional[str] = None
    post_name: Optional[str] = None
    split: Optional[Tuple[str, int, int]] = None

    def weighing_constraints(self) -> List[int]:
        return [i for i, m in enumerate(self.meta) if m.kind == "weighing"]

    def constraint_for(self, record_id: str) -> Constraint:
        for con, meta in zip(self.constraints, self.meta):
            if meta.record_id == record_id:
                return con
        raise KeyError(record_id)

    def aux_for(self, record_ids: Sequence[str],
                include_aux: bool = True) -> List[Constraint]:
        """Aux constraints whose every parent record is in ``record_ids``."""
        if not include_aux:
            return []
        keep = set(record_ids)
        return [con for con, parents in self.aux if set(parents) <= keep]

    def all_constraints(self, record_ids: Optional[Sequence[str]] = None,
                        include_aux: bool = True) -> List[Constraint]:
        """Record constraints (all, or those in ``record_ids``) plus valid aux."""
        if record_ids is None:
            base = list(self.constraints)
            ids = [m.record_id for m in self.meta]
        else:
            keep = set(record_ids)
            base = [c for c, m in zip(self.constraints, self.meta)
                    if m.record_id in keep]
            ids = list(record_ids)
        return base + self.aux_for(ids, include_aux)


def _global_upper(scenario: Scenario) -> int:
    readings = [w.reading for w in scenario.all_weighings()]
    readings += [k.mass for k in scenario.known_item_masses]
    max_reading = max(readings) if readings else 0
    bias_slack = 0
    half_slack = 0
    for scale in scenario.scales:
        for lo, hi in scale.bias_bounds:
            bias_slack = max(bias_slack, abs(lo), abs(hi))
        half_slack = max(half_slack, scale.precision // 2)
    return max_reading + bias_slack + half_slack + 1


def build_model(scenario: Scenario,
                split: Optional[Tuple[str, int, int]] = None) -> BuiltModel:
    """Build the integer model.

    ``split`` is ``(item_id, out_leg_index, in_leg_index)``.  When given, that
    item's mass becomes two variables around the excursion.
    """
    scale_map = scenario.scale_map
    tare_map = scenario.tare_map
    upper = _global_upper(scenario)

    # ---- item variable names ------------------------------------------
    split_item = out_index = in_index = None
    if split is not None:
        split_item, out_index, in_index = split
        if out_index < 0 or in_index <= out_index:
            raise ModelError("split needs out_leg_index < in_leg_index")
        _validate_split(scenario, split_item, out_index, in_index)

    def vars_for_item(item_id: str) -> Tuple[str, Optional[str]]:
        if split_item is not None and item_id == split_item:
            return item_var(item_id) + ":pre", item_var(item_id) + ":post"
        return item_var(item_id), None

    domains: Dict[str, Segments] = {}

    # item mass domains
    known_map = scenario.known_map
    for chain in scenario.chains:
        for item_id in chain.initial_members:
            _ensure_item_domain(domains, item_id, known_map, vars_for_item, upper)
        for leg in chain.legs:
            _ensure_item_domain(domains, leg.item_id, known_map, vars_for_item, upper)
    for k in scenario.known_item_masses:
        _ensure_item_domain(domains, k.item_id, known_map, vars_for_item, upper)

    # leg quantities pin an item's mass exactly when the hand-over record
    # states one; two different stated quantities for the same item are an
    # outright data conflict that no weighing can repair.
    stated: Dict[str, int] = {}
    for chain in scenario.chains:
        for leg in chain.legs:
            if leg.qty is None:
                continue
            if leg.item_id in stated and stated[leg.item_id] != leg.qty:
                raise ModelError(
                    f"item {leg.item_id!r} is stated to weigh both "
                    f"{stated[leg.item_id]} (earlier leg) and {leg.qty} "
                    f"(leg {leg.leg_id!r})"
                )
            stated[leg.item_id] = leg.qty
    for item_id, qty in stated.items():
        pre, post = vars_for_item(item_id)
        for name in filter(None, (pre, post)):
            domains[name] = _intersect(domains[name], ((qty, qty),))
            if not domains[name]:
                raise ModelError(
                    f"item {item_id!r}: stated quantity {qty} contradicts "
                    f"its certificate or prior constraint"
                )

    # tare domains
    for tare in scenario.tares:
        if tare.mass is None:
            segs: Segments = ((0, upper),)
        else:
            lo = max(0, tare.mass - tare.tolerance)
            hi = tare.mass + tare.tolerance
            segs = ((lo, min(hi, upper)),) if lo <= upper else ()
        if not segs:
            raise ModelError(
                f"tare {tare.tare_id!r}: declared range lies above the physical "
                f"upper bound"
            )
        domains[tare_var(tare.tare_id)] = normalize(segs)

    # bias domains per group (intersection of member scale ranges)
    group_bounds: Dict[str, Optional[Segments]] = {}
    group_scales: Dict[str, List[str]] = {}
    for scale in scenario.scales:
        group = bias_group_of(scale)
        group_scales.setdefault(group, []).append(scale.scale_id)
        segs = _as_segments(scale.bias_bounds)
        if group not in group_bounds:
            group_bounds[group] = segs
        else:
            assert group_bounds[group] is not None
            group_bounds[group] = intersect_segments(group_bounds[group], segs)
    for group, segs in group_bounds.items():
        if not segs:
            raise ModelError(
                f"bias group {group!r}: member scales {group_scales[group]} have "
                f"disjoint allowed bias ranges"
            )
        domains[bias_var(group)] = segs

    constraints: List[Constraint] = []
    meta: List[ConstraintMeta] = []

    # ---- weighing constraints -----------------------------------------
    for chain in scenario.chains:
        for count, weigh in chain.boundaries:
            scale = scale_map[weigh.scale_id]
            half = scale.precision // 2
            inside = sorted(chain.contents_at(count))
            terms: List[Tuple[str, int]] = [(tare_var(weigh.tare_id), 1)]
            used_items = []
            for item_id in inside:
                pre, post = vars_for_item(item_id)
                if post is None:
                    name = pre
                else:
                    if count <= out_index:
                        name = pre
                    elif count >= in_index + 1:
                        name = post
                    else:
                        # item is outside the box in this interval -- cannot be
                        # inside; membership validation should prevent this.
                        raise ModelError(
                            f"weighing {weigh.record_id!r}: split item {item_id!r} "
                            f"would be inside at boundary {count}"
                        )
                terms.append((name, 1))
                used_items.append(item_id)
            terms.append((bias_var(bias_group_of(scale)), 1))
            base = weigh.reading - chain.base_mass
            constraints.append(
                Constraint(terms=tuple(terms), lo=base - half, hi=base + half)
            )
            meta.append(ConstraintMeta(
                kind="weighing",
                record_id=weigh.record_id,
                box_id=weigh.box_id,
                seal_id=weigh.seal_id,
                leg_count=count,
                reading=weigh.reading,
                items=tuple(used_items),
                tare_id=weigh.tare_id,
                scale_id=weigh.scale_id,
                bias_group=bias_group_of(scale),
            ))

    # ---- known single-item weighings ----------------------------------
    for k in scenario.known_item_masses:
        pre, post = vars_for_item(k.item_id)
        if k.scale_id is None:
            # exact certificate: restrict the domain(s) directly
            for name in filter(None, (pre, post)):
                domains[name] = ((k.mass, k.mass),)
            continue
        scale = scale_map[k.scale_id]
        half = scale.precision // 2
        for name in filter(None, (pre, post)):
            constraints.append(Constraint(
                terms=((name, 1), (bias_var(bias_group_of(scale)), 1)),
                lo=k.mass - half,
                hi=k.mass + half,
            ))
            meta.append(ConstraintMeta(
                kind="known",
                record_id=f"known:{k.item_id}",
                reading=k.mass,
                items=(k.item_id,),
                scale_id=k.scale_id,
                bias_group=bias_group_of(scale),
            ))

    # ---- implied difference constraints between consecutive weighings ----
    # Two consecutive weighings of one chain differ only by the items that
    # moved in between and by the difference of their tares/biases.  That
    # relation is implied by the two record constraints; adding it makes
    # bounds propagation far stronger (it directly bounds each moved item's
    # mass) without changing the solution set.  It is obtained *mechanically*
    # as the difference of the two record constraints, so it is correct by
    # construction even in the split model.  Each aux constraint is tagged with
    # the record ids it derives from so it can be dropped with either parent.
    aux: List[Tuple[Constraint, Tuple[str, ...]]] = []
    con_by_record = {m.record_id: c for c, m in zip(constraints, meta)
                     if m.kind == "weighing"}
    for chain in scenario.chains:
        ordered = sorted(chain.boundaries, key=lambda cb: cb[0])
        for (c_a, w_a), (c_b, w_b) in zip(ordered, ordered[1:]):
            con_a = con_by_record[w_a.record_id]
            con_b = con_by_record[w_b.record_id]
            diff: Dict[str, int] = {}
            for name, coeff in con_b.terms:
                diff[name] = diff.get(name, 0) + coeff
            for name, coeff in con_a.terms:
                diff[name] = diff.get(name, 0) - coeff
            terms = tuple((n, c) for n, c in diff.items() if c != 0)
            if not terms:
                continue
            lo = con_b.lo - con_a.hi
            hi = con_b.hi - con_a.lo
            aux.append((
                Constraint(terms=terms, lo=lo, hi=hi),
                (w_a.record_id, w_b.record_id),
            ))

    return BuiltModel(
        domains=domains,
        constraints=constraints,
        meta=meta,
        scale_map=scale_map,
        tare_map=tare_map,
        aux=aux,
        pre_name=(item_var(split_item) + ":pre") if split_item else None,
        post_name=(item_var(split_item) + ":post") if split_item else None,
        split=split,
    )


def _ensure_item_domain(domains, item_id, known_map, vars_for_item, upper) -> None:
    pre, post = vars_for_item(item_id)
    for name in filter(None, (pre, post)):
        if name in domains:
            continue
        known = known_map.get(item_id)
        if known is not None and known.scale_id is None:
            domains[name] = ((known.mass, known.mass),)
        else:
            domains[name] = ((0, upper),)


def _validate_split(scenario: Scenario, item_id: str,
                    out_index: int, in_index: int) -> None:
    """Check that the split describes a real excursion of ``item_id``."""
    found = False
    for chain in scenario.chains:
        if len(chain.legs) <= max(out_index, in_index):
            continue
        out_leg = chain.legs[out_index]
        in_leg = chain.legs[in_index]
        if out_leg.item_id != item_id or in_leg.item_id != item_id:
            continue
        if out_leg.direction == "OUT" and in_leg.direction == "IN":
            found = True
            break
    if not found:
        raise ModelError(
            f"split for {item_id!r} at legs {out_index}->{in_index} does not "
            f"match an OUT-then-IN excursion in any chain"
        )

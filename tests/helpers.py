"""Shared helpers for the test suite.

The single reliable way to build a *consistent* set of records is to start
from true item masses and a known tare / bias / precision, then let the
helper emit the gross readings.  Tests that want a conflict perturb exactly
one of those emitted readings, so the intended inconsistency is unambiguous.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Tuple

from evidence_recon import Chain, Leg, Scale, Scenario, Tare, Weighing
from evidence_recon.models import IN, OUT


class BoxPlan:
    """Incrementally record a box's hand-over chain and its weighings."""

    def __init__(self, box_id: str, seal_id: str, tare: Tare,
                 initial_members: Sequence[str], base_mass: int = 0):
        self.box_id = box_id
        self.seal_id = seal_id
        self.tare = tare
        self.initial_members = tuple(initial_members)
        self.base_mass = base_mass
        self.legs: List[Leg] = []
        self.boundaries: List[Tuple[int, Weighing]] = []
        self._record_seq = 0

    def leg(self, leg_id: str, item_id: str, direction: str) -> "BoxPlan":
        self.legs.append(Leg(leg_id, item_id, direction))
        return self

    def out(self, leg_id: str, item_id: str) -> "BoxPlan":
        return self.leg(leg_id, item_id, OUT)

    def back(self, leg_id: str, item_id: str) -> "BoxPlan":
        return self.leg(leg_id, item_id, IN)

    def inside_now(self) -> set:
        inside = set(self.initial_members)
        for leg in self.legs:
            if leg.direction == OUT:
                inside.discard(leg.item_id)
            else:
                inside.add(leg.item_id)
        return inside

    def weigh(self, record_id: str, scale: Scale, masses: Dict[str, int],
              bias: int = 0, offset: int = 0) -> "BoxPlan":
        """Emit a consistent gross reading, optionally perturbed by ``offset``.

        ``bias`` is the true bias of ``scale``; ``offset`` is added on top and
        is the *only* way a test introduces an inconsistency.  An unknown tare
        (``mass is None``) is emitted as if it weighed 0; the analysis fits it.
        """
        inside = self.inside_now()
        contents = sum(masses[i] for i in inside) + self.base_mass
        tare_mass = self.tare.mass if self.tare.mass is not None else 0
        reading = contents + tare_mass + bias + offset
        w = Weighing(record_id, self.box_id, self.seal_id,
                     self.tare.tare_id, scale.scale_id, reading)
        self.boundaries.append((len(self.legs), w))
        return self

    def build(self) -> Tuple[Chain, List[str]]:
        chain = Chain(
            box_id=self.box_id,
            seal_id=self.seal_id,
            legs=tuple(self.legs),
            boundaries=tuple(self.boundaries),
            initial_members=self.initial_members,
            base_mass=self.base_mass,
        )
        return chain, [leg.leg_id for leg in self.legs]


def scenario(scales, tares, chains, known=()) -> Scenario:
    return Scenario(
        scales=tuple(scales),
        tares=tuple(tares),
        known_item_masses=tuple(known),
        chains=tuple(chains),
    )


def exact_scale(scale_id: str = "S1") -> Scale:
    return Scale(scale_id, ((0, 0),), 1)

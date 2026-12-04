"""Domain model for the account-recovery drill planner.

A *drill request* bundles everything the paper recovery plan needs:

* :class:`Guardian`\\ s -- the principal-confirmed guardians, the proof kinds
  each of them can present, and the per-guardian maintenance cost of keeping
  them on the standby roster;
* :class:`ProofRequirement`\\ s -- for every proof kind, how many *independent*
  witnesses (positions) are needed;
* conflict relations -- undirected pairs of guardians that may never testify
  in the same arrangement (their testimony would not be independent);
* :class:`OutageScenario`\\ s -- sets of family/institution member ids that may
  be simultaneously unreachable. Ids that are not guardian ids are simply
  non-guardian members and do not affect witness selection.

A proof *position* (slot) is one required witness seat, identified by
``"<proof_type>#<1-based index>"``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from numbers import Real
from typing import Any, Collection, Iterable, Mapping, Sequence

from .errors import DrillInputError


def _nonempty_str(value: Any, what: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise DrillInputError(f"{what} must be a non-empty string, got {value!r}")
    return value


@dataclass(frozen=True)
class Guardian:
    """A confirmed guardian and the proof kinds they can present."""

    id: str
    proof_types: frozenset[str] = field(default_factory=frozenset)
    maintenance_cost: Real = 0.0
    name: str | None = None

    def __post_init__(self) -> None:
        _nonempty_str(self.id, "guardian id")
        try:
            types = frozenset(self.proof_types)  # type: ignore[arg-type]
        except TypeError as exc:
            raise DrillInputError(
                f"guardian {self.id!r}: proof_types must be an iterable of strings"
            ) from exc
        if any(not isinstance(t, str) or not t.strip() for t in types):
            raise DrillInputError(
                f"guardian {self.id!r}: every proof type must be a non-empty string"
            )
        object.__setattr__(self, "proof_types", types)
        cost = self.maintenance_cost
        if isinstance(cost, bool) or not isinstance(cost, Real):
            raise DrillInputError(
                f"guardian {self.id!r}: maintenance_cost must be a number, "
                f"got {cost!r}"
            )
        if cost < 0:
            raise DrillInputError(
                f"guardian {self.id!r}: maintenance_cost must be non-negative, "
                f"got {cost!r}"
            )

    @property
    def can_do(self) -> frozenset[str]:
        return self.proof_types


@dataclass(frozen=True)
class ProofRequirement:
    """How many independent witness positions a single proof kind needs."""

    proof_type: str
    required_witnesses: int = 1

    def __post_init__(self) -> None:
        _nonempty_str(self.proof_type, "proof type")
        count = self.required_witnesses
        if isinstance(count, bool) or not isinstance(count, int):
            raise DrillInputError(
                f"requirement for {self.proof_type!r}: required_witnesses must be "
                f"an integer, got {count!r}"
            )
        if count < 1:
            raise DrillInputError(
                f"requirement for {self.proof_type!r}: required_witnesses must be "
                f">= 1, got {count}"
            )


@dataclass(frozen=True)
class OutageScenario:
    """One simultaneous-unavailability situation.

    ``unavailable`` are member ids (family/institution). Only ids that match a
    confirmed guardian remove a witness candidate; other ids are recorded as
    ignored non-guardian members in the resulting plan.
    """

    id: str
    unavailable: frozenset[str] = field(default_factory=frozenset)
    label: str | None = None

    def __post_init__(self) -> None:
        _nonempty_str(self.id, "outage scenario id")
        try:
            ids = frozenset(self.unavailable)  # type: ignore[arg-type]
        except TypeError as exc:
            raise DrillInputError(
                f"outage scenario {self.id!r}: unavailable must be an iterable of ids"
            ) from exc
        if any(not isinstance(x, str) or not x.strip() for x in ids):
            raise DrillInputError(
                f"outage scenario {self.id!r}: every unavailable id must be a "
                f"non-empty string"
            )
        object.__setattr__(self, "unavailable", ids)


@dataclass(frozen=True)
class Slot:
    """One concrete proof position."""

    slot_id: str
    proof_type: str
    index: int  # 1-based index within its proof type


@dataclass(frozen=True)
class SlotAssignment:
    """Who fills a slot, or ``guardian_id is None`` when it is left open."""

    slot: Slot
    guardian_id: str | None


@dataclass
class DrillRequest:
    """Complete, validated input to the drill planner.

    ``requirements`` accepts either a sequence of :class:`ProofRequirement` or
    a mapping ``{proof_type: count}``. Repeated proof types are merged by
    summing their counts while preserving first-seen order.

    ``conflicts`` is an iterable of ``(guardian_id_a, guardian_id_b)`` pairs.
    Edges are undirected and de-duplicated; endpoints must be known guardian
    ids and self-edges are rejected.
    """

    guardians: Sequence[Guardian]
    requirements: Sequence[ProofRequirement] | Mapping[str, int]
    conflicts: Sequence[tuple[str, str]] = field(default_factory=tuple)
    outages: Sequence[OutageScenario] = field(default_factory=tuple)
    name: str | None = None

    def __post_init__(self) -> None:
        guardians = tuple(self.guardians)
        seen: set[str] = set()
        for g in guardians:
            if not isinstance(g, Guardian):
                raise DrillInputError(
                    "every guardian must be a Guardian instance; got "
                    f"{type(g).__name__}"
                )
            if g.id in seen:
                raise DrillInputError(f"duplicate guardian id: {g.id!r}")
            seen.add(g.id)
        object.__setattr__(self, "guardians", guardians)

        requirements = self._normalize_requirements(self.requirements)
        object.__setattr__(self, "requirements", requirements)

        conflicts = self._normalize_conflicts(self.conflicts, seen)
        object.__setattr__(self, "conflicts", conflicts)

        outages = tuple(self.outages)
        scenario_ids: set[str] = set()
        for s in outages:
            if not isinstance(s, OutageScenario):
                raise DrillInputError(
                    "every outage must be an OutageScenario instance; got "
                    f"{type(s).__name__}"
                )
            if s.id in scenario_ids:
                raise DrillInputError(f"duplicate outage scenario id: {s.id!r}")
            scenario_ids.add(s.id)
        object.__setattr__(self, "outages", outages)

        if self.name is not None and (not isinstance(self.name, str) or not self.name.strip()):
            raise DrillInputError("request name must be a non-empty string or None")

    @staticmethod
    def _normalize_requirements(
        raw: Sequence[ProofRequirement] | Mapping[str, int],
    ) -> tuple[ProofRequirement, ...]:
        merged: dict[str, int] = {}
        order: list[str] = []
        if isinstance(raw, Mapping):
            items: Iterable[tuple[Any, Any]] = raw.items()
            for proof_type, count in items:
                req = ProofRequirement(str(proof_type), count)  # validates
                if req.proof_type not in merged:
                    order.append(req.proof_type)
                    merged[req.proof_type] = 0
                merged[req.proof_type] += req.required_witnesses
        else:
            for req in raw:
                if not isinstance(req, ProofRequirement):
                    raise DrillInputError(
                        "requirements must be ProofRequirement instances or a "
                        "mapping of proof type to count"
                    )
                if req.proof_type not in merged:
                    order.append(req.proof_type)
                    merged[req.proof_type] = 0
                merged[req.proof_type] += req.required_witnesses
        return tuple(
            ProofRequirement(proof_type, merged[proof_type]) for proof_type in order
        )

    @staticmethod
    def _normalize_conflicts(
        raw: Sequence[tuple[str, str]], guardian_ids: Collection[str]
    ) -> tuple[tuple[str, str], ...]:
        edges: set[tuple[str, str]] = set()
        for edge in raw:
            if not isinstance(edge, (tuple, list)) or len(edge) != 2:
                raise DrillInputError(
                    f"conflict relation must be a (guardian_id_a, guardian_id_b) "
                    f"pair, got {edge!r}"
                )
            a, b = edge
            _nonempty_str(a, "conflict endpoint")
            _nonempty_str(b, "conflict endpoint")
            if a == b:
                raise DrillInputError(f"self-conflict is not allowed: {a!r}")
            if a not in guardian_ids or b not in guardian_ids:
                raise DrillInputError(
                    f"conflict relation {a!r}-{b!r} references a guardian that is "
                    "not in the confirmed guardian list"
                )
            if a > b:
                a, b = b, a
            edges.add((a, b))
        return tuple(sorted(edges))

    def slots(self) -> list[Slot]:
        """All proof positions in deterministic requirement order."""
        slots: list[Slot] = []
        for req in self.requirements:
            for index in range(1, req.required_witnesses + 1):
                slots.append(
                    Slot(
                        slot_id=f"{req.proof_type}#{index}",
                        proof_type=req.proof_type,
                        index=index,
                    )
                )
        return slots

    def guardian_index(self) -> dict[str, int]:
        return {g.id: i for i, g in enumerate(self.guardians)}

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> "DrillRequest":
        """Build a request from plain JSON-like data.

        Expected shape::

            {
              "name": "optional",
              "guardians": [
                {"id": "alice", "proof_types": ["id", "kin"],
                 "maintenance_cost": 12, "name": "Alice"}
              ],
              "requirements": {"id": 2, "kin": 2},
              "conflicts": [["alice", "bob"]],
              "outages": [{"id": "s1", "unavailable": ["bob"], "label": "..."}]
            }

        ``requirements`` may alternatively be a list of
        ``{"proof_type": ..., "required_witnesses": ...}`` objects.
        """
        if not isinstance(data, Mapping):
            raise DrillInputError("request data must be a mapping")
        raw_guardians = data.get("guardians")
        if raw_guardians is None:
            raise DrillInputError("missing 'guardians'")
        guardians = []
        for item in raw_guardians:
            if not isinstance(item, Mapping):
                raise DrillInputError("each guardian must be a mapping")
            guardians.append(
                Guardian(
                    id=item["id"],
                    proof_types=item.get("proof_types", frozenset()),
                    maintenance_cost=item.get("maintenance_cost", 0.0),
                    name=item.get("name"),
                )
            )

        raw_requirements = data.get("requirements", {})
        if isinstance(raw_requirements, Mapping):
            requirements: Sequence[ProofRequirement] | Mapping[str, int] = dict(
                raw_requirements
            )
        elif isinstance(raw_requirements, Sequence) and not isinstance(
            raw_requirements, (str, bytes)
        ):
            requirements = tuple(
                ProofRequirement(
                    proof_type=item["proof_type"],
                    required_witnesses=item.get("required_witnesses", 1),
                )
                for item in raw_requirements
            )
        else:
            raise DrillInputError(
                "'requirements' must be a mapping or a list of requirement objects"
            )

        conflicts = tuple(
            (edge[0], edge[1])
            for edge in data.get("conflicts", ())
        )
        outages = tuple(
            OutageScenario(
                id=item["id"],
                unavailable=item.get("unavailable", ()),
                label=item.get("label"),
            )
            for item in data.get("outages", ())
        )
        return cls(
            guardians=guardians,
            requirements=requirements,
            conflicts=conflicts,
            outages=outages,
            name=data.get("name"),
        )

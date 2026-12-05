"""Offline evaluation of duty call plans.

The library answers, with exact rational arithmetic, the following question:

    Given team members and the roles each of them can serve, a sequence of
    call rounds, backup paths that only fire when a receipt (acknowledgement)
    is missing, and shared fault switches with independent rational fault
    probabilities that stay fixed for the whole event, what is the exact
    cumulative probability that, by each minute, two *distinct* people who
    between them cover the required roles (one primary, one independent
    reviewer) have sent their receipts?

Only the Python standard library is used.  All probabilities are carried as
:class:`fractions.Fraction` so every reported number is exact.

Semantic conventions (locked by the test suite)
-------------------------------------------------

* Time is integer minutes starting at ``0``.  ``horizon`` is the last
  minute counted (the task's ten minutes means ``horizon=10``).  The curve
  value at minute ``t`` is ``P(success_minute <= t)``.
* Each shared switch is a binary fault switch: with probability
  ``fault_probability`` it is tripped for the whole event and every call
  whose target list references it fails to reach the person.  Switch draws
  are independent.
* Each person has one discrete delay distribution over non-negative integer
  minutes.  The delay is drawn once per person per event, independently
  across people, and is anchored to the **first successful delivery** of a
  call to that person: receipt minute = first_delivery_minute + delay.
  Repeated calls to the same person neither re-draw the delay nor create a
  second independent guarantee.
* Within a minute ``t`` the processing order is:
  1. receipts due at ``t`` are recorded;
  2. backup/escalation rounds scheduled at ``t`` are evaluated against the
     receipt state *after* step 1 (a receipt at the same minute therefore
     suppresses the backup — the required receipt-before-escalation rule);
  3. scheduled unconditional rounds and fired backup calls are placed;
  4. zero-delay receipts produced by those calls are recorded.
  Success is checked after the whole minute's processing.
* Success requires a matching of the required role slots to two distinct
  responded (receipt-bearing) people.  A single person holding every role
  can never satisfy the two-person requirement.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, Iterable, Mapping, Sequence

__all__ = [
    "ROLE_PRIMARY",
    "ROLE_REVIEWER",
    "as_fraction",
    "DelayDistribution",
    "Member",
    "CallTarget",
    "Switch",
    "BackupTrigger",
    "Round",
    "Plan",
    "Scenario",
]

ROLE_PRIMARY = "primary"
ROLE_REVIEWER = "reviewer"

RationalLike = Fraction | int | str


def as_fraction(value: RationalLike) -> Fraction:
    """Convert a rational probability to an exact :class:`Fraction`.

    Accepts ``Fraction``, ``int`` and strings such as ``"1/3"`` or
    ``"0.25"``.  Floats are rejected because their binary expansion is not
    the intended rational input; loaders that parse JSON convert decimal
    tokens through their source text instead.
    """
    if isinstance(value, Fraction):
        return value
    if isinstance(value, bool):  # bool is an int subclass; be explicit
        return Fraction(1 if value else 0, 1)
    if isinstance(value, int):
        return Fraction(value, 1)
    if isinstance(value, str):
        text = value.strip()
        try:
            return Fraction(text)
        except (ValueError, ZeroDivisionError) as exc:
            raise ValueError(f"cannot parse rational probability {value!r}") from exc
    if isinstance(value, float):
        raise ValueError(
            f"float probability {value!r} is not exact; pass a string like '1/3', "
            "an int or a fractions.Fraction"
        )
    raise TypeError(f"unsupported rational probability type: {type(value)!r}")


class DelayDistribution:
    """Discrete response-delay distribution over whole minutes.

    ``masses`` maps a non-negative integer delay (minutes after the first
    successful call delivery) to its exact probability.  The masses must sum
    to exactly 1.  Use :meth:`from_weights` when the input is given as
    integer relative weights.
    """

    __slots__ = ("masses",)

    def __init__(self, masses: Mapping[int, RationalLike] | Sequence[tuple[int, RationalLike]]):
        if isinstance(masses, Mapping):
            items = list(masses.items())
        else:
            items = list(masses)
        parsed: dict[int, Fraction] = {}
        total = Fraction(0, 1)
        for delay, prob in items:
            if isinstance(delay, bool):
                raise ValueError(f"delay minute must be an int, got {delay!r}")
            if isinstance(delay, str):
                text = delay.strip()
                try:
                    delay = int(text)
                except ValueError as exc:
                    raise ValueError(f"delay minute must be an integer minute, got {delay!r}") from exc
            if not isinstance(delay, int):
                raise ValueError(f"delay minute must be an int, got {delay!r}")
            if delay < 0:
                raise ValueError(f"delay minutes must be non-negative, got {delay}")
            p = as_fraction(prob)
            if p < 0 or p > 1:
                raise ValueError(f"delay probability for {delay} minutes must be in [0, 1], got {p}")
            parsed[delay] = parsed.get(delay, Fraction(0, 1)) + p
            total += p
        if total != 1:
            raise ValueError(
                f"delay distribution probabilities must sum to 1 exactly, got {total} "
                f"({dict(parsed)})"
            )
        self.masses: dict[int, Fraction] = dict(sorted(parsed.items()))

    @classmethod
    def from_weights(cls, weights: Mapping[int, int] | Sequence[tuple[int, int]]) -> "DelayDistribution":
        """Build a distribution from non-negative integer relative weights."""
        if isinstance(weights, Mapping):
            items = list(weights.items())
        else:
            items = list(weights)
        total_weight = sum(int(w) for _, w in items)
        if total_weight <= 0:
            raise ValueError("delay weights must have a positive total")
        return cls({d: Fraction(int(w), total_weight) for d, w in items})

    @classmethod
    def deterministic(cls, minutes: int) -> "DelayDistribution":
        return cls({int(minutes): Fraction(1, 1)})

    def support(self) -> tuple[int, ...]:
        return tuple(self.masses)

    def mass(self, delay: int) -> Fraction:
        return self.masses.get(int(delay), Fraction(0, 1))

    def __repr__(self) -> str:
        body = ", ".join(f"{d}:{p}" for d, p in self.masses.items())
        return f"DelayDistribution({{{body}}})"

    def to_dict(self) -> dict[str, str]:
        return {str(d): str(p) for d, p in self.masses.items()}


@dataclass(frozen=True)
class Member:
    """A team member and the roles they are qualified to serve."""

    id: str
    roles: frozenset[str]

    @classmethod
    def create(cls, member_id: str, roles: Iterable[str]) -> "Member":
        role_set = frozenset(str(r) for r in roles)
        if not member_id or not str(member_id):
            raise ValueError("member id must be non-empty")
        if not role_set:
            raise ValueError(f"member {member_id!r} must have at least one role")
        return cls(id=str(member_id), roles=role_set)

    def can_serve(self, role: str) -> bool:
        return role in self.roles


@dataclass(frozen=True)
class CallTarget:
    """A call record addressed by a switch selector.

    A target selects every call placed in round ``round`` to contact
    ``contact``; when ``contact is None`` it selects every contact of that
    round.  The special round name ``"*"`` (or empty string) matches every
    round, so a switch can be wired to a person-level call path shared by
    several plans.
    """

    round: str | None
    contact: str | None = None

    @classmethod
    def parse(cls, value: Any) -> "CallTarget":
        if isinstance(value, CallTarget):
            return value
        if isinstance(value, str):
            text = value.strip()
            if ":" in text:
                round_name, contact = text.split(":", 1)
                contact = contact.strip() or None
                return cls(round_name.strip() or "*", contact)
            return cls(text or "*", None)
        if isinstance(value, (tuple, list)):
            if len(value) == 1:
                return cls(str(value[0]) or "*", None)
            if len(value) == 2:
                round_name, contact = value
                return cls(
                    None if round_name is None else str(round_name) or "*",
                    None if contact is None else str(contact),
                )
        raise TypeError(f"cannot parse call target {value!r}")

    def matches(self, round_name: str, contact: str) -> bool:
        round_ok = self.round is None or self.round == "*" or self.round == round_name
        contact_ok = self.contact is None or self.contact == contact
        return round_ok and contact_ok

    def to_dict(self) -> list[str | None]:
        round_name = self.round or "*"
        return [round_name] if self.contact is None else [round_name, self.contact]


@dataclass(frozen=True)
class Switch:
    """A shared fault switch.

    The switch is tripped for the whole event with probability
    ``fault_probability`` (an exact rational).  When tripped, every call
    matching one of ``affects`` fails to reach its contact.
    """

    id: str
    fault_probability: Fraction
    affects: tuple[CallTarget, ...] = field(default_factory=tuple)

    @classmethod
    def create(
        cls,
        switch_id: str,
        fault_probability: RationalLike,
        affects: Iterable[CallTarget | str | Sequence[Any]] = (),
    ) -> "Switch":
        p = as_fraction(fault_probability)
        if p < 0 or p > 1:
            raise ValueError(f"switch {switch_id!r} fault probability must be in [0, 1], got {p}")
        targets = tuple(CallTarget.parse(t) for t in affects)
        return cls(id=str(switch_id), fault_probability=p, affects=targets)

    def blocks(self, round_name: str, contact: str, tripped: bool) -> bool:
        return bool(tripped) and any(t.matches(round_name, contact) for t in self.affects)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "fault_probability": str(self.fault_probability),
            "affects": [t.to_dict() for t in self.affects],
        }


@dataclass(frozen=True)
class BackupTrigger:
    """Condition under which a backup round is activated.

    The owning :class:`Round` is evaluated at its own ``at`` minute, after
    that minute's due receipts have been recorded.  It fires only when none
    of the watched people has a receipt by then.  ``watch`` lists explicit
    member ids; when empty, the contacts of ``after_round`` are watched.
    """

    watch: tuple[str, ...] = ()
    after_round: str | None = None

    @classmethod
    def create(
        cls,
        watch: Iterable[str] = (),
        after_round: str | None = None,
    ) -> "BackupTrigger":
        return cls(watch=tuple(str(w) for w in watch), after_round=after_round)

    def watched_ids(self, plan: "Plan") -> tuple[str, ...]:
        if self.watch:
            return self.watch
        if self.after_round is not None:
            for rnd in plan.rounds:
                if rnd.name == self.after_round:
                    return rnd.contacts
        return ()


@dataclass(frozen=True)
class Round:
    """One call round scheduled at integer minute ``at``.

    ``contacts`` are the member ids called in this round (all at the same
    minute).  If ``backup`` is set the round is a conditional backup path:
    its calls are only placed when the trigger's no-receipt condition holds
    at minute ``at``.
    """

    name: str
    at: int
    contacts: tuple[str, ...]
    backup: BackupTrigger | None = None

    @classmethod
    def create(
        cls,
        name: str,
        at: int,
        contacts: Iterable[str],
        backup: BackupTrigger | Mapping[str, Any] | None = None,
    ) -> "Round":
        minute = int(at)
        if isinstance(at, bool) or minute < 0:
            raise ValueError(f"round {name!r} minute must be a non-negative int, got {at!r}")
        contact_tuple = tuple(str(c) for c in contacts)
        if not contact_tuple:
            raise ValueError(f"round {name!r} must have at least one contact")
        trigger: BackupTrigger | None
        if backup is None:
            trigger = None
        elif isinstance(backup, BackupTrigger):
            trigger = backup
        elif isinstance(backup, Mapping):
            trigger = BackupTrigger.create(
                watch=backup.get("watch", ()),
                after_round=backup.get("after_round", backup.get("after")),
            )
        else:
            raise TypeError(f"invalid backup trigger for round {name!r}: {backup!r}")
        return cls(name=str(name), at=minute, contacts=contact_tuple, backup=trigger)


@dataclass(frozen=True)
class Plan:
    """A complete call scheme: an ordered collection of rounds."""

    name: str
    rounds: tuple[Round, ...]

    @classmethod
    def create(cls, name: str, rounds: Iterable[Round]) -> "Plan":
        round_tuple = tuple(rounds)
        if not round_tuple:
            raise ValueError(f"plan {name!r} must contain at least one round")
        names = [r.name for r in round_tuple]
        if len(set(names)) != len(names):
            raise ValueError(f"plan {name!r} has duplicate round names: {names}")
        return cls(name=str(name), rounds=round_tuple)

    def round(self, name: str) -> Round:
        for rnd in self.rounds:
            if rnd.name == name:
                return rnd
        raise KeyError(f"unknown round {name!r} in plan {self.name!r}")


@dataclass(frozen=True)
class Scenario:
    """Everything needed to evaluate one plan under one shared environment."""

    plan: Plan
    members: Mapping[str, Member]
    delays: Mapping[str, DelayDistribution]
    switches: tuple[Switch, ...] = ()
    horizon: int = 10
    required_roles: tuple[str, ...] = (ROLE_PRIMARY, ROLE_REVIEWER)
    basis: str = "receipt"  # "receipt" (回执到达) or "delivery" (首次成功收到呼叫)

    def delay_for(self, member_id: str) -> DelayDistribution:
        if member_id not in self.delays:
            raise KeyError(
                f"no delay distribution for contacted member {member_id!r}; "
                "provide delays[member] or a default delay distribution"
            )
        return self.delays[member_id]

    def validate(self) -> None:
        if isinstance(self.horizon, bool) or not isinstance(self.horizon, int) or self.horizon < 1:
            raise ValueError(f"horizon must be a positive integer, got {self.horizon!r}")
        if len(self.required_roles) < 2:
            raise ValueError("at least two required roles are needed for a two-person assembly")
        if self.basis not in ("receipt", "delivery"):
            raise ValueError(f"basis must be 'receipt' or 'delivery', got {self.basis!r}")
        for role in self.required_roles:
            if not isinstance(role, str) or not role:
                raise ValueError(f"invalid required role {role!r}")
        switch_ids = {s.id for s in self.switches}
        if len(switch_ids) != len(self.switches):
            raise ValueError("switch ids must be unique")
        contacted = self.contacted_persons()
        for pid in contacted:
            if pid not in self.members:
                raise ValueError(f"plan {self.plan.name!r} contacts unknown member {pid!r}")
            self.delay_for(pid)
        member_ids = set(self.members)
        round_names = {rnd.name for rnd in self.plan.rounds}
        contacts_by_round = {rnd.name: set(rnd.contacts) for rnd in self.plan.rounds}
        for rnd in self.plan.rounds:
            if rnd.backup is not None:
                for wid in rnd.backup.watched_ids(self.plan):
                    if wid not in member_ids:
                        raise ValueError(
                            f"backup round {rnd.name!r} watches unknown member {wid!r}"
                        )
        for sw in self.switches:
            for target in sw.affects:
                if target.contact is not None and target.contact not in member_ids:
                    raise ValueError(
                        f"switch {sw.id!r} selector {target.to_dict()} references "
                        f"unknown member {target.contact!r}"
                    )
                if target.round is not None and target.round != "*" and target.round in round_names:
                    if (
                        target.contact is not None
                        and target.contact not in contacts_by_round[target.round]
                    ):
                        raise ValueError(
                            f"switch {sw.id!r} selector {target.to_dict()} references "
                            f"contact not in round {target.round!r}"
                        )
                # Selectors naming a round absent from this plan are legal:
                # the shared switch simply does not touch this plan's calls
                # (common when one environment wires several candidate plans).

    def contacted_persons(self) -> tuple[str, ...]:
        """All member ids appearing in any round contact list, stable order."""
        seen: dict[str, None] = {}
        for rnd in self.plan.rounds:
            for pid in rnd.contacts:
                seen.setdefault(pid, None)
        return tuple(seen)

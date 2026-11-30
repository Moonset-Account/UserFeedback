"""Verdict value objects: what the engine reports.

These types are deliberately plain, comparable and serialisable, because the
whole point of the library is that the *same* verdict can be recomputed later
(historical playback) and compared field-by-field with the original answer.
``Verdict.to_dict()`` therefore emits canonical, UTC-stamped, sorted data.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Optional, Tuple

from .timeutil import instant_text

# Status vocabulary -----------------------------------------------------------
STATUS_CLEAR = "clear"              # no in-force hold: transferable now
STATUS_PRESERVED = "preserved"      # held; earliest transfer is determinate
STATUS_UNDETERMINED = "undetermined"  # no defensible earliest moment exists
STATUS_UNKNOWN = "unknown"          # the item did not exist / evidence missing


@dataclass(frozen=True)
class Obstruction:
    """One live hold, its horizon and the directives that produced it.

    ``horizon`` is ``None`` for an open-ended hold (no date bound and no
    expiry); ``drivers`` lists live ``extend`` directives that renewed it, in
    application order.
    """

    directive_id: str
    kind: str
    horizon: Optional[datetime]
    drivers: Tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return {
            "directive_id": self.directive_id,
            "kind": self.kind,
            "horizon": instant_text(self.horizon),
            "drivers": list(self.drivers),
        }


@dataclass(frozen=True)
class ReleaseView:
    """Status of one release directive as reachable from one item."""

    directive_id: str
    target: str
    effective_at: datetime
    expiry_at: Optional[datetime]
    active: bool
    ineffective_reason: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "directive_id": self.directive_id,
            "target": self.target,
            "effective_at": instant_text(self.effective_at),
            "expiry_at": instant_text(self.expiry_at),
            "active": self.active,
            "ineffective_reason": self.ineffective_reason,
        }


@dataclass(frozen=True)
class Basis:
    """One entry on an item's binding stack, with how it got there.

    ``origin`` is ``"own"`` (written on this item), ``"inherited"`` (carried
    from a parent at copy-establishment time) or ``"override"`` (an external
    notice explicitly designated this copy as its accessor).
    """

    directive_id: str
    kind: str
    origin: str
    source_item: str
    effective_at: datetime
    available_at: datetime
    inherited_at: Optional[datetime]
    hold_horizon: Optional[datetime]
    active: bool
    verdict: str  # binding | expired | suspended | ineffective_release
    basis_note: str = ""

    def to_dict(self) -> dict:
        return {
            "directive_id": self.directive_id,
            "kind": self.kind,
            "origin": self.origin,
            "source_item": self.source_item,
            "effective_at": instant_text(self.effective_at),
            "available_at": instant_text(self.available_at),
            "inherited_at": instant_text(self.inherited_at),
            "hold_horizon": instant_text(self.hold_horizon),
            "active": self.active,
            "verdict": self.verdict,
            "basis_note": self.basis_note,
        }


@dataclass(frozen=True)
class Verdict:
    """Everything needed to justify one item at one observation time."""

    item_id: str
    observation: datetime
    status: str
    earliest_transfer: Optional[datetime]
    obstructions: Tuple[Obstruction, ...] = ()
    basis: Tuple[Basis, ...] = ()
    releases: Tuple[ReleaseView, ...] = ()
    undetermined_reasons: Tuple[str, ...] = ()
    recomputable: bool = True

    @property
    def transferable(self) -> bool:
        return self.status == STATUS_CLEAR

    @property
    def binding_directive_ids(self) -> Tuple[str, ...]:
        return tuple(o.directive_id for o in self.obstructions)

    def __getitem__(self, key: str):
        return getattr(self, key)

    def to_dict(self) -> dict:
        return {
            "item_id": self.item_id,
            "observation": instant_text(self.observation),
            "status": self.status,
            "earliest_transfer": instant_text(self.earliest_transfer),
            "transferable": self.transferable,
            "obstructions": [o.to_dict() for o in self.obstructions],
            "releases": [r.to_dict() for r in self.releases],
            "basis": [b.to_dict() for b in self.basis],
            "undetermined_reasons": list(self.undetermined_reasons),
            "recomputable": self.recomputable,
        }

    def explain(self) -> str:
        if self.status == STATUS_CLEAR:
            earliest = "immediately (no hold in force)"
        elif self.earliest_transfer is None:
            earliest = "undetermined"
        else:
            earliest = instant_text(self.earliest_transfer)
        lines = [
            f"item {self.item_id} @ {instant_text(self.observation)}",
            f"  status            : {self.status}",
            f"  earliest transfer : {earliest}",
        ]
        if self.obstructions:
            lines.append("  holding:")
            for o in self.obstructions:
                drivers = f" via {', '.join(o.drivers)}" if o.drivers else ""
                lines.append(
                    f"    - {o.directive_id} ({o.kind}) until "
                    f"{instant_text(o.horizon) or 'indefinite'}{drivers}"
                )
        live = [r for r in self.releases if r.active]
        if live:
            lines.append("  releasing:")
            for r in live:
                lines.append(f"    - {r.directive_id} suspends {r.target}")
        dead = [r for r in self.releases if not r.active]
        if dead:
            lines.append("  inactive releases (lower suspension restored):")
            for r in dead:
                lines.append(f"    - {r.directive_id} -> {r.target}: {r.ineffective_reason}")
        if self.undetermined_reasons:
            lines.append("  unresolved:")
            for reason in self.undetermined_reasons:
                lines.append(f"    - {reason}")
        return "\n".join(lines)

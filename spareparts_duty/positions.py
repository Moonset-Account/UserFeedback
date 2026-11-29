"""Purity-safe position resolution for parts over the scenario clock.

A part's location at instant ``t`` is derived from its transport receipts:

* before the first departure it is at its home site, owned by that site and
  immediately available there;
* while ``departed_at <= t < effective_at`` it is in transit.  Ownership stays
  with the origin (the regional ledger keeps showing the part) but it is
  immediately available at *neither* endpoint;
* from ``effective_at`` it belongs to the destination.

The function is pure and total: it returns a :class:`PartPosition` for every
part and instant, including instants before commissioning (when the part is
not yet usable, which callers must check separately).
"""

from __future__ import annotations

from dataclasses import dataclass

from .model import Part, TransferReceipt

STATE_HOME = "home"
STATE_IN_TRANSIT = "in_transit"
STATE_TRANSFERRED = "transferred"


@dataclass(frozen=True, order=True)
class PartPosition:
    """Where a part physically is and who owns it at one instant."""

    part_id: str
    state: str
    location: str | None
    owner: str | None
    immediately_available_at: tuple[str, ...]
    active_receipt_id: str | None = None

    def available_at(self, site_id: str) -> bool:
        return site_id in self.immediately_available_at


def position_at(
    part: Part, receipts: tuple[TransferReceipt, ...], moment: int
) -> PartPosition:
    """Resolve ``part``'s position at ``moment``.

    ``receipts`` must be the part's receipts sorted by departure.
    """

    home = part.home_site

    # Find the active transfer: the last receipt whose departure is <= moment.
    active: TransferReceipt | None = None
    for receipt in receipts:
        if receipt.departed_at <= moment:
            active = receipt
        else:
            break

    if active is None:
        return PartPosition(
            part_id=part.part_id,
            state=STATE_HOME,
            location=home,
            owner=home,
            immediately_available_at=(home,),
        )

    if active.is_in_transit_at(moment):
        # Ownership stays with the origin, but the transport occupancy makes
        # the part unusable at both endpoints.
        return PartPosition(
            part_id=part.part_id,
            state=STATE_IN_TRANSIT,
            location=None,
            owner=active.origin,
            immediately_available_at=(),
            active_receipt_id=active.receipt_id,
        )

    return PartPosition(
        part_id=part.part_id,
        state=STATE_TRANSFERRED,
        location=active.destination,
        owner=active.destination,
        immediately_available_at=(active.destination,),
        active_receipt_id=active.receipt_id,
    )

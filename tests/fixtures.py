"""Shared scenario builders for the test-suite."""

from __future__ import annotations

from spareparts_duty import (
    BorrowLink,
    Part,
    Qualification,
    Scenario,
    ServiceArea,
    ServiceWindow,
    Site,
    TransferReceipt,
)


def site(site_id: str, region: str, x: float = 0.0, y: float = 0.0, depot: bool = False) -> Site:
    return Site(site_id=site_id, region=region, x=x, y=y, is_depot=depot)


def part(part_id: str, home: str, commissioned: int = 0, lifetime: int = 500,
         part_class: str = "default") -> Part:
    return Part(
        part_id=part_id,
        home_site=home,
        commissioned_at=commissioned,
        lifetime_hours=lifetime,
        part_class=part_class,
    )


def receipt(receipt_id: str, part_id: str, origin: str, destination: str,
            departed: int, effective: int, ack: int | None = None) -> TransferReceipt:
    return TransferReceipt(
        receipt_id=receipt_id,
        part_id=part_id,
        origin=origin,
        destination=destination,
        departed_at=departed,
        effective_at=effective,
        destination_ack_at=ack,
    )


def area(area_id: str, site_id: str, required: int = 1, radius: float = 5.0,
         preparation: int = 0) -> ServiceArea:
    return ServiceArea(
        area_id=area_id,
        site_id=site_id,
        required_parts=required,
        support_radius=radius,
        preparation_lead=preparation,
    )


def window(window_id: str, start: int, end: int, area_ids) -> ServiceWindow:
    return ServiceWindow(
        window_id=window_id, start=start, end=end, area_ids=tuple(area_ids)
    )


def qualification(site_id: str, part_class: str = "default",
                  inspection: int = 0) -> Qualification:
    return Qualification(
        site_id=site_id, part_class=part_class, inspection_hours=inspection
    )


def scenario(**overrides) -> Scenario:
    """A small valid baseline: one depot, one part, one covered area."""
    values = dict(
        sites=(
            site("depot", "central", depot=True),
            site("north", "north", y=1.0),
            site("south", "south", y=-1.0),
        ),
        parts=(part("SP-1", "depot"),),
        receipts=(),
        borrow_links=(
            BorrowLink(lender="depot", borrower="north"),
            BorrowLink(lender="depot", borrower="south"),
        ),
        areas=(area("area-north", "north"),),
        windows=(window("night", 1, 9, ("area-north",)),),
        qualifications=(qualification("depot"),),
    )
    values.update(overrides)
    return Scenario(**values)

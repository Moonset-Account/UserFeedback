"""Data model for the duty-plan verification module.

The model is deliberately plain: frozen dataclasses with deterministic ordering
so reports and tests can be compared without relying on object identity.

Terms used throughout the package
---------------------------------
Site
    A physical location that stores cold spare parts (a depot) or hosts a
    service area (a consuming region).  A site may be both.
Part
    One physical spare part with a serial number, an owning site, a part class
    and a commissioning instant.  ``lifetime_hours`` is the certified life from
    ``commissioned_at``; a part is usable at ``t`` only while
    ``t < commissioned_at + lifetime_hours``.  Identity follows the *part*,
    never the ledger that currently records it.
Transfer receipt
    A transport hand-off.  While a part travels between two sites the regional
    ledgers may show two different hand-over states (the origin still records
    the part as its own, the destination may already claim receipt).  Receipts
    therefore have ``departed_at`` and ``effective_at``; ownership only changes
    at ``effective_at`` and the part is available at *neither* site while
    ``departed_at <= t < effective_at``.  ``destination_ack_at`` models a
    destination ledger that acknowledges receipt early; the engine never lets
    such a claim override the effective hand-over instant.
Borrow link
    A permitted temporary loan between two sites.  Remote support is only
    allowed along a borrow link; the link may also cap the lead time.
Service window
    A window ``[start, end)`` during which a set of service areas must be
    covered.  Readiness is checked at ``start`` and a part must stay certified
    through ``end``.  Windows are independent readiness checks; all areas
    listed in one window are matched jointly against the same physical parts.
Support radius
    The maximum abstract distance within which a site can support a service
    area.

Clock
    All instants are integers (hours).  Distance is abstract; travel time is
    ``ceil(distance / transport_speed)`` hours.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, order=True)
class Site:
    """A ledger location.  ``site_id`` must be unique."""

    site_id: str
    region: str
    x: float = 0.0
    y: float = 0.0
    is_depot: bool = False

    def __post_init__(self) -> None:
        if not self.site_id:
            raise ValueError("site_id must be non-empty")
        if not self.region:
            raise ValueError("region must be non-empty")


@dataclass(frozen=True, order=True)
class Part:
    """A physical cold spare part."""

    part_id: str
    home_site: str
    commissioned_at: int
    lifetime_hours: int
    part_class: str = "default"

    def __post_init__(self) -> None:
        if not self.part_id:
            raise ValueError("part_id must be non-empty")
        if not self.home_site:
            raise ValueError("home_site must be non-empty")
        if not self.part_class:
            raise ValueError("part_class must be non-empty")
        if self.lifetime_hours <= 0:
            raise ValueError("lifetime_hours must be positive")

    def expires_at(self) -> int:
        return self.commissioned_at + self.lifetime_hours

    def is_usable_at(self, moment: int) -> bool:
        return self.commissioned_at <= moment < self.expires_at()


@dataclass(frozen=True, order=True)
class TransferReceipt:
    """One transport hand-off record for one part.

    ``departed_at`` is when the part leaves ``origin``; ``effective_at`` is when
    the hand-over to ``destination`` becomes effective.  ``destination_ack_at``
    optionally records when the destination ledger claims receipt.  It is
    informational: it never changes ownership or availability early.
    """

    receipt_id: str
    part_id: str
    origin: str
    destination: str
    departed_at: int
    effective_at: int
    destination_ack_at: int | None = None

    def __post_init__(self) -> None:
        if not self.receipt_id:
            raise ValueError("receipt_id must be non-empty")
        if not self.part_id:
            raise ValueError("part_id must be non-empty")
        if self.origin == self.destination:
            raise ValueError(
                f"receipt {self.receipt_id}: origin and destination must differ"
            )
        if self.effective_at <= self.departed_at:
            raise ValueError(
                f"receipt {self.receipt_id}: effective_at must be after departed_at"
            )

    def is_in_transit_at(self, moment: int) -> bool:
        return self.departed_at <= moment < self.effective_at

    def is_effective_at(self, moment: int) -> bool:
        return moment >= self.effective_at

    def destination_claims_receipt_at(self, moment: int) -> bool:
        """Whether the destination ledger claims receipt at ``moment``."""
        if self.destination_ack_at is None:
            return moment >= self.effective_at
        return moment >= self.destination_ack_at


@dataclass(frozen=True, order=True)
class BorrowLink:
    """A permitted temporary loan relationship between two distinct sites.

    Links are undirected unless ``one_way=True``, in which case they only run
    from ``lender`` to ``borrower``.  ``max_lead_time`` caps the total lead
    time (travel + preparation + inspection) the loan may take; ``None`` means
    uncapped.
    """

    lender: str
    borrower: str
    max_lead_time: int | None = None
    one_way: bool = False

    def __post_init__(self) -> None:
        if self.lender == self.borrower:
            raise ValueError("borrow link endpoints must differ")
        if self.max_lead_time is not None and self.max_lead_time < 0:
            raise ValueError("max_lead_time must be non-negative or None")

    def permits(self, lender: str, borrower: str) -> bool:
        if lender == self.lender and borrower == self.borrower:
            return True
        if not self.one_way and lender == self.borrower and borrower == self.lender:
            return True
        return False


@dataclass(frozen=True, order=True)
class Qualification:
    """Certification letting a site inspect one class of part.

    A supplying site must hold the qualification for the part class before it
    can release the part.  ``inspection_hours`` is added to the lead time.
    """

    site_id: str
    part_class: str
    inspection_hours: int = 0

    def __post_init__(self) -> None:
        if not self.site_id:
            raise ValueError("site_id must be non-empty")
        if not self.part_class:
            raise ValueError("part_class must be non-empty")
        if self.inspection_hours < 0:
            raise ValueError("inspection_hours must be non-negative")


@dataclass(frozen=True, order=True)
class ServiceArea:
    """A consuming service area that must be covered during windows."""

    area_id: str
    site_id: str
    required_parts: int
    support_radius: float
    preparation_lead: int = 0

    def __post_init__(self) -> None:
        if not self.area_id:
            raise ValueError("area_id must be non-empty")
        if not self.site_id:
            raise ValueError("site_id must be non-empty")
        if self.required_parts < 0:
            raise ValueError("required_parts must be non-negative")
        if self.support_radius < 0:
            raise ValueError("support_radius must be non-negative")
        if self.preparation_lead < 0:
            raise ValueError("preparation_lead must be non-negative")


@dataclass(frozen=True, order=True)
class ServiceWindow:
    """A window ``[start, end)`` in which the listed areas need coverage."""

    window_id: str
    start: int
    end: int
    area_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "area_ids", tuple(self.area_ids))
        if not self.window_id:
            raise ValueError("window_id must be non-empty")
        if self.end <= self.start:
            raise ValueError(
                f"window {self.window_id}: end must be after start"
            )
        if not self.area_ids:
            raise ValueError(f"window {self.window_id}: needs at least one area")
        if len(set(self.area_ids)) != len(self.area_ids):
            raise ValueError(
                f"window {self.window_id}: duplicate area ids are not allowed"
            )


@dataclass(frozen=True)
class Scenario:
    """A complete, validated duty-plan verification scenario."""

    sites: tuple[Site, ...]
    parts: tuple[Part, ...]
    receipts: tuple[TransferReceipt, ...]
    borrow_links: tuple[BorrowLink, ...]
    areas: tuple[ServiceArea, ...]
    windows: tuple[ServiceWindow, ...]
    qualifications: tuple[Qualification, ...] = ()
    transport_speed: float = 1.0

    def __post_init__(self) -> None:
        for name in (
            "sites",
            "parts",
            "receipts",
            "borrow_links",
            "areas",
            "windows",
            "qualifications",
        ):
            object.__setattr__(self, name, tuple(getattr(self, name)))
        if self.transport_speed <= 0:
            raise ValueError("transport_speed must be positive")

    # -- lookup helpers ---------------------------------------------------
    def site_map(self) -> dict[str, Site]:
        return {s.site_id: s for s in self.sites}

    def part_map(self) -> dict[str, Part]:
        return {p.part_id: p for p in self.parts}

    def area_map(self) -> dict[str, ServiceArea]:
        return {a.area_id: a for a in self.areas}

    def qualification_map(self) -> dict[tuple[str, str], Qualification]:
        return {
            (q.site_id, q.part_class): q for q in self.qualifications
        }

    def receipts_for(self, part_id: str) -> tuple[TransferReceipt, ...]:
        return tuple(
            sorted(
                (r for r in self.receipts if r.part_id == part_id),
                key=lambda r: (r.departed_at, r.receipt_id),
            )
        )

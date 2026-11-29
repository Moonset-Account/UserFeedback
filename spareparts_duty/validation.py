"""Structural validation for duty-plan scenarios.

Validation is separate from evaluation so that :func:`spareparts_duty.engine.verify`
can assume a coherent scenario and so callers can surface precise messages.
"""

from __future__ import annotations

from .errors import ScenarioError
from .model import Scenario


def _collect_duplicates(values: list[str], label: str, problems: list[str]) -> None:
    seen: set[str] = set()
    reported: set[str] = set()
    for value in values:
        if value in seen and value not in reported:
            problems.append(f"duplicate {label} {value!r}")
            reported.add(value)
        seen.add(value)


def validate(scenario: Scenario) -> None:
    """Raise :class:`ScenarioError` if the scenario is inconsistent.

    Checks performed:

    * unique site / part / receipt / area / window ids;
    * every cross-reference points at an existing object;
    * each part's transport receipts form one continuous chain starting at its
      home site, with no overlapping transit windows;
    * each qualification pair ``(site, class)`` is unique;
    * only one window may list a given area more than once (rejected by the
      model already).
    """

    problems: list[str] = []

    _collect_duplicates([s.site_id for s in scenario.sites], "site id", problems)
    _collect_duplicates([p.part_id for p in scenario.parts], "part id", problems)
    _collect_duplicates(
        [r.receipt_id for r in scenario.receipts], "receipt id", problems
    )
    _collect_duplicates([a.area_id for a in scenario.areas], "area id", problems)
    _collect_duplicates([w.window_id for w in scenario.windows], "window id", problems)

    _collect_duplicates(
        [f"{q.site_id}\x00{q.part_class}" for q in scenario.qualifications],
        "qualification",
        problems,
    )

    site_ids = {s.site_id for s in scenario.sites}
    part_ids = {p.part_id for p in scenario.parts}
    area_ids = {a.area_id for a in scenario.areas}

    for p in scenario.parts:
        if p.home_site not in site_ids:
            problems.append(
                f"part {p.part_id!r} has unknown home site {p.home_site!r}"
            )

    for q in scenario.qualifications:
        if q.site_id not in site_ids:
            problems.append(
                f"qualification references unknown site {q.site_id!r}"
            )

    for link in scenario.borrow_links:
        for endpoint in (link.lender, link.borrower):
            if endpoint not in site_ids:
                problems.append(
                    f"borrow link references unknown site {endpoint!r}"
                )

    for area in scenario.areas:
        if area.site_id not in site_ids:
            problems.append(
                f"area {area.area_id!r} has unknown site {area.site_id!r}"
            )

    for window in scenario.windows:
        for area_id in window.area_ids:
            if area_id not in area_ids:
                problems.append(
                    f"window {window.window_id!r} references unknown area {area_id!r}"
                )

    for receipt in scenario.receipts:
        if receipt.part_id not in part_ids:
            problems.append(
                f"receipt {receipt.receipt_id!r} references unknown part "
                f"{receipt.part_id!r}"
            )
        for endpoint in (receipt.origin, receipt.destination):
            if endpoint not in site_ids:
                problems.append(
                    f"receipt {receipt.receipt_id!r} references unknown site "
                    f"{endpoint!r}"
                )
        if receipt.destination_ack_at is not None:
            if receipt.destination_ack_at < receipt.departed_at:
                problems.append(
                    f"receipt {receipt.receipt_id!r}: destination_ack_at cannot be "
                    "before departed_at"
                )
            if receipt.destination_ack_at > receipt.effective_at:
                problems.append(
                    f"receipt {receipt.receipt_id!r}: destination_ack_at cannot be "
                    "after effective_at"
                )

    part_by_id = scenario.part_map()
    for part in scenario.parts:
        if part.part_id not in part_ids:
            continue
        chain = scenario.receipts_for(part.part_id)
        current = part.home_site
        previous_effective: int | None = None
        for receipt in chain:
            if receipt.origin != current:
                problems.append(
                    f"part {part.part_id!r}: receipt {receipt.receipt_id!r} "
                    f"origin {receipt.origin!r} does not match current owner "
                    f"{current!r}"
                )
            if (
                previous_effective is not None
                and receipt.departed_at < previous_effective
            ):
                problems.append(
                    f"part {part.part_id!r}: receipt {receipt.receipt_id!r} departs "
                    f"before the previous hand-over is effective"
                )
            if receipt.departed_at < part.commissioned_at:
                problems.append(
                    f"part {part.part_id!r}: receipt {receipt.receipt_id!r} departs "
                    "before the part is commissioned"
                )
            current = receipt.destination
            previous_effective = receipt.effective_at

    if problems:
        raise ScenarioError("; ".join(problems))

    # sanity: every part referenced by receipts still exists (guarded above)
    for receipt in scenario.receipts:  # pragma: no branch - defensive
        assert receipt.part_id in part_by_id

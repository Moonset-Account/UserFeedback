"""High-level publishing entry point.

:func:`publish_network` runs the full pipeline:

1. contract confidential sections into :class:`PublicConnection` objects;
2. build the :class:`~routepublish.public.PublishedMap`;
3. run the per-ticket automatic equivalence recheck;
4. scan every public artifact (catalogue + every reachable plan description)
   for confidential tokens;
5. return a :class:`Publication` bundling everything.

The returned object exposes only safe public documents through
:meth:`Publication.public_document` and :meth:`Publication.plan`; the
internal fragment audit traces are kept separately and are never serialized
into the public document.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .contraction import FragmentTrace, PublicConnection, build_connections
from .model import RouteNetwork
from .privacy import PrivacyReport, scan_for_leaks
from .public import PublishedMap, RoutePlan
from .verify import VerificationReport, verify_equivalence


@dataclass
class Publication:
    network: RouteNetwork
    connections: list[PublicConnection]
    public_map: PublishedMap
    report: VerificationReport
    privacy: PrivacyReport
    traces: dict[str, FragmentTrace] = field(default_factory=dict)

    # -- publishing outputs -------------------------------------------------

    def public_document(self) -> dict:
        """JSON-compatible publishable map (stops, lines, connections, table)."""
        return self.public_map.public_document()

    def plan(
        self,
        ticket_class: str,
        source: str,
        target: str,
        initial_line: Optional[str] = None,
    ) -> Optional[RoutePlan]:
        return self.public_map.plan(ticket_class, source, target, initial_line)

    def public_plans(self) -> list[RoutePlan]:
        """Every reachable fresh-start public plan across all ticket classes."""
        plans: list[RoutePlan] = []
        for ticket in self.network.ticket_classes:
            for source in self.network.public_stops():
                for target in self.network.public_stops():
                    if source.id == target.id:
                        continue
                    plan = self.public_map.plan(ticket, source.id, target.id)
                    if plan is not None:
                        plans.append(plan)
        return plans

    def ensure_verified(self) -> None:
        self.report.raise_if_failed()
        if not self.privacy.ok:
            from .errors import PrivacyLeakError

            raise PrivacyLeakError(self.privacy.leaks)


def publish_network(
    network: RouteNetwork,
    *,
    run_check: bool = True,
    include_seeded: bool = True,
    scan_plans: bool = True,
) -> Publication:
    """Contract ``network`` and produce a verified :class:`Publication`."""
    connections, traces = build_connections(network)
    public_map = PublishedMap(network, connections)
    report = (
        verify_equivalence(
            network, connections, include_seeded=include_seeded
        )
        if run_check
        else VerificationReport(ticket_checks=[], seeded_checks=include_seeded)
    )

    # Privacy scan over the catalogue and every generated route description.
    artifacts: list[object] = [public_map.public_document()]
    if scan_plans:
        for ticket in network.ticket_classes:
            for source in network.public_stops():
                for target in network.public_stops():
                    if source.id == target.id:
                        continue
                    plan = public_map.plan(ticket, source.id, target.id)
                    if plan is not None:
                        artifacts.append(plan.to_public_dict(network))
                        artifacts.append(plan.description)
    privacy = PrivacyReport()
    for artifact in artifacts:
        part = scan_for_leaks(artifact, network)
        privacy.scanned_strings += part.scanned_strings
        privacy.leaks.extend(part.leaks)
    # Deduplicate leaks.
    seen: set[tuple[str, str, str]] = set()
    unique_leaks = []
    for leak in privacy.leaks:
        key = (leak.token, leak.path, leak.token_kind)
        if key not in seen:
            seen.add(key)
            unique_leaks.append(leak)
    privacy.leaks = unique_leaks

    return Publication(
        network=network,
        connections=connections,
        public_map=public_map,
        report=report,
        privacy=privacy,
        traces=traces,
    )

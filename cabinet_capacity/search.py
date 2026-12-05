"""Exact small-cabinet arrangement search.

Decision: for every device choose either "skip" or one unordered pair of its
connectable sockets (the two dual-power inputs).  Sockets are single-use.
A placement is feasible when, for **every** listed failure scenario and
**every** evaluated operating state, every limited phase and the neutral
remain within their RMS limits.

The objective is lexicographic:

1. maximise the number of placed devices;
2. among maximum-cardinality feasible arrangements, minimise the worst
   conductor utilisation (RMS / limit) across all cases;
3. deterministic lexicographic placement signature as final tie-break.

The cabinet is deliberately "small": the search is an exact depth-first
enumeration with socket-conflict pruning and a node budget guard.  It is not
a heuristic and does not claim to scale to full data centres.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .evaluate import CaseReport, ConductorReport, option_case_contributions
from .model import CabinetModel, build_model


@dataclass(frozen=True)
class PlacementOption:
    device_id: str
    sockets: tuple[str, str]
    phases: tuple[str, str]
    groups: tuple[str, str]


@dataclass
class SearchConfig:
    state_id: str | None = None
    require_cross_feed: bool | None = None
    max_results: int = 5
    node_limit: int = 1_000_000
    optimal_count_cap: int = 10_000

    @classmethod
    def from_document(cls, data: dict[str, Any]) -> "SearchConfig":
        raw = data.get("search", {}) or {}
        if not isinstance(raw, dict):
            raise ValueError("'search' must be an object")
        return cls(
            state_id=raw.get("state", data.get("default_state")),
            require_cross_feed=raw.get("require_cross_feed"),
            max_results=int(raw.get("max_results", 5)),
            node_limit=int(raw.get("node_limit", 1_000_000)),
            optimal_count_cap=int(raw.get("optimal_count_cap", 10_000)),
        )


@dataclass
class Candidate:
    count: int
    worst_util: float
    signature: tuple[tuple[str, tuple[str, str]], ...]
    placement: list[dict[str, Any]]
    reports: list[CaseReport]
    bottleneck_ref: dict[str, Any]

    def rank_key(self) -> tuple[float, tuple[tuple[str, str, str], ...]]:
        # Lower utilisation first; signature is already device/socket ordered.
        return (self.worst_util, tuple(
            (dev, socks[0], socks[1]) for dev, socks in self.signature
        ))


@dataclass
class SearchResult:
    model_title: str
    config: SearchConfig
    max_devices: int | None
    best: Candidate | None
    alternatives: list[Candidate] = field(default_factory=list)
    nodes: int = 0
    leaves: int = 0
    optimal_count: int = 0
    optimal_count_capped: bool = False
    truncated: bool = False
    device_count_total: int = 0
    options_per_device: dict[str, int] = field(default_factory=dict)

    @property
    def feasible_found(self) -> bool:
        return self.best is not None

    def to_dict(self) -> dict[str, Any]:
        def candidate_dict(candidate: Candidate, *, with_cases: bool) -> dict[str, Any]:
            bottleneck = candidate.bottleneck_ref
            return {
                "device_count": candidate.count,
                "worst_utilization": candidate.worst_util,
                "placement": candidate.placement,
                "bottleneck": bottleneck,
                "cases": [case.to_dict() for case in candidate.reports] if with_cases else None,
            }

        return {
            "ok": True,
            "title": self.model_title,
            "search": {
                "state_id": self.config.state_id,
                "state_scope": "pinned" if self.config.state_id else "all_states_worst_case",
                "require_cross_feed": self.config.require_cross_feed,
                "device_count_total": self.device_count_total,
                "options_per_device": self.options_per_device,
                "nodes_explored": self.nodes,
                "leaf_assignments": self.leaves,
                "max_devices": self.max_devices,
                "optimal_arrangement_count": self.optimal_count,
                "optimal_count_capped": self.optimal_count_capped,
                "truncated": self.truncated,
                "exact": not self.truncated,
            },
            "best": candidate_dict(self.best, with_cases=True) if self.best else None,
            "alternatives": [
                {
                    "device_count": c.count,
                    "worst_utilization": c.worst_util,
                    "placement": c.placement,
                    "bottleneck": c.bottleneck_ref,
                }
                for c in self.alternatives
            ],
        }


def build_options(model: CabinetModel, *, require_cross_feed: bool) -> dict[str, list[PlacementOption]]:
    options: dict[str, list[PlacementOption]] = {}
    for device in model.devices.values():
        sockets = [model.sockets[sid] for sid in device.connectable_sockets]
        device_options: list[PlacementOption] = []
        for i in range(len(sockets)):
            for j in range(i + 1, len(sockets)):
                first, second = sockets[i], sockets[j]
                if require_cross_feed and first.group == second.group:
                    continue
                device_options.append(PlacementOption(
                    device_id=device.id,
                    sockets=(first.id, second.id),
                    phases=(first.phase, second.phase),
                    groups=(first.group, second.group),
                ))
        options[device.id] = device_options
    return options


def _global_bottleneck(reports: list[CaseReport]) -> dict[str, Any] | None:
    best_util: float | None = None
    ref: dict[str, Any] | None = None
    for case in reports:
        name, util = case.bottleneck
        if util is None or name is None:
            continue
        if best_util is None or util > best_util:
            conductor = case.conductors[name]
            best_util = util
            ref = {
                "scenario_id": case.scenario_id,
                "state_id": case.state_id,
                "conductor": name,
                "rms": conductor.rms,
                "limit": conductor.limit,
                "utilization": util,
                "sum_sq": conductor.sum_sq,
                "order_contributions": [
                    c.to_dict() for c in conductor.order_contributions()
                ],
            }
    return ref


def find_best_arrangement(
    document_or_model: dict[str, Any] | CabinetModel,
    *,
    state_id: str | None = None,
    require_cross_feed: bool | None = None,
    max_results: int | None = None,
    node_limit: int | None = None,
) -> SearchResult:
    """Run the exact search and return a :class:`SearchResult`.

    Accepts either the raw input document dict or a built ``CabinetModel``.
    Keyword arguments override the ``search`` block of the document.
    """
    if isinstance(document_or_model, CabinetModel):
        model = document_or_model
        config = SearchConfig(
            state_id=state_id or model.default_state,
            require_cross_feed=require_cross_feed if require_cross_feed is not None
            else model.require_cross_feed,
            max_results=max_results or 5,
            node_limit=node_limit or 1_000_000,
        )
    else:
        model = build_model(document_or_model)
        config = SearchConfig.from_document(document_or_model)
        if state_id is not None:
            config.state_id = state_id
        if require_cross_feed is not None:
            config.require_cross_feed = require_cross_feed
        if max_results is not None:
            config.max_results = max_results
        if node_limit is not None:
            config.node_limit = node_limit

    if config.max_results < 1:
        raise ValueError("max_results must be >= 1")
    if config.node_limit < 1:
        raise ValueError("node_limit must be >= 1")

    cross_feed = model.require_cross_feed if config.require_cross_feed is None else config.require_cross_feed
    config.require_cross_feed = cross_feed

    if config.state_id is not None and config.state_id not in model.state_ids:
        raise ValueError(
            f"state {config.state_id!r} not defined; known states: {model.state_ids}"
        )
    state_ids = (config.state_id,) if config.state_id else model.state_ids
    scenario_ids = tuple(s.id for s in model.scenarios)
    cases = [(scenario, sid) for scenario in model.scenarios for sid in state_ids]

    options_by_device = build_options(model, require_cross_feed=cross_feed)
    device_ids = tuple(model.devices.keys())
    # MRV ordering: devices with fewest legal options first (skip always exists).
    ordered_devices = tuple(sorted(
        device_ids, key=lambda did: (len(options_by_device[did]), did)
    ))

    socket_index = {sid: i for i, sid in enumerate(model.sockets)}

    # Precompute per-option deltas keyed by (case_index, conductor, order).
    # deltas[device_id][option_index][case_index] = {conductor: {order: complex}}
    deltas: dict[str, list[list[dict[str, dict[int, complex]]]]] = {}
    for did in ordered_devices:
        device = model.devices[did]
        per_option: list[list[dict[str, dict[int, complex]]]] = []
        for option in options_by_device[did]:
            per_case: list[dict[str, dict[int, complex]]] = []
            for scenario, sid in cases:
                per_case.append(option_case_contributions(
                    model, device, option.sockets, scenario, sid
                ))
            per_option.append(per_case)
        deltas[did] = per_option

    # Accumulator: acc[case_index][conductor][order]
    acc: list[dict[str, dict[int, complex]]] = [
        {c: {} for c in model.conductors} for _ in cases
    ]

    # Mutable search state.
    nodes = 0
    leaves = 0
    truncated = False
    best_count: int | None = None
    optimal_count = 0
    top_candidates: list[Candidate] = []
    chosen: dict[str, PlacementOption] = {}  # device_id -> option (original ids)

    def add_delta(case_index: int, delta_case: dict[str, dict[int, complex]], sign: int) -> None:
        for conductor, order_map in delta_case.items():
            bucket = acc[case_index][conductor]
            for order, phasor in order_map.items():
                bucket[order] = bucket.get(order, 0j) + sign * phasor

    def materialize_reports() -> list[CaseReport]:
        reports: list[CaseReport] = []
        for case_index, (scenario, sid) in enumerate(cases):
            conductors = {}
            for conductor in model.conductors:
                conductors[conductor] = ConductorReport(
                    conductor=conductor,
                    orders=dict(sorted(acc[case_index][conductor].items())),
                    limit=model.limits.get(conductor),
                )
            reports.append(CaseReport(scenario_id=scenario.id, state_id=sid, conductors=conductors))
        return reports

    def consider_leaf(placed_count: int) -> None:
        nonlocal best_count, optimal_count, top_candidates
        reports = materialize_reports()
        if not all(case.feasible for case in reports):
            return
        bottleneck_ref = _global_bottleneck(reports)
        worst_util = bottleneck_ref["utilization"] if bottleneck_ref else 0.0

        placement = [
            {"device_id": did, "sockets": list(chosen[did].sockets)}
            for did in device_ids if did in chosen
        ]
        signature = tuple(
            (did, chosen[did].sockets) for did in sorted(chosen)
        )
        candidate = Candidate(
            count=placed_count,
            worst_util=worst_util,
            signature=signature,
            placement=placement,
            reports=reports,
            bottleneck_ref=bottleneck_ref or {
                "scenario_id": None, "state_id": None, "conductor": None,
                "rms": 0.0, "limit": None, "utilization": None,
                "sum_sq": 0.0, "order_contributions": [],
            },
        )

        if best_count is None or placed_count > best_count:
            best_count = placed_count
            optimal_count = 1
            top_candidates = [candidate]
        elif placed_count == best_count:
            optimal_count += 1
            # Keep the best max_results candidates by rank key regardless of
            # the counting cap (the cap only bounds the reported total).
            top_candidates.append(candidate)
            top_candidates.sort(key=Candidate.rank_key)
            if len(top_candidates) > config.max_results:
                top_candidates = top_candidates[: config.max_results]

    def dfs(depth: int, used_mask: int, placed_count: int) -> None:
        nonlocal nodes, leaves, truncated
        nodes += 1
        if nodes > config.node_limit:
            truncated = True
            return
        if depth == len(ordered_devices):
            leaves += 1
            consider_leaf(placed_count)
            return

        did = ordered_devices[depth]

        # Branch 1: skip this device.
        dfs(depth + 1, used_mask, placed_count)
        if truncated:
            return

        # Branch 2: place it in each socket-compatible option.
        for option_index, option in enumerate(options_by_device[did]):
            option_mask = (
                (1 << socket_index[option.sockets[0]])
                | (1 << socket_index[option.sockets[1]])
            )
            if used_mask & option_mask:
                continue
            chosen[did] = option
            for case_index in range(len(cases)):
                add_delta(case_index, deltas[did][option_index][case_index], +1)
            dfs(depth + 1, used_mask | option_mask, placed_count + 1)
            for case_index in range(len(cases)):
                add_delta(case_index, deltas[did][option_index][case_index], -1)
            del chosen[did]
            if truncated:
                return

    dfs(0, 0, 0)

    # The first feasible leaf always seeds top_candidates; if the optimum was
    # found through later count rises the list is already reset correctly.
    best = top_candidates[0] if top_candidates else None
    alternatives = top_candidates[1:] if best is not None else []
    count_capped = optimal_count > config.optimal_count_cap

    return SearchResult(
        model_title=model.title,
        config=config,
        max_devices=best_count,
        best=best,
        alternatives=alternatives,
        nodes=nodes,
        leaves=leaves,
        optimal_count=min(optimal_count, config.optimal_count_cap),
        optimal_count_capped=count_capped,
        truncated=truncated,
        device_count_total=len(device_ids),
        options_per_device={did: len(options_by_device[did]) for did in device_ids},
    )

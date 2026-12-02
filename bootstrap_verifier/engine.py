"""Generation simulation and finite-cycle analysis for one seed."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from .canonical import ReleasePolicy
from .errors import VerificationLimitError
from .models import BuildGraph, CycleInfo, Seed, public_key, state_key


@dataclass(frozen=True)
class VerifyOptions:
    """Simulation and verdict options.

    ``max_rounds`` is an optional upper bound on successful transitions.  The
    finite-table state-space bound normally makes cycle detection terminate
    without it.
    """

    max_rounds: int | None = None
    strict_roundwise: bool = False


@dataclass
class SeedAnalysis:
    """Complete deterministic trajectory analysis for one seed."""

    seed: Seed
    graph: BuildGraph
    policy: ReleasePolicy
    target_ids: tuple[str, ...]
    raw_history: list[dict[str, bytes]] = field(default_factory=list)
    public_history: list[dict[str, bytes]] = field(default_factory=list)
    cycle: CycleInfo | None = None
    stable: bool = False
    stable_from_generation: int | None = None
    stable_public: dict[str, bytes] | None = None
    public_cycle_constant: bool = False
    internal_polymorphic_cycle: bool = False
    error: str | None = None

    @property
    def seed_id(self) -> str:
        return self.seed.id

    def raw_at(self, generation: int) -> Mapping[str, bytes]:
        """Return raw snapshot at any nonnegative generation.

        After cycle detection the trajectory is periodic and the cycle is used
        to reconstruct generations beyond the materialized history.
        """
        if generation < 0:
            raise IndexError("generation must be nonnegative")
        if self.cycle is not None and generation >= self.cycle.start_generation:
            index = self.cycle.start_generation + self.cycle.phase(generation)
            return self.raw_history[index]
        if generation >= len(self.raw_history):
            raise IndexError(f"generation {generation} was not simulated")
        return self.raw_history[generation]

    def public_at(self, generation: int) -> Mapping[str, bytes]:
        if generation < 0:
            raise IndexError("generation must be nonnegative")
        if self.cycle is not None and generation >= self.cycle.start_generation:
            index = self.cycle.start_generation + self.cycle.phase(generation)
            return self.public_history[index]
        if generation >= len(self.public_history):
            raise IndexError(f"generation {generation} was not simulated")
        return self.public_history[generation]

    def cycle_public_fingerprints(self) -> list[str]:
        if self.cycle is None:
            return []
        from .models import byte_fingerprint

        return [
            byte_fingerprint(_public_canonical_json(self.public_history[g]))
            for g in range(self.cycle.start_generation, self.cycle.repeat_generation)
        ]


def _public_canonical_json(public_snapshot: Mapping[str, bytes]) -> bytes:
    # A deterministic binary encoding of the public mapping for fingerprints.
    parts: list[bytes] = []
    for artifact_id, data in sorted(public_snapshot.items()):
        parts.append(artifact_id.encode("utf-8"))
        parts.append(b"\0")
        parts.append(str(len(data)).encode("ascii"))
        parts.append(b":")
        parts.append(data)
        parts.append(b"\n")
    return b"".join(parts)


def public_snapshots_equal(left: Mapping[str, bytes], right: Mapping[str, bytes]) -> bool:
    return public_key(left) == public_key(right)


def analyze_seed(
    seed: Seed,
    graph: BuildGraph,
    policy: ReleasePolicy | None = None,
    options: VerifyOptions | None = None,
) -> SeedAnalysis:
    """Simulate one seed until an exact raw-state cycle or an error.

    The returned analysis contains every materialized generation plus cycle
    metadata.  Stability is judged on the *public* projection, while cycle
    detection uses the full raw byte snapshots so metadata polymorphism is
    not accidentally erased before the transition table sees it.
    """
    options = options or VerifyOptions()
    policy = policy or ReleasePolicy()
    target_ids = policy.targets_for(graph)

    analysis = SeedAnalysis(
        seed=seed,
        graph=graph,
        policy=policy,
        target_ids=target_ids,
    )

    initial_raw = seed.snapshot()
    _require_graph_inputs(initial_raw, graph, generation=0)
    initial_public = policy.public_snapshot(initial_raw, targets=target_ids)

    analysis.raw_history.append(initial_raw)
    analysis.public_history.append(initial_public)
    seen: dict[frozenset[tuple[str, bytes]], int] = {state_key(initial_raw): 0}

    bound = graph.state_space_bound()
    steps = 0

    while True:
        if options.max_rounds is not None and steps >= options.max_rounds:
            raise VerificationLimitError(
                f"seed {seed.id!r} did not reach a cycle within max_rounds={options.max_rounds}"
            )

        current = analysis.raw_history[-1]
        next_raw = graph.step(current, generation=len(analysis.raw_history) - 1)
        steps += 1
        next_key = state_key(next_raw)

        if next_key in seen:
            start = seen[next_key]
            repeat_generation = len(analysis.raw_history)
            cycle = CycleInfo(
                start_generation=start,
                end_generation=repeat_generation - 1,
                repeat_generation=repeat_generation,
                length=repeat_generation - start,
            )
            analysis.cycle = cycle
            analysis.raw_history.append(next_raw)
            analysis.public_history.append(
                policy.public_snapshot(next_raw, targets=target_ids)
            )
            _classify_public_stability(analysis)
            return analysis

        next_generation = len(analysis.raw_history)
        seen[next_key] = next_generation
        analysis.raw_history.append(next_raw)
        analysis.public_history.append(
            policy.public_snapshot(next_raw, targets=target_ids)
        )

        # The finite table output alphabet gives a hard pigeonhole bound.  Keep
        # this as a defensive guard against malformed/custom graph subclasses.
        if len(analysis.raw_history) > bound + 2:
            raise VerificationLimitError(
                f"seed {seed.id!r} exceeded finite state-space bound {bound} without a cycle"
            )


def _require_graph_inputs(snapshot: Mapping[str, bytes], graph: BuildGraph, generation: int) -> None:
    for stage in graph.stages:
        for artifact_id in stage.requires:
            if artifact_id not in snapshot:
                from .errors import MissingArtifactError

                raise MissingArtifactError(stage.id, artifact_id, generation)


def _classify_public_stability(analysis: SeedAnalysis) -> None:
    cycle = analysis.cycle
    if cycle is None:
        return

    start = cycle.start_generation
    repeat = cycle.repeat_generation
    cycle_public = analysis.public_history[start:repeat]
    if not cycle_public:
        analysis.public_cycle_constant = False
        return

    reference_key = public_key(cycle_public[0])
    constant = all(public_key(item) == reference_key for item in cycle_public[1:])
    analysis.public_cycle_constant = constant

    raw_cycle_states = analysis.raw_history[start:repeat]
    raw_variants = {state_key(item) for item in raw_cycle_states}
    analysis.internal_polymorphic_cycle = len(raw_variants) > 1 and constant

    if not constant:
        analysis.stable = False
        analysis.stable_from_generation = None
        analysis.stable_public = None
        return

    stable_from = start
    while stable_from > 0:
        previous = analysis.public_history[stable_from - 1]
        current = analysis.public_history[stable_from]
        if public_key(previous) == reference_key:
            stable_from -= 1
        else:
            break

    analysis.stable = True
    analysis.stable_from_generation = stable_from
    analysis.stable_public = dict(analysis.public_history[stable_from])

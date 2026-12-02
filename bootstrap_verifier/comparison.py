"""Cycle-aware comparison of seed trajectories."""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, field

from .engine import SeedAnalysis, public_snapshots_equal
from .models import CycleInfo, byte_fingerprint


@dataclass
class Divergence:
    """The first synchronized public-byte disagreement between two seeds."""

    seed_a: str
    seed_b: str
    generation: int
    matched_generations: int
    artifact_id: str
    public_value_a: bytes
    public_value_b: bytes
    raw_value_a: bytes
    raw_value_b: bytes
    cycle_a: CycleInfo | None
    cycle_b: CycleInfo | None
    phase_a: int | None = None
    phase_b: int | None = None
    eventually_reconverged: bool = False

    @property
    def public_hash_a(self) -> str:
        return byte_fingerprint(self.public_value_a)

    @property
    def public_hash_b(self) -> str:
        return byte_fingerprint(self.public_value_b)

    @property
    def raw_hash_a(self) -> str:
        return byte_fingerprint(self.raw_value_a)

    @property
    def raw_hash_b(self) -> str:
        return byte_fingerprint(self.raw_value_b)

    @property
    def equal_interval_half_open(self) -> tuple[int, int]:
        """Generations compared and found equal: ``[0, generation)``."""
        return (0, self.generation)

    @property
    def persistent_separation(self) -> bool:
        """True when the two seeds do not reach the same stable public output."""
        return not self.eventually_reconverged

    def evidence(self, side: str) -> dict[str, object]:
        if side == "a":
            public = self.public_value_a
            raw = self.raw_value_a
            cycle = self.cycle_a
            phase = self.phase_a
            seed = self.seed_a
        else:
            public = self.public_value_b
            raw = self.raw_value_b
            cycle = self.cycle_b
            phase = self.phase_b
            seed = self.seed_b
        return {
            "seed_id": seed,
            "artifact_id": self.artifact_id,
            "generation": self.generation,
            "public_sha256": byte_fingerprint(public),
            "public_hex": public.hex(),
            "raw_sha256": byte_fingerprint(raw),
            "raw_hex": raw.hex(),
            "cycle_interval_half_open": list(cycle.interval) if cycle else None,
            "cycle_phase": phase,
        }

    def to_dict(self) -> dict[str, object]:
        return {
            "seed_a": self.seed_a,
            "seed_b": self.seed_b,
            "first_divergence_generation": self.generation,
            "matched_generations": self.matched_generations,
            "equal_interval_half_open": list(self.equal_interval_half_open),
            "artifact_id": self.artifact_id,
            "seed_a_evidence": self.evidence("a"),
            "seed_b_evidence": self.evidence("b"),
            "cycle_intervals": {
                self.seed_a: self.cycle_a.to_dict() if self.cycle_a else None,
                self.seed_b: self.cycle_b.to_dict() if self.cycle_b else None,
            },
            "eventually_reconverged": self.eventually_reconverged,
            "persistent_separation": self.persistent_separation,
        }


def first_divergence(run_a: SeedAnalysis, run_b: SeedAnalysis) -> Divergence | None:
    """Find the first generation at which two public trajectories differ.

    The search is infinite-sequence aware.  Once both raw trajectories are in
    cycles, the joint public equality pattern repeats with
    ``lcm(cycle_length_a, cycle_length_b)``.  Searching through one full joint
    period after the later cycle start proves that no later first divergence
    exists when no mismatch is found.
    """
    if run_a.cycle is None or run_b.cycle is None:
        raise RuntimeError("comparison requires completed cycle analyses")

    target_ids = run_a.target_ids
    if tuple(run_b.target_ids) != target_ids:
        raise ValueError("cannot compare analyses with different public target sets")

    start = max(run_a.cycle.start_generation, run_b.cycle.start_generation)
    joint_period = math.lcm(run_a.cycle.length, run_b.cycle.length)
    horizon = start + joint_period  # exclusive

    for generation in range(horizon):
        public_a = run_a.public_at(generation)
        public_b = run_b.public_at(generation)
        for artifact_id in target_ids:
            value_a = public_a[artifact_id]
            value_b = public_b[artifact_id]
            if value_a != value_b:
                raw_a = bytes(run_a.raw_at(generation)[artifact_id])
                raw_b = bytes(run_b.raw_at(generation)[artifact_id])
                phase_a = (
                    run_a.cycle.phase(generation)
                    if generation >= run_a.cycle.start_generation
                    else None
                )
                phase_b = (
                    run_b.cycle.phase(generation)
                    if generation >= run_b.cycle.start_generation
                    else None
                )
                return Divergence(
                    seed_a=run_a.seed_id,
                    seed_b=run_b.seed_id,
                    generation=generation,
                    matched_generations=generation,
                    artifact_id=artifact_id,
                    public_value_a=value_a,
                    public_value_b=value_b,
                    raw_value_a=raw_a,
                    raw_value_b=raw_b,
                    cycle_a=run_a.cycle,
                    cycle_b=run_b.cycle,
                    phase_a=phase_a,
                    phase_b=phase_b,
                )
    return None


def compare_runs(runs: Mapping[str, SeedAnalysis]) -> list[Divergence]:
    """Compare every unordered pair of seed runs in deterministic order."""
    ids = list(runs)
    divergences: list[Divergence] = []
    for index, seed_a_id in enumerate(ids):
        for seed_b_id in ids[index + 1 :]:
            divergence = first_divergence(runs[seed_a_id], runs[seed_b_id])
            if divergence is None:
                continue
            run_a = runs[divergence.seed_a]
            run_b = runs[divergence.seed_b]
            divergence.eventually_reconverged = (
                run_a.stable
                and run_b.stable
                and run_a.stable_public is not None
                and run_b.stable_public is not None
                and public_snapshots_equal(run_a.stable_public, run_b.stable_public)
            )
            divergences.append(divergence)
    return divergences

"""Serializable verification report structures."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .comparison import Divergence
from .engine import SeedAnalysis
from .models import CycleInfo, byte_fingerprint


def byte_evidence(data: bytes) -> dict[str, str]:
    return {"sha256": byte_fingerprint(data), "hex": data.hex()}


@dataclass
class SeedReport:
    """Public result for one seed."""

    seed_id: str
    status: str
    stable: bool
    stable_from_generation: int | None
    cycle: CycleInfo | None
    public_cycle_constant: bool
    internal_polymorphic_cycle: bool
    observed_generations: int
    stable_public: dict[str, bytes] | None
    public_cycle_fingerprints: list[str]
    error: str | None = None

    @classmethod
    def from_analysis(cls, analysis: SeedAnalysis) -> SeedReport:
        if analysis.stable:
            status = "public_output_stable"
        elif analysis.cycle is not None:
            status = "public_cycle_not_constant"
        else:
            status = "incomplete"
        return cls(
            seed_id=analysis.seed_id,
            status=status,
            stable=analysis.stable,
            stable_from_generation=analysis.stable_from_generation,
            cycle=analysis.cycle,
            public_cycle_constant=analysis.public_cycle_constant,
            internal_polymorphic_cycle=analysis.internal_polymorphic_cycle,
            observed_generations=len(analysis.raw_history) - 1,
            stable_public=dict(analysis.stable_public) if analysis.stable_public else None,
            public_cycle_fingerprints=analysis.cycle_public_fingerprints(),
            error=analysis.error,
        )

    @classmethod
    def error(cls, seed_id: str, error: str) -> SeedReport:
        return cls(
            seed_id=seed_id,
            status="error",
            stable=False,
            stable_from_generation=None,
            cycle=None,
            public_cycle_constant=False,
            internal_polymorphic_cycle=False,
            observed_generations=0,
            stable_public=None,
            public_cycle_fingerprints=[],
            error=error,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "seed_id": self.seed_id,
            "status": self.status,
            "stable": self.stable,
            "stable_from_generation": self.stable_from_generation,
            "cycle": self.cycle.to_dict() if self.cycle else None,
            "public_cycle_constant": self.public_cycle_constant,
            "internal_polymorphic_cycle_public_unchanged": self.internal_polymorphic_cycle,
            "observed_generations": self.observed_generations,
            "public_cycle_sha256_sequence": self.public_cycle_fingerprints,
            "stable_public_artifacts": (
                {artifact_id: byte_evidence(data) for artifact_id, data in self.stable_public.items()}
                if self.stable_public is not None
                else None
            ),
            "error": self.error,
        }


@dataclass
class VerificationReport:
    """Top-level result for all seeds and pairwise comparisons."""

    passed: bool
    verdict: str
    converged: bool
    all_seeds_stable: bool
    cross_seed_consistent: bool
    strict_roundwise_consistent: bool
    seed_reports: list[SeedReport]
    divergences: list[Divergence]
    common_public: dict[str, bytes] | None = None
    task_id: str | None = None
    warnings: list[str] = field(default_factory=list)
    blockers: list[str] = field(default_factory=list)
    runs: Mapping[str, SeedAnalysis] = field(default_factory=dict, repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": "bootstrap-verifier-report/1",
            "task_id": self.task_id,
            "passed": self.passed,
            "verdict": self.verdict,
            "converged": self.converged,
            "all_seeds_stable": self.all_seeds_stable,
            "cross_seed_consistent": self.cross_seed_consistent,
            "strict_roundwise_consistent": self.strict_roundwise_consistent,
            "common_public_artifacts": (
                {artifact_id: byte_evidence(data) for artifact_id, data in self.common_public.items()}
                if self.common_public is not None
                else None
            ),
            "seeds": [seed.to_dict() for seed in self.seed_reports],
            "divergences": [divergence.to_dict() for divergence in self.divergences],
            "warnings": self.warnings,
            "blockers": self.blockers,
        }

    def to_json(self, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, ensure_ascii=False, allow_nan=False)

    def write_json(self, path: str | Path) -> None:
        Path(path).write_text(self.to_json() + "\n", encoding="utf-8")

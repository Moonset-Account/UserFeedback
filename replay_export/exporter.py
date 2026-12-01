"""High-level one-call export workflow."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .archive import (
    DecodedArchive,
    VerificationReport,
    archive_to_json,
    build_archive,
    decode_archive,
    verify_archive,
    write_archive,
)
from .costs import ByteCostTable, default_cost_table
from .model import PublicationPolicy, VersionTree
from .optimizer import OptimizationResult, optimize_expression
from .replay import CompiledPublication, compile_publication


class ExportVerificationError(RuntimeError):
    """Raised when a generated archive fails branch-by-branch verification."""


@dataclass(frozen=True)
class ExportResult:
    compiled: CompiledPublication
    optimization: OptimizationResult
    archive: dict[str, Any]
    decoded: DecodedArchive
    verification: VerificationReport

    @property
    def plan(self):
        return self.optimization.plan

    @property
    def json_text(self) -> str:
        return archive_to_json(self.archive)

    @property
    def archive_byte_length(self) -> int:
        """Actual UTF-8 length of the canonical JSON archive."""
        return len(self.json_text.encode("utf-8"))

    def write_json(self, path: str | Path) -> Path:
        return write_archive(path, self.archive)


def export_publication(
    tree: VersionTree,
    policy: PublicationPolicy | None = None,
    costs: ByteCostTable | None = None,
    max_versions: int = 12,
    verify: bool = True,
) -> ExportResult:
    """Compile, optimize, render, decode, and verify a replay export.

    The returned object contains both the JSON-safe archive and the in-memory
    optimized plan.  By default the archive is decoded and every root-to-node
    branch is compared with the permission-filtered synthesis.
    """

    costs = costs or default_cost_table()
    compiled = compile_publication(tree, policy)
    optimization = optimize_expression(compiled, costs, max_versions=max_versions)
    archive = build_archive(optimization.plan, compiled, cost_prices=costs.prices)
    decoded = decode_archive(archive)
    report = verify_archive(archive, compiled, decoded)
    if verify and not report.ok:
        details = "\n".join(report.failures[:20])
        raise ExportVerificationError(f"export verification failed:\n{details}")
    return ExportResult(
        compiled=compiled,
        optimization=optimization,
        archive=archive,
        decoded=decoded,
        verification=report,
    )

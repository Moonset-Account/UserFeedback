"""High-level public verification API."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from .comparison import compare_runs
from .engine import VerifyOptions, analyze_seed, public_snapshots_equal
from .errors import BootstrapVerifierError, SeedValidationError
from .models import BuildGraph, Seed
from .canonical import ReleasePolicy
from .report import SeedReport, VerificationReport

if TYPE_CHECKING:
    from .loader import VerificationTask


def verify_bootstrap(
    seeds: Sequence[Seed],
    graph: BuildGraph,
    policy: ReleasePolicy | None = None,
    options: VerifyOptions | None = None,
    *,
    task_id: str | None = None,
) -> VerificationReport:
    """Verify all seeds and compare their public bootstrap outputs.

    The default pass criterion is the requirement in the task: every seed must
    reach a cycle/tail on which all selected public artifacts are invariant,
    and all seeds' invariant public outputs must be byte-identical.

    Set ``VerifyOptions(strict_roundwise=True)`` to additionally require that
    synchronized public trajectories never disagree.  Divergence reports are
    always computed and attached even when the seeds later reconverge.
    """
    if not isinstance(seeds, Sequence) or isinstance(seeds, (str, bytes)):
        raise SeedValidationError("seeds must be a non-empty sequence of Seed objects")
    seeds = list(seeds)
    if not seeds:
        raise SeedValidationError("at least one seed is required")
    if not isinstance(graph, BuildGraph):
        raise SeedValidationError("graph must be a BuildGraph")

    seed_ids = [seed.id for seed in seeds]
    if len(set(seed_ids)) != len(seed_ids):
        raise SeedValidationError(f"seed ids must be unique; got {seed_ids}")

    options = options or VerifyOptions()
    policy = policy or ReleasePolicy()

    runs = {}
    seed_reports: list[SeedReport] = []
    blockers: list[str] = []

    for seed in seeds:
        try:
            analysis = analyze_seed(seed, graph, policy, options)
        except BootstrapVerifierError as exc:
            message = f"{type(exc).__name__}: {exc}"
            seed_reports.append(SeedReport.error(seed.id, message))
            blockers.append(f"seed {seed.id!r} failed simulation: {message}")
            continue
        runs[seed.id] = analysis
        seed_reports.append(SeedReport.from_analysis(analysis))
        if not analysis.stable:
            if analysis.cycle is not None:
                blockers.append(
                    f"seed {seed.id!r} reached raw cycle {analysis.cycle.interval} "
                    "but its public artifacts are not constant over the cycle"
                )
            else:
                blockers.append(f"seed {seed.id!r} did not reach a public stable tail")

    divergences = compare_runs(runs) if len(runs) >= 2 else []
    for divergence in divergences:
        if not divergence.eventually_reconverged:
            blockers.append(
                f"seeds {divergence.seed_a!r} and {divergence.seed_b!r} first differ at "
                f"generation {divergence.generation} artifact {divergence.artifact_id!r}; "
                "the separation persists in their eventual public outputs"
            )

    all_seeds_stable = len(runs) == len(seeds) and all(run.stable for run in runs.values())
    cross_seed_consistent = False
    common_public: dict[str, bytes] | None = None

    if all_seeds_stable:
        reference = next(iter(runs.values())).stable_public
        assert reference is not None
        cross_seed_consistent = all(
            public_snapshots_equal(reference, run.stable_public) for run in runs.values()
        )
        if cross_seed_consistent:
            common_public = dict(reference)
        else:
            blockers.append("all seeds stabilize, but their stable public artifacts differ")

    strict_roundwise_consistent = not divergences
    converged = all_seeds_stable and cross_seed_consistent

    warnings: list[str] = []
    if converged and divergences:
        warnings.append(
            "one or more seed pairs had transient public divergence but later reached the "
            "same invariant public output; see divergences for the recomputable first mismatch"
        )

    passed = converged and (not options.strict_roundwise or strict_roundwise_consistent)
    if not passed:
        if options.strict_roundwise and converged and divergences:
            verdict = "FAIL_STRICT_ROUNDWISE_MISMATCH"
        else:
            verdict = "FAIL"
    elif divergences:
        verdict = "PASS_WITH_TRANSIENT_PUBLIC_DIVERGENCE"
    else:
        verdict = "PASS"

    return VerificationReport(
        passed=passed,
        verdict=verdict,
        converged=converged,
        all_seeds_stable=all_seeds_stable,
        cross_seed_consistent=cross_seed_consistent,
        strict_roundwise_consistent=strict_roundwise_consistent,
        seed_reports=seed_reports,
        divergences=divergences,
        common_public=common_public,
        task_id=task_id,
        warnings=warnings,
        blockers=blockers,
        runs=runs,
    )


def verify_task(task: VerificationTask) -> VerificationReport:
    """Verify a loaded :class:`~bootstrap_verifier.loader.VerificationTask`."""
    return verify_bootstrap(
        task.seeds,
        task.graph,
        task.policy,
        task.options,
        task_id=task.task_id,
    )

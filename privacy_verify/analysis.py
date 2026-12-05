"""Privacy analysis over a :class:`~privacy_verify.model.TemplateProblem`.

Three top-level verdicts are kept strictly separate:

* ``"unique"``         -- all public markers are jointly feasible and the
                           sensitive dimension has exactly one feasible value
                           (the full public evidence exposes it);
* ``"ambiguous"``      -- all markers are jointly feasible but at least two
                           sensitive values remain possible (the dimension is
                           not exposed by the full evidence);
* ``"contradictory"``  -- no bounded template satisfies all markers: the
                           evidence is internally inconsistent.  A minimal
                           unsatisfiable marker subset (conflict) is reported.

For every feasible sensitive value a full witness vector is returned.

Independently of the full-set verdict, :func:`find_minimum_exposing_subsets`
searches for the *smallest* marker subsets that are themselves satisfiable
and pin the sensitive dimension to one value with a witness.  Crucially, an
unsatisfiable subset is never counted as exposing (vacuous truth is rejected),
which is how the library distinguishes genuine unique determination from
contradictory evidence even on inputs whose complete marker set has no model.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from itertools import combinations
from typing import Any, Sequence

from .model import TemplateProblem, problem_from_dict
from .solver import find_witness

STATUS_UNIQUE = "unique"
STATUS_AMBIGUOUS = "ambiguous"
STATUS_CONTRADICTORY = "contradictory"

#: Maximum number of minimum-cardinality subsets materialized in a report.
DEFAULT_MAX_REPORTS = 256


@dataclass(frozen=True)
class SensitiveValueReport:
    """One feasible value of the sensitive dimension plus a full witness."""

    value: int
    witness: tuple[int, ...]

    def to_dict(self) -> dict[str, Any]:
        return {"value": self.value, "witness": list(self.witness)}


@dataclass(frozen=True)
class SubsetReport:
    """A marker subset that alone pins the sensitive dimension."""

    indices: tuple[int, ...]
    labels: tuple[str | None, ...]
    cardinality: int
    pinned_value: int
    witness: tuple[int, ...]
    source: str = "subset"

    def to_dict(self) -> dict[str, Any]:
        return {
            "indices": list(self.indices),
            "labels": list(self.labels),
            "cardinality": self.cardinality,
            "pinned_value": self.pinned_value,
            "witness": list(self.witness),
            "source": self.source,
        }


@dataclass(frozen=True)
class ConflictReport:
    """An inclusion-minimal unsatisfiable subset of markers."""

    indices: tuple[int, ...]
    labels: tuple[str | None, ...]
    description: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "indices": list(self.indices),
            "labels": list(self.labels),
            "description": self.description,
        }


@dataclass
class PrivacyReport:
    """Complete result of :func:`analyze`."""

    status: str
    n: int
    sensitive_index: int
    sensitive_domain: tuple[int, int]
    marker_count: int
    name: str | None
    sensitive_values: list[SensitiveValueReport] = field(default_factory=list)
    exposing_subsets: list[SubsetReport] = field(default_factory=list)
    minimum_subset_cardinality: int | None = None
    minimum_subsets_truncated: bool = False
    conflict: ConflictReport | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def minimum_exposing_subset(self) -> SubsetReport | None:
        """One minimum-cardinality exposing subset (the first found)."""
        return self.exposing_subsets[0] if self.exposing_subsets else None

    @property
    def is_contradictory(self) -> bool:
        return self.status == STATUS_CONTRADICTORY

    @property
    def sensitive_value_unique(self) -> int | None:
        """The unique full-evidence sensitive value, or ``None`` otherwise."""
        if self.status == STATUS_UNIQUE and len(self.sensitive_values) == 1:
            return self.sensitive_values[0].value
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "name": self.name,
            "dimensions": self.n,
            "sensitive_index": self.sensitive_index,
            "sensitive_domain": list(self.sensitive_domain),
            "marker_count": self.marker_count,
            "sensitive_values": [v.to_dict() for v in self.sensitive_values],
            "sensitive_value_unique": self.sensitive_value_unique,
            "minimum_exposing_subset": (
                self.minimum_exposing_subset.to_dict()
                if self.minimum_exposing_subset is not None
                else None
            ),
            "minimum_subset_cardinality": self.minimum_subset_cardinality,
            "minimum_subsets_truncated": self.minimum_subsets_truncated,
            "exposing_subsets": [s.to_dict() for s in self.exposing_subsets],
            "conflict": self.conflict.to_dict() if self.conflict is not None else None,
            "notes": list(self.notes),
        }


# ---------------------------------------------------------------------------
# Projection / subset evaluation
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class SubsetVerdict:
    state: str  # "unsat" | "unique" | "multiple"
    pinned_value: int | None = None
    witness: tuple[int, ...] | None = None
    alternative_value: int | None = None


def evaluate_marker_subset(problem: TemplateProblem, indices: Sequence[int]) -> SubsetVerdict:
    """Evaluate a marker subset under the problem bounds.

    Returns ``unsat`` when the subset has no bounded template, ``unique``
    when its feasible projection on the sensitive dimension is a singleton
    (with a witness), or ``multiple`` otherwise.
    """
    indices = tuple(indices)
    rows = problem.rows_for(indices)
    s = problem.sensitive
    lo_s, hi_s = problem.bounds[s]

    witness = find_witness(rows, problem.bounds)
    if witness is None:
        return SubsetVerdict(state="unsat")

    pinned = witness[s]
    for value in range(lo_s, hi_s + 1):
        if value == pinned:
            continue
        alt = find_witness(rows, problem.bounds, fixes={s: value})
        if alt is not None:
            return SubsetVerdict(
                state="multiple", pinned_value=pinned, witness=witness,
                alternative_value=value,
            )
    return SubsetVerdict(state="unique", pinned_value=pinned, witness=witness)


def _build_subset_report(
    problem: TemplateProblem, indices: Sequence[int], verdict: SubsetVerdict
) -> SubsetReport:
    idx = tuple(indices)
    return SubsetReport(
        indices=idx,
        labels=tuple(problem.marker_label(i) for i in idx),
        cardinality=len(idx),
        pinned_value=verdict.pinned_value,  # type: ignore[arg-type]
        witness=verdict.witness,  # type: ignore[arg-type]
    )


def all_sensitive_values(problem: TemplateProblem) -> list[SensitiveValueReport]:
    """Return every feasible sensitive value, each with one witness.

    Every integer in the sensitive dimension's bounded domain is tested with
    an exact solver call, so the result is complete by construction.
    """
    s = problem.sensitive
    lo_s, hi_s = problem.bounds[s]
    rows = problem.all_rows()
    reports: list[SensitiveValueReport] = []
    for value in range(lo_s, hi_s + 1):
        witness = find_witness(rows, problem.bounds, fixes={s: value})
        if witness is not None:
            reports.append(SensitiveValueReport(value=value, witness=witness))
    return reports


def find_minimum_exposing_subsets(
    problem: TemplateProblem,
    *,
    max_reports: int = DEFAULT_MAX_REPORTS,
) -> tuple[list[SubsetReport], int | None, bool]:
    """Find all minimum-cardinality marker subsets that expose the sensitive dim.

    Search is iterative deepening over subset cardinality (including the
    empty subset, which exposes the dimension only when its bound domain is a
    singleton).  At the first cardinality with hits, all found subsets of
    that cardinality are returned (up to ``max_reports``).  A smaller
    cardinality can never be missed because every combination of every
    smaller size is evaluated first.

    Returns ``(reports, cardinality, truncated)``.  ``reports`` is empty when
    no consistent exposing subset exists.
    """
    m = len(problem.markers)

    def collect(indices: tuple[int, ...]) -> SubsetReport | None:
        verdict = evaluate_marker_subset(problem, indices)
        if verdict.state == "unique":
            return _build_subset_report(problem, indices, verdict)
        return None

    empty = collect(())
    if empty is not None:
        return [empty], 0, False

    for k in range(1, m + 1):
        hits: list[SubsetReport] = []
        truncated = False
        for combo in combinations(range(m), k):
            report = collect(combo)
            if report is not None:
                hits.append(report)
                if len(hits) >= max_reports:
                    truncated = True
                    break
        if hits:
            return hits, k, truncated
    return [], None, False


def find_minimal_conflict(problem: TemplateProblem) -> ConflictReport:
    """Return one inclusion-minimal unsatisfiable marker subset (MUS).

    Uses deletion-based shrinking from the full marker set.  Infeasibility is
    monotone under adding constraints, and the single pass yields a core
    where removing any retained marker restores feasibility.
    """
    core: list[int] = list(range(len(problem.markers)))
    for idx in list(core):
        trial = [j for j in core if j != idx]
        if find_witness(problem.rows_for(trial), problem.bounds) is None:
            core = trial
    indices = tuple(core)
    descriptions = "; ".join(problem.marker_description(i) for i in indices)
    return ConflictReport(
        indices=indices,
        labels=tuple(problem.marker_label(i) for i in indices),
        description=f"minimal contradictory evidence: {descriptions}",
    )


# ---------------------------------------------------------------------------
# Top-level entry point
# ---------------------------------------------------------------------------

def analyze(spec: TemplateProblem | Mapping[str, Any], *, max_reports: int = DEFAULT_MAX_REPORTS) -> PrivacyReport:
    """Run the full privacy verification for a problem specification.

    Accepts either a :class:`TemplateProblem` or a JSON-friendly mapping as
    produced by :func:`privacy_verify.model.problem_from_dict`.
    """
    if isinstance(spec, TemplateProblem):
        problem = spec
    elif isinstance(spec, Mapping):
        problem = problem_from_dict(spec)
    else:
        raise TypeError("analyze() expects a TemplateProblem or a mapping specification")

    s = problem.sensitive
    lo_s, hi_s = problem.bounds[s]
    notes: list[str] = []

    values = all_sensitive_values(problem)

    if values:
        if len(values) == 1:
            status = STATUS_UNIQUE
            notes.append(
                f"全部 {len(problem.markers)} 个公开标记联合可行，敏感维 x[{s}] "
                f"被唯一确定为 {values[0].value}。"
            )
            conflict = None
        else:
            status = STATUS_AMBIGUOUS
            notes.append(
                f"全部标记联合可行，但敏感维 x[{s}] 仍有 {len(values)} 个可行取值 "
                f"{[v.value for v in values]}；完整证据未单独暴露该维。"
            )
            notes.append(
                "任意标记子集的约束都弱于全集，其可行投影是全集投影的超集，"
                "因此不存在能单独暴露该维的标记子集。"
            )
            return PrivacyReport(
                status=status,
                n=problem.n,
                sensitive_index=s,
                sensitive_domain=(lo_s, hi_s),
                marker_count=len(problem.markers),
                name=problem.name,
                sensitive_values=values,
                exposing_subsets=[],
                minimum_subset_cardinality=None,
                conflict=None,
                notes=notes,
            )
    else:
        status = STATUS_CONTRADICTORY
        notes.append(
            "不存在满足全部公开标记与边界的模板：证据互相矛盾（UNSAT）。"
            "本报告不会把矛盾系统经“爆炸式”推断得到的任何值当作敏感取值。"
        )
        conflict = find_minimal_conflict(problem)
        notes.append(
            f"最小矛盾标记子集为 {list(conflict.indices)}；该子集不可行，"
            "而删除其中任意一个标记后恢复可行。"
        )

    # Minimum-cardinality consistent exposing subsets.  For the unique case
    # this is the requested minimal leaking subset of the public evidence;
    # for the contradictory case it distinguishes coherent subset-level
    # determination from the global contradiction.
    subsets, cardinality, truncated = find_minimum_exposing_subsets(
        problem, max_reports=max_reports
    )
    if status == STATUS_CONTRADICTORY:
        if subsets:
            pinned = sorted({rep.pinned_value for rep in subsets})
            if cardinality == 0:
                notes.append(
                    "尽管全部标记矛盾，敏感维的边界域本身只有一个取值 "
                    f"{pinned}（空标记子集即由边界确定）；该结论来自边界而非矛盾标记。"
                )
            else:
                notes.append(
                    "尽管完整证据矛盾，仍存在自洽的最小标记子集可单独确定敏感维，"
                    f"对应取值 {pinned}（见 exposing_subsets；这些见证只满足该子集，"
                    "不满足全部标记）。"
                )
        else:
            notes.append(
                "在所有自洽标记子集中，没有任何一个能单独确定敏感维；"
                "该输入的问题仅是证据互相矛盾。"
            )
    else:
        notes.append(
            f"找到 {len(subsets)} 个最小基数（{cardinality} 个标记）的暴露子集"
            + ("（数量达到上限，列表可能被截断）" if truncated else "。")
        )

    return PrivacyReport(
        status=status,
        n=problem.n,
        sensitive_index=s,
        sensitive_domain=(lo_s, hi_s),
        marker_count=len(problem.markers),
        name=problem.name,
        sensitive_values=values,
        exposing_subsets=subsets,
        minimum_subset_cardinality=cardinality,
        minimum_subsets_truncated=truncated,
        conflict=conflict,
        notes=notes,
    )


# ---------------------------------------------------------------------------
# Human-readable rendering
# ---------------------------------------------------------------------------

def format_human_report(report: PrivacyReport) -> str:
    lines: list[str] = []
    title = report.name or "privacy verification"
    lines.append(f"== Privacy report: {title} ==")
    status_cn = {
        STATUS_UNIQUE: "唯一确定 (unique)",
        STATUS_AMBIGUOUS: "多值可行 (ambiguous)",
        STATUS_CONTRADICTORY: "证据矛盾 (contradictory)",
    }[report.status]
    lines.append(f"status: {status_cn}")
    lines.append(
        f"dimensions: {report.n}; sensitive x[{report.sensitive_index}] "
        f"domain=[{report.sensitive_domain[0]}, {report.sensitive_domain[1]}]; "
        f"markers: {report.marker_count}"
    )
    if report.sensitive_values:
        lines.append("feasible sensitive values (value -> witness):")
        for item in report.sensitive_values:
            lines.append(f"  x[{report.sensitive_index}]={item.value}  witness={list(item.witness)}")
    else:
        lines.append("feasible sensitive values: <none — full marker set is infeasible>")
    if report.conflict is not None:
        lines.append(f"minimal conflict: markers {list(report.conflict.indices)}")
        lines.append(f"  {report.conflict.description}")
    if report.exposing_subsets:
        lines.append(
            f"minimum exposing subset(s), cardinality={report.minimum_subset_cardinality}:"
        )
        for sub in report.exposing_subsets:
            lines.append(
                f"  markers {list(sub.indices)} labels={list(sub.labels)} "
                f"-> x[{report.sensitive_index}]={sub.pinned_value} "
                f"subset_witness={list(sub.witness)}"
            )
        if report.minimum_subsets_truncated:
            lines.append("  (list truncated at max_reports)")
    else:
        lines.append("minimum exposing subset: <none>")
    if report.notes:
        lines.append("notes:")
        for note in report.notes:
            lines.append(f"  - {note}")
    return "\n".join(lines)

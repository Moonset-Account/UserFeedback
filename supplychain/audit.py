"""审核门面：输入介质描述，输出可发布结论或极小冲突核。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Union

from .model import AuditModel, PackagedFile
from .solver import NoSolution, Problem, _carrying_terms

__all__ = [
    "audit_media",
    "AuditResult",
    "ConflictItem",
    "NoticeEntry",
    "PackageNotices",
    "TermChoice",
    "ModelError",
    "NoSolution",
]


@dataclass(frozen=True)
class TermChoice:
    """一个组件版本的最终条款选择。"""

    component: str
    version: str
    term_id: str
    packages: tuple[str, ...]
    own_obligations: frozenset[str]
    effective_obligations: frozenset[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "component": self.component,
            "version": self.version,
            "term_id": self.term_id,
            "packages": list(self.packages),
            "own_obligations": sorted(self.own_obligations),
            "effective_obligations": sorted(self.effective_obligations),
        }


@dataclass(frozen=True)
class NoticeEntry:
    notice_id: str
    notice_text: str | None
    obligations: tuple[str, ...]
    # 每条声明的责任来源：由哪些组件版本的哪些义务触发（含传递来源）
    sources: tuple[dict[str, Any], ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "notice_id": self.notice_id,
            "notice_text": self.notice_text,
            "obligations": list(self.obligations),
            "sources": list(self.sources),
        }


@dataclass(frozen=True)
class PackageNotices:
    package_id: str
    notice_ids: tuple[str, ...]
    entries: tuple[NoticeEntry, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "package_id": self.package_id,
            "notice_ids": list(self.notice_ids),
            "entries": [e.to_dict() for e in self.entries],
        }


@dataclass(frozen=True)
class ConflictItem:
    """极小冲突核中的一个输入约束原子。"""

    atom_id: str
    kind: str
    description: str
    evidence: dict[str, Any]
    # 责任来源可一路追到的实际打包文件
    files: tuple[dict[str, Any], ...]
    # 实测结论：仅删除本原子后约束集变为可满足
    removal_resolves: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "atom_id": self.atom_id,
            "kind": self.kind,
            "description": self.description,
            "evidence": self.evidence,
            "files": list(self.files),
            "removal_resolves": self.removal_resolves,
        }


@dataclass(frozen=True)
class AuditResult:
    releasable: bool
    choices: tuple[TermChoice, ...] = ()
    package_notices: tuple[PackageNotices, ...] = ()
    distinct_notice_count: int = 0
    conflict_items: tuple[ConflictItem, ...] = ()
    minimal_core_verified: bool = False
    summary: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "releasable": self.releasable,
            "choices": [c.to_dict() for c in self.choices],
            "package_notices": [p.to_dict() for p in self.package_notices],
            "distinct_notice_count": self.distinct_notice_count,
            "conflict_items": [c.to_dict() for c in self.conflict_items],
            "minimal_core_verified": self.minimal_core_verified,
            "summary": self.summary,
        }


def audit_media(source: Union[AuditModel, dict[str, Any]]) -> AuditResult:
    """审核整套安装介质。

    参数
    ====
    source: :class:`AuditModel` 或符合 README 约定的输入字典。

    返回
    ====
    :class:`AuditResult`：可发布时给条款选择与各包声明（声明数已最小化）；
    不可发布时给经实测验证的极小冲突核。
    """
    model = source if isinstance(source, AuditModel) else AuditModel.from_dict(source)
    problem = Problem.build(model)

    try:
        cost, assignment = problem.optimize_notices()
    except NoSolution:
        return _build_conflict_result(model, problem)

    return _build_release_result(model, problem, assignment, cost)


# ---------------------------------------------------------------------- #
# 可发布结果
# ---------------------------------------------------------------------- #
def _build_release_result(
    model: AuditModel,
    problem: Problem,
    assignment: dict[int, bool],
    cost: int,
) -> AuditResult:
    effective = problem.effective_obligations(assignment)
    chosen = dict(problem.selection(assignment))

    choices: list[TermChoice] = []
    for v in problem.present:
        term_id = chosen[v]
        term = _term(model, v, term_id)
        packages = tuple(
            sorted({f.package_id for f in model.files_by_version.get(v, [])})
        )
        choices.append(
            TermChoice(
                component=v[0],
                version=v[1],
                term_id=term_id,
                packages=packages,
                own_obligations=term.obligations,
                effective_obligations=effective[v],
            )
        )

    package_notices = tuple(
        _notices_for_package(pid, model, problem, effective)
        for pid in sorted(model.packages)
    )
    summary = (
        f"可发布：{len(choices)} 个组件版本完成一致的条款选择，"
        f"整套介质需随附 {cost} 种不同声明。"
    )
    return AuditResult(
        releasable=True,
        choices=tuple(choices),
        package_notices=package_notices,
        distinct_notice_count=cost,
        summary=summary,
    )


def _notices_for_package(
    package_id: str,
    model: AuditModel,
    problem: Problem,
    effective: dict[tuple[str, str], frozenset[str]],
) -> PackageNotices:
    pkg = model.packages[package_id]
    versions = sorted({(f.component, f.version) for f in pkg.files})

    # notice_id -> 触发它的义务及来源
    notice_obligations: dict[str, set[str]] = {}
    sources: dict[str, list[dict[str, Any]]] = {}

    for v in versions:
        chosen_id = _chosen_term_id(problem, v)
        own = _term(model, v, chosen_id).obligations
        for obligation in sorted(effective[v]):
            notice_id = model.notice_id_for(obligation)
            notice_obligations.setdefault(notice_id, set()).add(obligation)
            source: dict[str, Any] = {
                "component": v[0],
                "version": v[1],
                "obligation": obligation,
            }
            if obligation not in own:
                origin = _find_propagation_origin(model, problem, v, obligation)
                if origin is not None:
                    source["propagated_from"] = {
                        "component": origin[0],
                        "version": origin[1],
                    }
            sources.setdefault(notice_id, []).append(source)

    notice_ids = tuple(sorted(notice_obligations))
    entries = tuple(
        NoticeEntry(
            notice_id=nid,
            notice_text=model.notice_text(nid),
            obligations=tuple(sorted(notice_obligations[nid])),
            sources=tuple(
                sorted(sources[nid], key=lambda s: (s["component"], s["version"]))
            ),
        )
        for nid in notice_ids
    )
    return PackageNotices(package_id, notice_ids, entries)


def _find_propagation_origin(
    model: AuditModel,
    problem: Problem,
    target: tuple[str, str],
    obligation: str,
) -> tuple[str, str] | None:
    """在可达的下层版本中找一个实际选择了携带该义务条款的版本。"""
    selection = problem.selection(problem.last_assignment)  # type: ignore[arg-type]
    chosen = dict(selection)
    for lower in sorted(problem.reachable.get((target, obligation), frozenset())):
        if lower not in chosen:
            continue
        if obligation in _term(model, lower, chosen[lower]).obligations:
            return lower
    return None


def _chosen_term_id(problem: Problem, v: tuple[str, str]) -> str:
    return dict(problem.selection(problem.last_assignment))[v]  # type: ignore[arg-type]


def _term(model: AuditModel, v: tuple[str, str], term_id: str):
    for term in model.components[v].terms:
        if term.term_id == term_id:
            return term
    raise KeyError(f"版本 {v} 不存在条款 {term_id}")


# ---------------------------------------------------------------------- #
# 不可发布结果：删除法极小不可满足核（MUS）
# ---------------------------------------------------------------------- #
def _build_conflict_result(model: AuditModel, problem: Problem) -> AuditResult:
    all_ids = [a.atom_id for a in problem.atoms]
    full_set = frozenset(all_ids)
    mus = list(all_ids)

    # 逐原子尝试删除：删掉后（其余全部原子仍生效）仍不可满足，则它不是核的必要成员
    for atom_id in list(mus):
        trial = full_set - {atom_id}
        if not Problem.build(model, trial).is_satisfiable():
            mus.remove(atom_id)

    mus_set = frozenset(mus)

    # 实测验证：
    # 1) 完整约束集不可满足（入口已确认，这里复核）；
    # 2) 核中每个原子都是必要的：从完整约束集删去该原子即可满足。
    full_unsat = not problem.is_satisfiable()
    removal_checks: dict[str, bool] = {}
    for atom_id in mus:
        trial = full_set - {atom_id}
        removal_checks[atom_id] = Problem.build(model, trial).is_satisfiable()
    minimal_verified = full_unsat and all(removal_checks.values())

    atom_by_id = {a.atom_id: a for a in problem.atoms}
    trace_problem = Problem.build(model, mus_set)
    items: list[ConflictItem] = []
    for atom_id in mus:
        atom = atom_by_id[atom_id]
        files = _trace_files(model, trace_problem, atom)
        items.append(
            ConflictItem(
                atom_id=atom.atom_id,
                kind=atom.kind,
                description=atom.description,
                evidence=dict(atom.evidence),
                files=files,
                removal_resolves=removal_checks[atom_id],
            )
        )

    summary = (
        f"不可发布：发现含 {len(items)} 项输入约束的极小冲突核，"
        "删除其中任意一项即可解除冲突（各项均已实测验证）。"
        if minimal_verified
        else "不可发布：冲突核极小性验证未通过，请检查输入。"
    )
    return AuditResult(
        releasable=False,
        conflict_items=tuple(items),
        minimal_core_verified=minimal_verified,
        summary=summary,
    )


def _trace_files(
    model: AuditModel, problem: Problem, atom: Atom
) -> tuple[dict[str, Any], ...]:
    """把冲突原子关联到实际打包文件，维护者可从文件追到责任来源。"""
    if atom.files:
        return atom.files

    versions: list[tuple[str, str]] = []
    if atom.kind == "relationship":
        upper = (
            atom.evidence["upper"]["component"],
            atom.evidence["upper"]["version"],
        )
        lower = (
            atom.evidence["lower"]["component"],
            atom.evidence["lower"]["version"],
        )
        versions = [upper, lower]
    elif atom.kind == "mutex":
        for global_id in atom.evidence["terms"]:
            head, _ = global_id.split("#", 1)
            c, ver = head.split("/", 1)
            versions.append((c, ver))
    elif atom.kind in ("conflict_policy", "forbidden_policy"):
        versions = _policy_affected_versions(model, problem, atom)
    else:  # pragma: no cover - 未知类型保守处理
        versions = []

    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for v in versions:
        for f in model.files_by_version.get(v, []):
            key = (f.package_id, f.path)
            if key in seen:
                continue
            seen.add(key)
            out.append(_file_dict(f))
    return tuple(sorted(out, key=lambda d: (d["package_id"], d["path"])))


def _policy_affected_versions(
    model: AuditModel, problem: Problem, atom: Atom
) -> list[tuple[str, str]]:
    present = set(problem.present)
    affected: set[tuple[str, str]] = set()
    if atom.kind == "forbidden_policy":
        obligation = atom.evidence["obligation"]
        obligations = [obligation]
    else:
        obligations = list(atom.evidence["obligations"])
    for v in problem.present:
        for obligation in obligations:
            if _carrying_terms(
                v,
                obligation,
                model,
                problem.reachable,
                problem.var_index,
                present,
            ):
                affected.add(v)
    return sorted(affected)


def _file_dict(f: PackagedFile) -> dict[str, Any]:
    return {
        "package_id": f.package_id,
        "path": f.path,
        "component": f.component,
        "version": f.version,
    }

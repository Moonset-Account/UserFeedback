"""Test support: graph builders, a brute-force oracle, and factories."""

from __future__ import annotations

import itertools
import random
from typing import Any, Dict, Iterable, Optional, Sequence, Tuple

from proof_trimmer import Graph, parse_graph
from proof_trimmer.disclosure import is_exportable


def make_package(
    package_id: str,
    size: int,
    *,
    institution: str = "inst-a",
    covers: Sequence[str] = (),
    prereqs: Sequence[str] = (),
    disclosure: str = "public",
    components: Optional[Sequence[str]] = None,
    role: Sequence[str] = (),
    note: str = "",
) -> dict:
    return {
        "id": package_id,
        "size": size,
        "components": list(components if components is not None else [f"sha256:{package_id}"]),
        "institution": institution,
        "covers": list(covers),
        "prereqs": list(prereqs),
        "disclosure": disclosure,
        "role": list(role),
        "note": note,
    }


def make_version(
    version_id: str,
    required: Sequence[str],
    min_witnesses: Optional[Dict[str, int]] = None,
) -> dict:
    raw: Dict[str, Any] = {
        "id": version_id,
        "required_checks": list(required),
    }
    if min_witnesses is not None:
        raw["min_witnesses"] = dict(min_witnesses)
    return raw


def build_graph(
    packages: Iterable[dict],
    versions: Iterable[dict],
    groups: Optional[Dict[str, Sequence[str]]] = None,
) -> Graph:
    raw: Dict[str, Any] = {
        "schema_version": 1,
        "packages": list(packages),
        "versions": list(versions),
    }
    if groups is not None:
        raw["groups"] = {k: list(v) for k, v in groups.items()}
    return parse_graph(raw)


def brute_force(
    graph: Graph,
    version_id: str,
    ceiling: str,
) -> Tuple[Optional[int], Tuple[str, ...]]:
    """Exhaustively find the minimum-size feasible closed selection.

    Independent of :mod:`proof_trimmer.solver`: it enumerates every subset and
    checks the *definition* of the problem directly.  Intended for small graphs
    only.  Among equal-size feasible selections the lexicographically smallest
    is returned, so callers should compare *sizes* against the solver, which is
    free to return any minimum-size selection.
    """
    version = graph.versions[version_id]
    ids = graph.package_ids()
    best_size: Optional[int] = None
    best_selection: Tuple[str, ...] = ()
    for r in range(len(ids) + 1):
        for combo in itertools.combinations(ids, r):
            chosen = set(combo)
            size = sum(graph.packages[pid].size for pid in chosen)
            if best_size is not None and size > best_size:
                continue
            if any(
                not is_exportable(graph.packages[pid].disclosure, ceiling)
                for pid in chosen
            ):
                continue
            if any(
                any(prereq not in chosen for prereq in graph.packages[pid].prereqs)
                for pid in chosen
            ):
                continue
            ok = True
            for check in version.required_checks:
                groups = {
                    graph.group_of(graph.packages[pid].institution)
                    for pid in chosen
                    if check in graph.packages[pid].covers
                }
                if len(groups) < version.minimum_for(check):
                    ok = False
                    break
            if not ok:
                continue
            if (
                best_size is None
                or size < best_size
                or (size == best_size and tuple(sorted(chosen)) < best_selection)
            ):
                best_size = size
                best_selection = tuple(sorted(chosen))
    return best_size, best_selection


def random_graph(rng: random.Random) -> Graph:
    """A small random graph used to cross-check the solver against brute force."""
    n = rng.randint(1, 6)
    checks = ["c1", "c2", "c3"][: rng.randint(1, 3)]
    institutions = ["i1", "i2", "i3", "i4"]
    ids = [f"p{i}" for i in range(n)]
    packages = []
    for index, package_id in enumerate(ids):
        # Prerequisites may point at any package (including later ones) so the
        # generator produces cycles; self-references are allowed too.
        prereqs = rng.sample(ids, k=rng.randint(0, min(2, n)))
        if index % 7 == 3:
            prereqs = prereqs + [package_id]
        covers = rng.sample(checks, k=rng.randint(0, len(checks)))
        packages.append(
            make_package(
                package_id,
                rng.randint(1, 9),
                institution=rng.choice(institutions),
                covers=covers,
                prereqs=sorted(set(prereqs)),
                disclosure=rng.choice(["public", "partner", "internal"]),
            )
        )
    # Randomly put some institutions into shared groups.
    groups: Dict[str, list[str]] = {}
    present = sorted({p["institution"] for p in packages})
    if len(present) >= 2 and rng.random() < 0.6:
        members = rng.sample(present, k=rng.randint(2, len(present)))
        groups["joint"] = members
    required = rng.sample(checks, k=rng.randint(1, len(checks)))
    min_witnesses = {
        check: rng.randint(1, 2) for check in required if rng.random() < 0.4
    }
    version = make_version("v", required, min_witnesses)
    return build_graph(packages, [version], groups or None)

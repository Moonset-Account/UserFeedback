# Acceptance-proof trimmer

Given a purely offline acceptance-proof graph, pick the **minimum-total-size
exportable closure** of proof packages that demonstrates a named software
version, and — when export permission makes that impossible — report exactly
which required checks are left uncovered and which references cause the gap.

This is a defensive planning tool: it only *selects* packages that may leave the
organisation. It never talks to the network, never reads credentials, and never
generates or executes any attack material.

## Concepts

| Term | Meaning |
| --- | --- |
| **Package** | A witness bundle. Declares component digests (`components`), the institution that witnessed it (`institution`), the acceptance checks it covers (`covers`), the packages it builds on (`prereqs`), and the furthest level it may be disclosed at (`disclosure`). Optional `role` and `note` are descriptive only. |
| **Version** | The set of acceptance checks a release must demonstrate (`required_checks`), plus an optional per-check minimum number of *independent* witnesses (`min_witnesses`, default `1`). |
| **Group relation** | Institutions listed in the same `groups` entry are **not** mutually independent. An institution not listed in any group is its own independent group. |
| **Export ceiling** | The furthest disclosure level allowed to leave the organisation: `public < partner < internal`. |

A selection is valid when:

1. it is **prerequisite-closed** — everything a selected package needs is also
   selected (cycles, including self-loops, are allowed and handled);
2. every selected package is **at or below the ceiling** (directly and through
   its whole prerequisite closure);
3. every required check has at least its minimum number of witnesses drawn from
   **pairwise distinct institution groups**.

Among all valid selections the trimmer returns one of **minimum total size**
(`size` is the package's declared cost). Ties are broken deterministically; any
minimum-size answer is correct.

## Install / run

Python 3.11.6, standard library only. No dependencies.

```sh
# library
python3 - <<'PY'
from proof_trimmer import load_graph, trim, verify_result
graph = load_graph("examples/release.json")
result = trim(graph, "v1", ceiling="partner")
verify_result(graph, "v1", result)       # independent audit; raises on error
print(result.selection, result.total_size)
PY

# command line
python3 -m proof_trimmer --graph examples/release.json --version v1 --ceiling partner
python3 -m proof_trimmer --graph examples/release.json --version v1 --ceiling partner --verify
```

CLI exit status: `0` feasible, `3` infeasible (JSON gaps on stdout), `2` invalid
input. `--verify` re-audits a feasible selection and fails hard if the result is
internally inconsistent.

## Public API

```python
from proof_trimmer import (
    load_graph, loads_graph, parse_graph,   # input + validation
    trim, verify_result,                    # selection + audit
    TrimResult, Witness, Gap, BlockedCandidate,
    Graph, Package, Version, TrimmingError,
    DISCLOSURE_ORDER, DISCLOSURE_RANK,
)
```

### `load_graph(path)` / `loads_graph(text)` / `parse_graph(obj)`

Load and validate a graph. Input is untrusted: duplicate JSON keys, non-UTF-8
bytes, unknown/missing fields, wrong types, duplicate ids, dangling
prerequisites, invalid disclosure levels and bad `min_witnesses` references all
raise `TrimmingError`. **Cycles are explicitly accepted** (prerequisite cycles
included) because the spec requires handling them. A group may name an
institution that no package in this subset uses; that member is simply inert.

### `trim(graph, version_id, ceiling) -> TrimResult`

The core call. `ceiling` is one of `"public" | "partner" | "internal"`.

`TrimResult` fields:

* `feasible` — whether a valid exportable closure exists.
* `selection` — sorted tuple of selected package ids (empty when infeasible).
* `total_size` — sum of the selected packages' sizes.
* `witnesses` — per check, the independent witnesses (`Witness.package`,
  `.institution`, `.group`) a downstream reader can follow. Always at least the
  required count, all from distinct groups, all inside `selection`.
* `attested_components` — sorted union of component digests attested by the
  selection.
* `manifest` — per selected package, the details needed to re-derive the above
  (`size`, `institution`, `group`, `disclosure`, `role`, `components`, `covers`,
  `prereqs`).
* `gaps` — when infeasible, one `Gap` per uncovered check (see below).
* `.as_dict()` — the JSON-ready payload the CLI prints.

### `verify_result(graph, version_id, result) -> None`

Independent re-audit of a feasible result. Re-derives prerequisite closure,
exportability, per-check group counts, witness membership/groups and total size
from the graph and raises `TrimmingError` on any mismatch. It does not trust the
solver's bookkeeping. (Infeasible results have no selection to audit.)

### Gap diagnostics (infeasible versions)

Each `Gap` reports:

* `check`, `required_witnesses`, `available_groups` — the shortfall;
* `blocked_candidates` — every package that could have helped but cannot be
  exported, each with `blocking_package`, `blocking_disclosure`, the shortest
  `path` from the candidate to that blocker, and `adds_independent_group`
  (whether it would have supplied a new group);
* `reason` — a human-readable summary.

## JSON schema

```json
{
  "schema_version": 1,
  "groups": {"joint": ["acme-audit", "acme-test"]},
  "packages": [
    {
      "id": "build-audit",
      "size": 30,
      "components": ["sha256:build-1"],
      "institution": "acme-audit",
      "covers": ["build-repro"],
      "prereqs": ["core-common"],
      "disclosure": "partner",
      "role": ["builder"],
      "note": "optional free text"
    }
  ],
  "versions": [
    {
      "id": "v1",
      "required_checks": ["build-repro", "security"],
      "min_witnesses": {"build-repro": 2}
    }
  ]
}
```

Required package keys: `id, size, components, institution, covers, prereqs,
disclosure`. Optional: `role` (list of strings), `note` (string). `id`s must be
unique; `prereqs` must name existing packages.

## Examples

* `examples/release.json` — a feasible run under `partner`, and an infeasible
  run under `public` where the security witness is internal-only.
* `examples/blocked.json` — a shared-prerequisite trap: a cheap witness sits on
  an internal prerequisite, the alternative shares the cheap witness's
  consortium group, so two independent witnesses cannot be exported.

```sh
python3 -m proof_trimmer --graph examples/blocked.json --version v2 --ceiling partner
```

## Verification range (what the tests prove)

Run the suite:

```sh
python3 -m unittest discover -s tests -v
```

All tests use **locally synthesised data**; no network, credentials or external
targets are involved. Coverage:

* **Model & loader** (`test_model.py`) — every validation rule, duplicate-key
  rejection, cycle and self-loop acceptance, group overlap rejection, non-UTF-8
  and missing files.
* **Disclosure** (`test_disclosure.py`) — ordering, ceiling filtering,
  prerequisite-above-ceiling blocking, level selection.
* **Exactness** (`test_oracle.py`) — 600 random small graphs cross-checked
  against an independent brute-force oracle that enumerates every subset;
  feasible *and* infeasible verdicts and exact minimum sizes must agree. Also a
  no-cheaper-subset property check.
* **Structure** (`test_solver.py`) — shared prerequisites paid once, alternates,
  forced second witnesses, grouped institutions not counting as independent,
  two-node and self cycles, shared base across checks, shared cheapest candidate.
* **Gaps** (`test_gaps.py`) — no-cover, ceiling-blocked, prerequisite-blocked
  (with shortest blocking path), independence shortfall, multi-check, and
  JSON-shape of the report.
* **Verifier** (`test_verify.py`) — each audited invariant is shown to *fail*
  when deliberately corrupted; manifest, determinism and serialisation.
* **Search internals** (`test_search_internals.py`) — admissible lower bound,
  greedy-trap avoidance, cycle-safe closure cache.
* **CLI** (`test_cli.py`) — exit codes, `--verify`, bad input, both examples.

Larger randomised runs (up to ~60 packages, multi-witness, heavy overlap,
uniform-cost tie storms) were exercised during development and stay well under a
second per instance; the committed suite keeps the corpus small enough to run in
well under a second overall.

## Known limits

* Exact minimisation is exponential in the worst case (it is a set-cover
  variant). The admissible lower bound keeps realistic release graphs fast; very
  large, adversarial graphs may take longer.
* `min_witnesses` is per check and counts distinct groups only; a package cannot
  cast two witnesses for the same check even with several roles.
* The model treats `size` as a single scalar cost; multi-objective trade-offs
  are out of scope.

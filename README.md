# Regression localiser

A worst-case-optimal next-rerun planner for CI regression bisection on a small
commit **merge graph**, robust to **one inverted test record** over the whole
investigation.

Given a commit graph, the set of commits CI can re-run, and the test results
you already have, the tool answers: **which commit should I test next so that
the worst-case number of remaining runs needed to name the guilty commit is as
small as possible?** Ties are broken by the lexicographically smallest commit
name.

## Model

* **One first-failing commit.** Exactly one commit `c` first introduced the
  fault. Then `c` and every *descendant* of `c` fail, and every commit that is
  not a descendant of `c` passes. `c` itself fails (the ancestor relation is
  reflexive).
* **At most one inverted record.** Across the whole investigation at most one
  recorded outcome is reversed: a failing run recorded as `pass`, or a passing
  run recorded as `fail`. (This is the "测试结果记录反了" tolerance.)
* **Consistency.** Candidate `c` is admissible when at most one recorded
  observation disagrees with what `c` predicts. If no commit is admissible, the
  observations cannot be explained within the tolerance and that is reported
  explicitly (`status = "inconsistent"`).
* **Re-tests.** A commit may be tested more than once, and each recorded result
  counts separately against the one-inversion budget. The planner treats every
  re-runnable commit as a legal probe, including ones already recorded, because
  a second record for a commit can eliminate a hypothesis that already spent its
  single inversion on an earlier record. Probing a commit whose recorded answers
  already match is scored as a **stall** (infinite cost) — the adversary can
  repeat that answer forever, so it guarantees nothing.

## Guarantee and optimality

A strategy is a decision tree with the adversary choosing both the true broken
commit *and* the position of the inverted record. For a probe `p`:

```
cost(p) = 1 + max(cost(child_fail), cost(child_pass))
```

The recommended probe minimises `cost`; ties go to the smallest name. The
planner computes `cost` exactly by memoised minimax over the hypothesis space
(`regression_localizer/planner.py`), not by a heuristic.

The worst case is large in principle: with one arbitrary inversion anywhere, a
tip `fail` tells you almost nothing (any commit can explain it by spending its
flip). That is a property of the problem, not of the planner — the returned
`worst_case_runs` is the honest minimax value.

### Terminal states

Two candidates that predict the same outcome on **every** re-runnable commit
can never be separated, whatever you run. If all survivors are in one such
class the search stops:

* one member → `status = "identified"` (the fault is localised);
* several members → `status = "ambiguous"`, and those candidates are returned
  together in `ambiguous_candidates`.

When a permanent tie exists but a probe can still separate the *other*
candidates, the plan is `"planned"` and the tied class is reported in
`ambiguous_candidates` plus a note.

## Public API

```python
from regression_localizer import CommitGraph, FAIL, PASS, plan_next, apply

graph = CommitGraph.from_mapping({
    "a": [], "b": ["a"], "c": ["a"], "d": ["b", "c"], "e": ["d"],
})
plan = plan_next(graph, rerunnable=["a","b","c","d","e"],
                 observations=[("e", FAIL)])
plan.status            # "planned" | "identified" | "ambiguous" | "inconsistent"
plan.next_probe        # recommended commit to re-run (None otherwise)
plan.tied_probes       # commits that are equally good choices
plan.worst_case_runs   # remaining runs in the worst case under this probe
plan.candidates        # surviving hypotheses
plan.ambiguous_candidates  # candidates the testable set can never separate
plan.min_mismatches    # fewest records any hypothesis must explain wrongly
plan.blame_counts      # per-commit disagreement count
plan.notes, plan.describe()

# Feed the next result back in (a re-test of an already-recorded commit is OK):
next_plan = apply(graph, rerunnable, observations, "b", PASS)
```

* `observations` accepts either `{commit: outcome}` or a sequence of
  `(commit, outcome)` records. Repeated records for one commit are preserved and
  count individually.
* `CommitGraph.from_mapping({commit: [parents]})` builds the graph (at most 12
  commits). `validate()` rejects unknown parents, cycles, and more than 12
  commits. `ancestors(c)` / `descendants(c)` are reflexive closures.
* `FAIL`/`PASS` are the strings `"fail"`/`"pass"`.

### Command line

```bash
python -m regression_localizer input.json
python -m regression_localizer --apply b pass input.json
echo '{"commits":{"a":[],"b":["a"]},"rerunnable":["a","b"],"observations":[["b","fail"]]}' \
  | python -m regression_localizer
```

Input JSON: `{"commits": {...}, "rerunnable": [...], "observations": [...]}`
(`rerunnable` defaults to all commits; `observations` may also be an object).
Output is a JSON plan. Exit codes: `0` planned/identified, `2` inconsistent,
`3` ambiguous, `1` malformed input.

## Running the tests

```bash
python3 -m unittest discover -s tests -v
```

Python 3.11.6, standard library only, no network, no external dependencies.

## What is verified, and how

All expectations were obtained from actual execution; nothing here is asserted
from assumption alone.

* **`tests/reference.py`** re-derives the hypothesis space and the minimax depth
  by brute force straight from the definitions (independent of the planner's
  incremental `_split`/`_depth`).
* **`tests/test_differential.py`** compares the planner to that reference on
  hundreds of random graphs of up to five commits (including merge shapes),
  varied re-runnable subsets, and varied observation histories — asserting the
  same status, the same worst-case cost, the same tie set and the same chosen
  probe. This is the strongest check in the suite.
* **`tests/test_planner.py`** covers statuses (identified / planned / ambiguous /
  inconsistent), tie-breaking (smallest name, not graph order), continuation via
  `apply`, re-tests, mapping-vs-record input, and a simulation that drives the
  recommended strategy against the adversary and confirms it terminates within
  the advertised bound.
* **`tests/test_model.py`** pins the semantics: descendants fail, merge commits
  inherit both branches, per-record (not per-commit) flip budgeting, and
  equivalence classes.
* **`tests/test_graph.py`** covers ancestry, and validation of unknown parents,
  cycles and the 12-commit cap.
* **`tests/test_cli.py`** covers the JSON contract and every exit code.
* **`tests/test_differential.py::CapTests`** pins the 12-commit ceiling: twelve
  commits plan quickly (linear and merge shapes) and thirteen are rejected.

Verified limits: graphs up to 12 commits; the differential equivalence was
verified up to 5 commits (the reference is exponential). Degenerate shapes (a
root with ten parallel children and no merge) are the slowest observed case
(~3 s); ordinary merge graphs plan in well under a second.

## Known boundaries

* The one-inversion budget is exactly 1. If the records need more flips the tool
  reports `inconsistent` rather than guessing; two mutually contradictory
  records can still be consistent (one of them is the flip).
* `worst_case_runs` is the remaining count *including* the probe just
  recommended; it is `int` in `Plan`.
* Ambiguity that cannot be removed by any re-runnable commit is reported, never
  hidden: the tied candidates are listed together.

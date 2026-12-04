# plugin_guard — pre-load ownership verifier for restricted plugins

`plugin_guard` statically verifies a restricted-plugin *instruction map*
before the plugin is loaded. It never executes plugin code, never dereferences
a buffer, and its input format has no field able to carry a buffer address.

The question it answers: **does every reachable execution path keep the
handle/borrow discipline?** If yes the program is accepted; if no it is
rejected with the **shortest instruction-id path** to the failure and the
**first ownership rule** that path breaks.

## Instruction set

| op | payload | successors |
|----|---------|------------|
| `acquire` | `handle`, `slot` | 1 (`next`) |
| `move` | `handle`, `to` | 1 |
| `borrow` | `handle`, `slot` | 1 |
| `end_borrow` | `handle`, `slot` | 1 |
| `destroy` | `handle` | 1 |
| `jump` | – | 1 |
| `throw` | – | 1 (exception edge to an independent clean-up entry) |
| `branch` | optional `guard` (bool, documentary) | 2 (`next`) |
| `exit` | – | 0 |

Handles and slot indices are plain non-negative integers; slot indices must
be `< slot_count`. A program ends only at an `exit` instruction.

## Ownership model

* Every handle has **at most one owning slot** at any time. `acquire` claims a
  handle into a slot (refused if the handle already has an owner, or if the
  slot is occupied). `move` relocates owner+handle to another free slot.
  `destroy` clears the owning slot.
* `borrow` writes a **borrowed alias** of an owned handle into a free slot;
  any number of aliases may coexist (one per slot). `end_borrow` clears the
  alias at the given slot.
* While **any alias of a handle is live**, that handle's owner **cannot move
  or be destroyed**.
* `exit` is allowed only when every slot is free — i.e. all borrows ended and
  all handles destroyed (ownership settled).
* The slot count is fixed by the program; borrow aliases occupying slots means
  the abstract state space is finite, so loops that repeatedly acquire/borrow/
  release/destroy **converge** instead of unfolding forever.

## Control flow

* `branch` conditions are treated as **both possible** — the verifier always
  explores both successors, never assuming a guard value. The `guard` field is
  kept as documentation only.
* `jump` and back edges are ordinary edges; loops are handled by fixed-point
  iteration over `(instruction, state)` pairs.
* `throw` carries the *current* state into an independent clean-up entry: a
  borrow live when the exception fires is still live there.
* Because reachability is explored over all branches, a violation on **any**
  path rejects the program.

## Rule precedence (what gets reported)

For one instruction that could break several rules, the first listed is
reported:

* `acquire`: `acquire-handle-already-owned`, then `acquire-target-slot-occupied`
* `move`: `move-source-handle-not-owned`, then `move-forbidden-while-borrowed`,
  then `move-target-slot-occupied`
* `borrow`: `borrow-requires-owned-handle`, then `borrow-target-slot-occupied`
* `end_borrow`: `end-borrow-requires-live-borrow` (alias of that handle at that
  slot must exist)
* `destroy`: `destroy-requires-owned-handle`, then
  `destroy-forbidden-while-borrowed`
* `exit`: `exit-requires-all-borrows-and-ownership-settled`

## Input / output

Input JSON (closed schema; unknown keys anywhere are a format error):

```json
{
  "version": 1,
  "entry": 0,
  "slot_count": 2,
  "instructions": [
    {"id": 0, "op": "acquire", "handle": 7, "slot": 0, "next": [1]},
    {"id": 1, "op": "borrow",  "handle": 7, "slot": 1, "next": [2]},
    {"id": 2, "op": "end_borrow", "handle": 7, "slot": 1, "next": [3]},
    {"id": 3, "op": "destroy", "handle": 7, "next": [4]},
    {"id": 4, "op": "exit"}
  ]
}
```

A rejection prints the shortest failing path and rule, e.g.:
`rejected at path [0 -> 1 -> 2]: move-forbidden-while-borrowed (...)`

## Public API (`plugin_guard`)

| name | meaning |
|------|---------|
| `parse_program(document)` | validate a decoded JSON document → `Program`; raises `ProgramFormatError` |
| `load_program(path)` | read a JSON file and validate → `Program` |
| `analyze(program, *, max_states=500_000)` | ownership/borrow analysis → `Verdict`; raises `AnalysisLimitError` (fails closed) above budget |
| `analyze_source(document, *, max_states=...)` | parse + analyze in one step |
| `format_verdict(verdict)` | one-line human-readable verdict |
| `Acceptance` | `reachable_instructions` |
| `Rejection` | `path` (tuple of ids), `rule`, `violation` |
| `Violation` | `rule`, `instruction`, `message` |
| `ProgramFormatError` | schema violation |
| `AnalysisLimitError` | analysis budget exceeded (nothing is accepted) |
| `RULE_MESSAGES` | rule id → explanation |

Rule-id constants (`R_*` in `plugin_guard.analysis`) name each check.

## CLI

```bash
python3 -m plugin_guard path/to/program.json
python3 -m plugin_guard - < program.json          # read stdin
python3 -m plugin_guard program.json --max-states 100000
```

Exit status: `0` accepted, `1` rejected, `2` malformed input or analysis limit
exceeded (fails closed).

## Examples (`examples/`)

| file | verdict |
|------|---------|
| `accepted_loop.json` | accepted — loop acquiring/borrowing/releasing/destroying |
| `accepted_cleanup.json` | accepted — branch + `throw` exception edge into independent cleanup |
| `rejected_borrow_move.json` | rejected — `move-forbidden-while-borrowed` at `[0,1,2]` |
| `rejected_double_owner.json` | rejected — exit with handle still owned at `[0,3,4]` |

## Running the tests

```bash
python3 -m unittest discover -s tests -v
```

Test modules:

* `tests/test_model.py` — closed schema: accepted shapes and every rejection
  mode (unknown keys that could hide an address, non-integer/negative handles,
  out-of-range slots, bad successor counts, duplicate ids, dangling targets,
  no exit, malformed JSON).
* `tests/test_analysis.py` — each rule, precedence, accepted programs, branch
  both-ways, exception edges, independent cleanup entries, loops converging,
  shortest-path selection and lexicographic tie-breaking, analysis limit.
* `tests/test_interleaving.py` — multiple live handles, multiple borrows of one
  handle, interleaved borrow/move/destroy, state merge across branches,
  exception edge carrying a live borrow, slot-count saturation, and biased
  fuzzing.
* `tests/test_oracle.py` — differential check against an independent
  path-walking oracle on random small programs, plus loop-convergence counts.
* `tests/test_cli.py` — CLI exit codes, stdin input, `--max-states` fail-closed,
  example files.

## Verification scope and limits

* Verified **statically** over all reachable paths, with branch guards
  ignored (both outcomes explored). It does not and cannot prove anything about
  the runtime behaviour of plugin code beyond the instruction map's discipline.
* `slot_count` is fixed; handles are taken from the finite set named in the
  instructions, so the state space is finite. If a (pathological) program
  exceeds `max_states` the analyzer **refuses to accept** rather than guessing.
* Shortest-path output is measured in number of instructions from `entry`;
  equal-length failing paths are resolved by the lexicographically smallest id
  sequence. This is the shortest failing path **as discovered by breadth-first
  search over the reachable state graph**, which is what the tests assert.
* The differential oracle walks paths up to a depth/path cap; when it exceeds
  those caps the test skips that sample rather than asserting agreement, and
  that is recorded here honestly. Across the fixed fuzz seeds both accepted and
  rejected outcomes were observed.
* All tests run on synthetic data generated inside the test modules; no
  external services, credentials, or real targets are involved.

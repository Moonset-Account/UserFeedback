# stackplan — stack reservation analysis for cooperating embedded tasks

A pure-Python (3.11) analyzer that replays a **finite switching trace** against
a **static call description** and reports the maximum stack memory occupied at
any instant, together with the frames that contribute those bytes.

It models three kinds of calls that an embedded runtime treats differently:

| kind       | effect on the stack                                                     |
|------------|-------------------------------------------------------------------------|
| `normal`   | pushes a new frame; subject to an explicit **depth bound**              |
| `tail`     | **overwrites** the current top frame; depth is unchanged                |
| `callback` | named branches; **only one branch live at a time** (per task)           |

The hard part is task switching: when a task pauses, its live frames move to a
**retained (reservation) area** and stay alive while the scheduler runs another
task. The peak therefore has to count *both* the running stack and every
still-live paused stack. Resuming a task moves its frames back without
allocating or releasing anything, so a frame released after a resume is
released **exactly once**.

---

## Install / run

No third-party dependencies, no network, no install step. Run from the
repository root with Python 3.11:

```bash
python3 -m unittest discover -s tests -v     # full test suite
python3 -m stackplan --help                  # the CLI
```

## Quick start (library)

```python
from stackplan import analyze, make_description

program = make_description(
    {
        "main":     ("normal", 2000),
        "work":     ("normal", 1900),
        "spin":     ("tail",    700),
        "dispatch": ("callback", 300, ("fast", "slow")),
    },
    max_depth=6,          # explicit normal-recursion depth bound, per task
)

trace = """
spawn A
run A
enter main
enter work        # A now occupies 3900 B
pause A           # frames move to the retained area; 3900 B still live
spawn B
run B
enter main
enter work        # total 7800 B -- first instant above a 6000 B budget
pause B
resume A
return
return
pause A
resume B
return
return
pause B
exit A
exit B
"""

analysis = analyze(program, trace)
print(analysis.peak_bytes)                 # 7800
print(analysis.peak.seq, analysis.peak.event.describe())   # 9 enter work
print(analysis.peak_sources())
# ['A/retained: main@0[2000]', 'A/retained: work@1[1900]',
#  'B/run: main@0[2000]',      'B/run: work@1[1900]']

excess = analysis.first_excess(6000)       # first event above a budget
print(excess.seq, excess.total)            # 9 7800
```

## Quick start (CLI)

```bash
python3 -m stackplan --program examples/program.json \
                      --trace   examples/interleaved.txt \
                      --budget  6000
```

Output:

```
peak: 7800 bytes at event #9 (enter work)
  sources:
    A/retained: main@0[2000]
    A/retained: work@1[1900]
    B/run: main@0[2000]
    B/run: work@1[1900]
tasks:
  A: own_max=3900B depth_max=2 pushed=2 returned=2 tails=0 exited=True
  B: own_max=3900B depth_max=2 pushed=2 returned=2 tails=0 exited=True
budget 6000B: first excess at event #9 (enter work) with 7800B
```

Exit codes: `0` ok · `1` trace rejected (malformed or illegal event) · `2` bad
usage / unreadable input · `3` peak exceeds `--budget`. Add `--json` for a
machine-readable report (also includes `first_excess` when `--budget` is given).
`--trace -` reads the trace from stdin.

### Program file format

```json
{
  "max_depth": 6,
  "callback_scope": "exclusive",
  "calls": {
    "main":     {"kind": "normal",        "frame_size": 2000},
    "dispatch": {"kind": "callback",      "frame_size": 300,
                 "branches": ["fast", "slow"]},
    "spin":     {"kind": "tail",          "frame_size": 700}
  }
}
```

### Trace syntax

One event per line, or several separated by `;`. Text after `#` is a comment.
Traces can also be given to `analyze()` as a list of command strings, a list of
tuples (`("branch", "dispatch", "fast")`), or a list of pre-built `Event`
objects.

| event                 | meaning                                                        |
|-----------------------|----------------------------------------------------------------|
| `spawn TASK`          | task exists (once per task)                                    |
| `run TASK`            | TASK starts on an empty stack; scheduler must be idle          |
| `pause TASK`          | moving frames to the retained area; scheduler becomes idle     |
| `resume TASK`         | retained frames move back; TASK runs again                     |
| `exit TASK`           | TASK is done; it must hold no live frames                      |
| `enter CALL`          | normal call: push a frame                                      |
| `tail CALL`           | tail call: overwrite the top frame (depth unchanged)           |
| `branch CALL BR`      | select a callback branch and push it like a normal call        |
| `return`              | pop exactly one frame (the running task's)                     |
| `expect N`            | assert total occupied bytes equal `N` (or raise)               |

## Model details

* **Occupancy** is the sum of all live frame sizes over all tasks. A paused
  task's frames live in the *retained* area and still count. `pause`/`resume`
  never allocate or free bytes.
* **Depth bound** (`max_depth`, per task) counts every live frame of a task,
  including retained ones; pushing beyond it raises `FrameDepthOverflow`.
* **Tail calls** replace the top frame: same depth, the callee's frame size,
  and the overwritten call's single return obligation. One `return` releases the
  slot once — never twice — whether it happens before or after a pause/resume.
  A tail callee keeps any callback group the slot belonged to (conservative: the
  callback invocation has not returned, so another branch may not be entered).
* **Callbacks** are exclusive within a task: two *different* live branches of
  the same callback raise `CallbackBranchConflict`. Recursing into the *same*
  branch is normal recursion (allowed, depth-bounded) under the default
  `callback_scope="exclusive"`; `callback_scope="strict"` forbids even that.
  Exclusivity is per task, so two tasks may each be in the same callback.
* **Single-core scheduler**: `run`/`resume` while another task runs raises
  `ScheduleError`; `run` on a task with retained frames raises `TaskStateError`
  (use `resume`).
* **State errors**: stack operations without a running task, operations on
  unknown call sites, `return`/`tail` on an empty stack (`StackUnderflow`),
  branch on a non-callback, `enter` on a tail call, etc. all raise typed errors.
* **Peak** is the **first** checkpoint at maximum occupancy (ties go to the
  earliest event), so the report names exactly where the reservation is first
  driven to its maximum.

### Public API (from `stackplan`)

* `make_description(calls, max_depth=8, callback_scope="exclusive") -> Description`
* `Description(calls, max_depth=8, callback_scope="exclusive")`,
  `Description.site(name) -> CallSite`, `Description.group_of(label)`
* `CallSpec(name, kind, frame_size, branches=())`, `CallSite(...)`
* `analyze(description, trace) -> Analysis`
* `Analysis`: `peak_bytes`, `peak` (`Peak`), `peak_sources()`,
  `checkpoints`, `checkpoint(seq)`, `totals()`, `first_excess(budget)`,
  `task(name) -> TaskSummary`, `order`, `violations`, `to_dict()`, `report()`
* `Peak`: `seq`, `event`, `total`, `running_task`, `checkpoint`, `per_task`,
  `sources()`, `by_task()`
* `Checkpoint`: `seq`, `event`, `total`, `running_task`, `tasks`, `task(name)`,
  `sources()`, `bytes_of(name)`; `TaskCheckpoint`: `name`, `running`, `area`,
  `frames`, `size`
* `Frame`: `label`, `group`, `size`, `depth`, `origin`, `describe()`
* `TaskSummary`: `max_depth`, `max_own_bytes`, `max_running_bytes`,
  `max_retained_bytes`, `frames_pushed`, `frames_returned`,
  `tail_replacements`, `exited`, `leftovers`
* `parse_events(source) -> list[Event]`, `Event`
* Errors: `StackPlanError` and subclasses `InvalidDescriptionError`,
  `InvalidEventError`, `StackUnderflow`, `FrameDepthOverflow`,
  `TaskStateError`, `ScheduleError`, `CallbackBranchConflict`,
  `OccupancyAssertionError`
* Constants: `NORMAL`, `TAIL`, `CALLBACK`, `RUN_AREA`, `RETAINED_AREA`

## Verification scope (all local, synthetic data)

Tests live in `tests/test_*.py`; run them with
`python3 -m unittest discover -s tests -v`. They cover, with **hand-computed**
byte totals:

* description validation — kinds, sizes, branches, depth bound, reserved names;
* trace parsing — text / `;` / list / tuple forms, comments, arity and payload
  errors, integer handling;
* normal recursion with an explicit depth bound, and the bound enforced
  (`FrameDepthOverflow`) including across a pause/resume;
* tail calls — overwrite instead of push, depth unchanged, byte growth and
  shrink, overwrite on an empty stack, `enter`/`tail` kind mismatches;
* callbacks — one branch at a time, conflict on a second branch (also across
  pause/resume and after a tail overwrite of the branch frame), same-branch
  recursion under both scopes, per-task independence;
* scheduler legality — one running task, `run` vs `resume`, pause/exit/resume
  preconditions, unspawned tasks, double spawn;
* **the required interleaved scenario**: two tasks of 3900 B each fit a 6000 B
  budget *individually* (`test_interleaved.py`), but interleaved peak at 7800 B,
  and `first_excess(6000)` pinpoints event `#9 (enter work)` — the second
  `work` push — as the **first** instant of excess; every earlier checkpoint is
  asserted to be within budget;
* **single release after resume**: the same two tasks resume, return twice
  each, and exit; `frames_pushed == frames_returned` per task, totals return to
  zero, no violations; a return after resume pops only from the running area;
  a tail replacement on a resumed task is released exactly once;
* peak selection — first of equal maxima, per-task running vs retained maxima,
  retained bytes counted while another task runs;
* CLI — text and JSON output, budget pass/fail exit codes, stdin trace, and the
  usage / unreadable-input exit paths.

The suite asserts concrete numbers and events (e.g. `peak_bytes == 7800`,
`first_excess(...).seq == 9`, per-task push/return counts), so it fails if the
occupancy accounting, tail-overwrite rule, pause retention, or single-release
behaviour regresses. All tests use synthetic traces and call descriptions; no
real firmware, credentials, or network access is involved.

## Limitations

* The analyzer is a model, not a compiler: frame sizes come from the
  description, and alignment/padding is not inferred.
* A trace must be well-formed and finite; it is replayed forward once, with
  checkpoints after every event (linear in trace length).
* Callback branch frame sizes are one size per callback; per-branch sizes are
  not modeled.

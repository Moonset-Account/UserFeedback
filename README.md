# jobctl — virtual job-control layer

A pure-Python (3.11) model of Unix job control that explains **why a pipeline
job stalls on its controlling terminal and why it starts reading the keyboard
again after it is resumed**. It is a deterministic, text-in / JSON-out state
machine: no real processes, no real signals, no OS calls.

The model covers:

* a session, process parentage (ppid), process groups and one controlling
  terminal with a foreground process group;
* ordered, numbered events: `write`, `read`, `input`, `stop`, `continue`,
  `foreground`, `exit` (plus a terminal-flag toggle);
* the POSIX background-I/O rules:
  * a background **read** stops the whole group with `SIGTTIN`;
  * a reader that masks `SIGTTIN` (per process or via the group's
    `blocks_ttin`) instead gets `EIO`;
  * a read from an **orphaned** group also gets `EIO`;
  * a background **write** only stops the group with `SIGTTOU` when the
    terminal's `tostop` flag is on; a writer that masks `SIGTTOU` completes
    the write normally;
* the orphaned-process-group rule (a member's parent in another group of the
  same session keeps the group from being orphaned) and the `SIGHUP` then
  `SIGCONT` pair recorded, in that order, the moment a stopped group becomes
  orphaned;
* foreground transfer and resume as **two separate steps** (transferring a
  stopped group does not wake it);
* input bytes consumed only by a read that actually completes, with the
  still-unconsumed input reported after every event;
* a group leader that exits while another member of the same pipeline keeps
  the group alive (the gid is not recycled; the group keeps running).

## Public API

```python
from jobctl import Session, Event, replay, replay_document, SpecError

session = Session(spec)                  # build from a session document
observation = session.apply(event)       # apply one Event
observations = session.run(event_list)   # apply raw event mappings 1..N
observations = replay(document)          # full scenario document
observations = replay_document(mapping)  # same, mapping only
```

`Session.run` and `replay` return one observation dict per event, in order.
`Session.observe()` can be called at any time for the current snapshot.
`SpecError` (a `ValueError`) is raised for malformed documents or events.

### Session document

```json
{
  "session": 4100,
  "terminal": {"foreground": 10, "tostop": false},
  "groups": [{"gid": 10}, {"gid": 20, "blocks_ttin": [21]}],
  "processes": [
    {"pid": 10, "group": 10, "parent": 1},
    {"pid": 20, "group": 20, "parent": 10},
    {"pid": 21, "group": 20, "parent": 10, "blocks": ["SIGTTOU"]}
  ]
}
```

* `session` — optional session id.
* `terminal.foreground` — the foreground process group. If omitted, the first
  group with `"foreground": true` is used.
* `terminal.tostop` — background-write stop flag (default `false`).
* `terminal.partial_reads` — how a foreground read treats partial input
  (default `true`, cbreak-style): return what is available up to `count`.
  With `false` (canonical-style) a read completes only once the full `count`
  is buffered; otherwise it reports `blocked` and consumes nothing.
* `groups[].blocks_ttin` — members whose background reads return an error
  instead of stopping the group. This is a group-level shorthand for blocking
  `SIGTTIN` on those members; it applies to any `SIGTTIN` they are sent, so
  they also survive a group-wide stop started by another member's read.
* `processes[].parent` — ppid. A parent id may name a process the document
  does not describe; such a parent counts as *outside the session* and does
  not prevent the group from becoming orphaned.
* `processes[].session` — defaults to the document's `session`.
* `processes[].blocks` — signals this process masks. A masked stop signal is
  never delivered, so its default stop action does not happen.
* `processes[].state` — `running` (default) or `stopped`.

Events are numbered by position starting at 1. If an event carries a `seq`
field it must match that position. Supported events:

| type | fields | meaning |
| --- | --- | --- |
| `input` | `data` | bytes typed at the terminal, buffered for readers |
| `read` | `pid`, `count` | `pid` tries to read up to `count` bytes |
| `write` | `pid`, `data` | `pid` writes bytes to the terminal |
| `stop` | `gid` | stop the whole group (SIGTSTP) |
| `continue` | `gid` | resume the group with SIGCONT (the orphaned-while-stopped HUP is emitted when the group *becomes* orphaned) |
| `foreground` | `gid` | transfer the terminal's foreground group only |
| `exit` | `pid` | a process exits |
| `terminal_flag` | `flag`, `enabled` | currently only `tostop` |

### Observation document

Each event yields one JSON-friendly object:

```json
{
  "event": 3,
  "event_type": "read",
  "detail": {"pid": 21, "group": 20, "requested": 8,
             "consumed": "", "outcome": "stopped", "signal": "SIGTTIN"},
  "foreground_group": 10,
  "groups": {"10": {"state": "running", "foreground": true,
                    "orphaned": false, "members": {"10": "running"}},
             "20": {"state": "stopped", "foreground": false,
                    "orphaned": false,
                    "members": {"20": "stopped", "21": "stopped"}}},
  "processes": {"10": {"state": "running", "group": 10, "session": 4100,
                       "parent": 1}},
  "signals": [{"signal": "SIGTTIN", "pid": 20, "group": 20,
               "delivered": true, "reason": "stopped"}],
  "signal_history": [],
  "terminal": {"tostop": false, "unconsumed_input": "password\n",
               "unconsumed_length": 9}
}
```

`detail.outcome` for reads is one of `consumed`, `blocked` (foreground, nothing
typed — consumes nothing), `deferred` (the process was already stopped and was
not scheduled — consumes nothing), `empty` (zero-length request), `error`
(`EIO`, for a masked `SIGTTIN` or an orphaned group) or `stopped` (`SIGTTIN`).
For writes it is `written`, `deferred` or `stopped`. A write is never
half-emitted: `detail.bytes` is the length of the data if it was written.

Signals are recorded in `signals` for the event that caused them, in order,
and accumulate in `signal_history` across the whole session. A
`SIGTTIN`/`SIGTTOU` aimed at a process that masks it is recorded with
`"delivered": false, "reason": "blocked"`; the operation itself instead
completes (`written`) or fails (`error`/`EIO`). Stop signals aimed at an
already-stopped process are recorded with `"reason": "already_stopped"`.

### `state` values

* `running` — schedulable (including a process blocked in a foreground read
  that has consumed nothing).
* `stopped` — job-control stopped.
* `mixed` — a group in which only some live members are stopped (for example
  one member masks the stop signal). Individual members are always
  `running`/`stopped`/`exited`.
* `exited` — the process exited. A group is `exited` only when the last
  member exits; the group leader exiting alone leaves the group `running`
  (or `stopped`/`mixed`) and keeps its gid.

## Running

```sh
python3 -m jobctl examples/stalled_pipeline.json
python3 -m jobctl - < examples/stalled_pipeline.json
```

The CLI prints one JSON observation per line, exits `0`, and exits `2` with a
`jobctl: ...` message on stderr for malformed input or I/O errors.

## Tests

```sh
python3 -m unittest discover -s tests -v
```

Requires only the Python 3.11 standard library; no network, no dependencies.

## What is verified (by actual test execution)

`tests/test_jobctl.py`:

* foreground read consumption, blocked reads, partial availability, zero-length
  reads, canonical (`partial_reads: false`) full-count completion, foreground
  writes;
* background read stopping the entire group and leaving the foreground group
  and other groups untouched; consumed bytes stay at zero;
* `blocks_ttin` at group and process level, and orphaned-group `EIO` without a
  stop or signal;
* background write allowed without `tostop`; stopping the group with
  `SIGTTOU` when `tostop` is on; masked `SIGTTOU` completing the write;
  toggling `tostop` mid-session;
* foreground transfer and resume as separate steps, including a read that is
  deferred while the group is foreground but still stopped, then consumed
  after an explicit continue; a resume while still in the background stops the
  group again on the next read;
* parent-in-another-group keeps the group non-orphaned; parent in the same
  group, undescribed parent, or parent in another session does not;
* stopped-group-to-orphaned transition records `SIGHUP` then `SIGCONT` in
  order and only once, and resumes the members; running-group-to-orphaned
  records nothing;
* leader exit leaving the group alive (member states, `group_finished`
  false), group finishing only with its last member, and a surviving reader
  still stopping/erroring correctly;
* event numbering, validation of specs/events, JSON serialisability;
* interleaving: a stopped job does not freeze the foreground or other jobs,
  deferred writes from stopped groups, blocked SIGTSTP, signal history.

`tests/test_replay.py` verifies the replay driver and CLI (file and stdin
input, one JSON object per line, exit codes, duplicate-key and malformed-input
rejection).

`tests/test_scenario.py` replays `examples/stalled_pipeline.json` end to end
and asserts the "why did it stop / why does it read again" narrative, including
the unconsumed-input bookkeeping.

`tests/test_randomised.py` drives 200 seeded random sessions (up to 25 events
each) through the model and asserts structural invariants on every observation
(group/member state consistency, input never going negative).

## Deliberate modelling choices

* A foreground read returns whatever is available up to `count` (cbreak-style)
  by default, so a read can complete with fewer bytes than requested. If
  nothing is buffered it reports `blocked` and consumes nothing. Setting
  `partial_reads: false` switches to canonical-style full-count completion.
  Either way, input bytes are consumed only by a read that completes.
* A stop signal aimed at an orphaned group is still delivered (and recorded),
  because the scenario language lets you send one explicitly; the model does
  not silently reinterpret explicit `stop` events.
* The `SIGHUP`/`SIGCONT` pair is recorded exactly at the orphan *transition*,
  and only if a member is stopped at that moment, matching POSIX. A group that
  was already orphaned and is stopped or resumed later gets no hangup;
  `hung_up_announced` prevents duplicates.
* A group whose members are only partly stopped is reported as `mixed`; a
  background read stops every member that does not mask `SIGTTIN`.

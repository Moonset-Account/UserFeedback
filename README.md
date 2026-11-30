# preservation-deadline

A small, dependency-free Python library that decides **when an evidentiary item
may lawfully be transferred**, given

* a forest of items (originals and copies) whose copies form a **lineage**,
* a set of institutional **instructions** ("directives") — preserve, extend,
  release — each interpreted on its issuer's own **working calendar** and
  **timezone**,
* the times those instructions actually **took effect** and were **received**
  (issuance order and receipt order may differ, and are kept separate),
* and an **observation instant** at which the question is asked.

For any item it returns the earliest instant the item can be transferred, plus
**every still-valid instruction that blocks a determination**. Every answer is a
pure function of the recorded facts, so a question asked today and re-asked from
a historical cut of the record must agree — that property is checked in the
tests and the property tools.

This is a decision-support library only. It records and reasons about *supplied*
facts; it does not contact any system, fetch anything, or assert what any real
institution's rules are. All calendar data is caller-provided.

---

## Requirements

* Python 3.11 (developed and tested on 3.11.6)
* Standard library only (`zoneinfo`, `datetime`, `json`). No third-party
  packages, no installation step beyond being in the repository root.

## Running

From the repository root:

```bash
# unit / integration tests
python3 -m unittest discover -s tests -v

# property checks (synthetic randomized scenarios; exit 0 = clean)
python3 tools/property_timeline.py
python3 tools/property_recompute.py

# command-line use
python3 -m preservation.cli examples/case.json --at 2026-02-15T00:00:00Z --explain
python3 -m preservation.cli examples/case.json --at 2026-02-15T00:00:00Z --item copy --verify
python3 -m preservation.cli examples/case.json --item copy --timeline
```

## Public API

All names below are importable from the top-level `preservation` package.

### Data (facts you supply)

| Name | Purpose |
| --- | --- |
| `Institution(institution_id, tz, calendar, label="")` | A party that issues notices on its own clock/calendar. `tz` is an IANA name. |
| `Calendar(calendar_id, weekend=..., holidays=..., makeup_workdays=..., extra_closures=...)` | Working-day calendar. Precedence: `holidays`/`extra_closures` (closed) beat `makeup_workdays` (open on a weekend), which beats `weekend`. |
| `Document(item_id, institution, copied_from=None, copy_established_at=None, label="")` | An item. `copied_from` + `copy_established_at` make it a copy. |
| `Directive(...)` | An instruction. See fields below. |
| `Corpus(documents, institutions, directives)` | Validated container of all facts. |
| `Corpus.from_records(...)` / `load_corpus_document(json)` / `load_corpus_file(path)` | Build a corpus from dicts or JSON. |

`Directive` fields:

| Field | Meaning |
| --- | --- |
| `directive_id` | Unique id. |
| `kind` | `"preserve"`, `"extend"` (renewal) or `"release"` (suspension). |
| `source_item` | The item the notice is written on. |
| `accessor` | `None` = written on the item itself. An item id = an override that binds **only that copy**. |
| `target` | For `extend`/`release`: the directive acted upon. |
| `effective_at` | When it legally takes effect. An aware instant **or** a bare civil `date`/`"YYYY-MM-DD"` interpreted as `00:00` in the issuer's zone. |
| `received_at` | When the accessor actually received it (any zone). Gates when the notice becomes *actionable*. |
| `expiry_at` | When the notice itself lapses (any zone). |
| `hold_through` | A civil date (issuer zone) — the item may not move before the first working day after it. |
| `hold_until` | An absolute aware instant ceiling. |
| `issuer` | Optional; defaults to `source_item`'s institution. |
| `issued_index` | Position in the issuer's series (reported, not used to override receipt). |

### Engine (answers)

| Name | Purpose |
| --- | --- |
| `Engine(corpus, ignore_receipt=False, observation=None)` | Build once per corpus. |
| `engine.verdict(item_id, at=None, verify_recomputable=False) -> Verdict` | Full answer for one item. |
| `engine.verdicts(at=None) -> dict[str, Verdict]` | Every item at one instant. |
| `engine.timeline(item_id, start=None, end=None) -> list[Verdict]` | The answer at each instant it can change. |
| `engine.obstructions(item_id, at=None)` | The blocking directives only. |
| `engine.earliest_transfer(item_id, at=None)` | Just the earliest instant (`None` if undetermined). |
| `engine.assert_recomputable(item_id, at=None) -> bool` | Replay from the past and require an identical verdict; raises `EvaluationError` on mismatch. |
| `cut_corpus(corpus, cutoff)` | The sub-corpus of facts actionable by `cutoff` (used by replay). |
| `availability(corpus, directive)` | The instant a directive becomes actionable. |

### Verdict

`Verdict` carries `status`, `earliest_transfer`, `obstructions`, `releases`,
`basis`, `undetermined_reasons`, and `to_dict()` / `explain()`. Statuses:

* `clear` — no hold in force; transferable at the observation instant.
* `preserved` — held; `earliest_transfer` is the latest finite horizon.
* `undetermined` — a live hold is open-ended, so **no** earliest instant can be
  certified. `undetermined_reasons` says which directive and why.

---

## The model

### Two clocks per notice

Each directive has an **effective** instant and a **received** instant. An
accessor cannot act on paper it does not hold, so a notice becomes *actionable*
at `max(effective, received_at)` (a missing `received_at` means "no delay
evidence" and yields the effective instant). This is why an order that took
effect in the issuer's world can still be delayed for the recipient.

### Binding: lineage and overrides

For item *I* at time *T*, the directives that reach *I* are:

* **own** — written on *I*;
* **override** — written on an ancestor but with `accessor == I` (the "revision
  that overrides this copy");
* **inherited** — the **snapshot** of the parent's stack taken at the instant *I*
  was established. A later revision of the original does **not** propagate to an
  existing copy; it reaches a copy only if explicitly designated to override
  that copy.

Directives inside an inherited snapshot still evolve by their own dates (a hold
runs out; a release lapses) — that is intrinsic to the directive, not a new
revision from the original.

### Effect: release cascades

A directive is *in force* at *T* when *T* is inside its window and no
same-stack release targeting it is itself in force. Release-vs-release is
recursive: a release of a release re-holds the item, and **when that higher
release lapses, the suspension it had lifted comes back**
(题面: 解除指令失效会使上一级暂停恢复). A release can stop having effect by
lapsing (`expiry_at`), by being released in turn, or by never being received.

### Earliest transfer instant

A `preserve` obstructs until its **horizon**:

* `hold_until` — the instant as given;
* `hold_through` — the first instant of the **first working day strictly after**
  that date, in the issuer's zone and calendar. A weekend/holiday/closure pushes
  it later; a declared **temporary working day** (makeup) pulls it earlier;
* otherwise open-ended.

A live `extend` renews the hold: the most recently effective live extend's
horizon applies (never *earlier* than the base — an open-ended side stays
open-ended). The item's earliest transfer is the **latest** horizon among live
holds; if any is open-ended the verdict is `undetermined`.

### Cross-timezone bounds, DST and recomputation

A civil `hold_through` date is resolved through the issuer's IANA zone **at
evaluation time**, never cached as a numeric offset. So a bound on a date before
and after a DST switch maps to different UTC instants, and the same date
re-evaluated months later always yields the same instant.

### Historical replay

`assert_recomputable` builds a corpus from only the facts *actionable* by the
observation instant and recomputes. The cut is a fixpoint: removing a directive
can orphan another that targets it, and both are dropped, so the replay corpus
stays internally consistent. A verdict and its replay must agree on status and
earliest-transfer instant.

---

## Worked example

`examples/case.json`: a Berlin original `orig` and a Shanghai copy `copy`.

* `BE-001` holds `orig` through 2026-02-27 (Berlin).
* `CN-EXT-9`, issued by the Shanghai office and **addressed to `copy`**, renews
  `BE-001` through 2026-03-20, but is **received late** (2026-02-02).
* `BE-REL-2` releases `BE-001` from 2026-02-10 **until 2026-03-05**, when it
  lapses.

At 2026-02-15:

* `orig` is **clear** — the release `BE-REL-2` (received on time) suspends
  `BE-001`.
* `copy` is **preserved** until `2026-03-22T16:00Z`. Its inherited snapshot was
  frozen when the copy was established (2026-01-12), *before* the release
  existed, so the original's later release never reaches it. What governs it is
  `BE-001` renewed by the late `CN-EXT-9` override; `BE-001`'s Shanghai
  `hold_through 2026-03-20` (a Friday) resolves past the weekend to Monday
  23 Mar 00:00 +08:00 = 22 Mar 16:00Z.

Note the two independence properties this case shows: `orig` never sees
`CN-EXT-9` (that revision was designated for `copy` only), and `copy` never
sees `BE-REL-2` (it post-dates the copy's frozen snapshot).

---

## What the tests verify

`tests/` (run with `python3 -m unittest discover -s tests -v`) covers, with
synthetic data only:

* **Normal path** — a single hold, a renewal, a clean release.
* **Lineage** — snapshot frozen at copy establishment; later original revisions
  do not propagate; siblings snapshot independently; overrides bind only the
  designated copy; three-level chains.
* **Release cascade** — lapse restores suspension; release-of-release;
  late receipt makes a release ineffective; three-deep alternating cascade;
  a renewal cannot shorten an open-ended hold.
* **Timezone / calendar** — the same civil date means different instants across
  zones; DST-before/after bounds; a bound recomputed later is unchanged;
  weekend/holiday/closure shift later; a makeup working day shifts earlier;
  `hold_until` is absolute; two jurisdictions' horizons combine to the latest.
* **Ordering / interleaving** — a later-issued notice arriving first; a hold
  arriving after a release; issuance index reported independently of receipt;
  a combined "date bound + weekend makeup + late receipt" case; replay matches.
* **Validation** — unknown timezone, naive timestamps, bad kind,
  release without target / with bounds, expiry before effectiveness, unknown
  parent, lineage cycle, copy before parent, override on a non-copy, target
  cycle, unknown item.
* **End-to-end** — JSON load, timeline monotonicity, per-point replay,
  recompute flag, open-ended vs expiry-bounded holds, and the cut-corpus
  fixpoint regression.

`tools/property_timeline.py` and `tools/property_recompute.py` go further with
randomized scenarios (mixed zones, calendars, holds, renewals, releases,
expiries, receipts, copies and overrides), checking `timeline` against dense
sampling and checking that every verdict replays identically from its own past.
Both currently report **0** discrepancies.

## Non-goals

* No real institutional rules, holidays, or notice formats are assumed.
* No I/O beyond reading a JSON case file in the CLI.
* Not legal advice; the calendar and directive data are whatever the caller
  supplies.

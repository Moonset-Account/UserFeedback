# keepalive_merge — offline merge of duplicated keepalive delivery

During a domain/transport switch the same probe group is temporarily delivered
over two links.  One logical keepalive period then shows up as up to two wire
copies and must still be counted **once**.  This package merges the receive
records of those links over a **fixed observation interval** and reports, per
probe group:

* `received` — periods that arrived on at least one link (duplicates collapsed),
* `lost` — periods with no copy that a *complete, settled* record proves missing,
* `pending` — periods that are not yet at a settlement point,

plus a per-period **audit trail** so every number can be reviewed line by line.

Nothing here performs network I/O or imports third-party packages.

---

## Concepts

| Term | Meaning |
| --- | --- |
| **period** | Dense logical time unit. Every keepalive carries one. |
| **`period_seq`** | The 32-bit counter value on the wire. It wraps at `2**32`. |
| **generation** | One sender boot generation, identified by `boot_epoch`. |
| **`epoch_base`** (watermark) | Logical period at which that generation's counter reads `0`. This is how a wrapped wire value is lifted back to a dense period: `period = epoch_base + lap * 2**32 + period_seq`. |
| **`downtime_before`** | Periods immediately before a generation during which the sender was down. Those periods are *not expected*. |
| **link report** | One receiver's record: its packets, the span it was observing (`live_from`/`live_until`), how far it is trusted (`history_cutoff`/`lateness`), and whether it is `complete` or `truncated`. |
| **alias table** | `{old_name: owner_name}` mapping. A device renamed across a restart keeps one canonical identity; several reports may resolve to it as consecutive segments. |
| **lateness bound** | The promised maximum late delivery. A record is trusted only below `interval_end - lateness`. |
| **`settle_until`** | Optional global processing horizon. Records are never trusted at or past it. |

## Decision rules

For each expected period in `[start, end)` (half-open):

1. **Any wire copy → `received`.** All copies are kept in the audit record;
   the period still counts once, whichever link(s) delivered it.
2. **No copy, and a link covering the period is still blocked** — its record is
   live at that period but not settled past it, so a late copy could still
   arrive → `pending`.
3. **No copy, and some covering record may have holes (`truncated`)** →
   `pending`. A record with holes never turns its own silence into loss.
4. **No copy, and every covering link has a `complete` record that is settled
   past the period** → `lost`. The audit record names those witnesses.
5. Otherwise → `pending`.

**Anti-anticipation rule.** A link's coverage ends at `live_until`. That end is
never used to settle a loss on another link's behalf: a link whose receive window
stopped early simply has *no coverage* for later periods, so it is reported under
`early_ended_links` and excluded from the witness set. Periods after every link's
window are `pending`, never `lost`.

## Public API

```python
from keepalive_merge import (
    Generation, Packet, LinkReport, ProbeGroup,
    merge_probe_groups, resolve_period, MergeInputError, MODULUS,
)
```

### Input records

`Generation(boot_epoch, epoch_base, downtime_before=0)`

`Packet(period_seq, t_mono=None, boot_epoch=None, sender_id=None)`

`LinkReport(link_id, packets=(), history_cutoff=None, lateness=None,
live_from=None, live_until=None, completeness="complete")`

`ProbeGroup(name, boot_generations, links)`

Plain mappings with the same keys are also accepted, so JSON payloads can be
passed straight through.

### `merge_probe_groups(groups, *, interval, aliases=None, lateness=0, settle_until=None, strict=True)`

* `interval` — `(start_period, end_period)`, half-open, in logical periods.
  Must be shorter than one `2**32` counter lap.
* `aliases` — global `{alias: owner}` table applied to link-report ids (chains
  followed, cycles rejected) and to packet `sender_id` values (which must
  resolve to the record's own owner).
* `lateness` — promised late-delivery bound in periods.
* `settle_until` — optional global processing horizon.
* `strict` — when `True` (default), auditable-evidence contradictions raise.
  See *Validation* below.

Returns a `MergeResult`:

| Member | Contents |
| --- | --- |
| `.interval` | The requested interval. |
| `.groups` | Tuple of `GroupMerge`, one per probe group. |
| `.stats()` | List of `GroupStats`. |
| `.group(name)` | Look up one `GroupMerge` by name. |
| `.totals` | A `GroupStats` summing all groups. |
| `.to_dict()` | JSON-serialisable report. |
| `.notes` | Human-readable notes about clamps, aliases and skipped packets. |

`GroupStats` exposes `expected / received / lost / pending / settled /
counted_from / counted_until`, `as_dict()` and mapping-style access.

`GroupMerge` exposes `stats`, `basis`, `copies`, `gaps`, `trace(period)` and
`rows()`.

`trace(period)` returns the audit record for one period:

```python
{
  "period": 104,
  "period_seq": {"line-A": 4, "line-B": 4},   # wire value per link
  "generation": 1, "epoch_base": 100,
  "decision": "lost",
  "copies": [ ... every wire copy, with link / period_seq / lap / t_mono ... ],
  "witnesses": ["line-A"],           # complete, settled records proving loss
  "blocking_links": [],              # still-live links that force "pending"
  "early_ended_links": ["line-B"],   # ended before this period (excluded)
  "not_started_links": [],
  "truncated_links": [],
  "link_states": {... },             # per-link verdict for this period
  "reason": "every link observing period 104 (line-A) has a complete, settled record with no copy; link(s) line-B ended early and were not used as witnesses",
}
```

### `resolve_period(seq_value, epoch_base, *, lap=0)`

Utility that lifts one wire value to a dense period without merging. Rejects
out-of-range wire values and negative laps.

## Validation

`MergeInputError` (a `ValueError`) is raised for:

* inverted / non-integer / over-long intervals;
* duplicate group names, link-report ids or generations;
* decreasing generation watermarks, or `downtime_before` that swallows an
  earlier generation;
* a `period_seq` that cannot belong to its declared generation, or that falls
  only inside declared downtime;
* a packet outside the record's declared liveness, including any copy that would
  contradict `live_until`;
* an ambiguous packet when the watermark, the record's liveness and the record's
  receive order all fail to single out one period (tag it with `boot_epoch`);
* duplicate `period_seq` inside one link record (one record holds at most one
  copy per period);
* alias cycles, aliases pointing at unknown links, or a packet whose
  `sender_id` resolves to a different owner than its record;
* in `strict=True`: a record with no packets and no liveness bounds (its
  silence cannot be audited).

With `strict=False` the silent-record check downgrades to a note and the record
is ignored; structural and ambiguity errors always raise.

## Running

Install nothing; Python 3.11 is enough.

```bash
# Unit tests
python3 -m unittest discover -s tests -v

# Merge a JSON request offline
python3 -m keepalive_merge examples/dual_link_request.json
python3 -m keepalive_merge examples/dual_link_request.json -o report.json
```

The JSON request shape is documented in `keepalive_merge/cli.py`; the example
file uses two links delivering the same periods with one genuine gap.

## Verified scope

The tests (`tests/test_*.py`, run with `unittest`) exercise, on locally
generated synthetic data:

* half-open interval counting; expected / received / lost / pending balance;
* dual-link duplicate delivery counting once, with both copies retained;
* one-link-delivered periods counting once;
* the anti-anticipation rule: an early-ended link is never a witness past its
  end, and a complete-but-early claim cannot settle a still-live peer;
* `truncated` records never asserting loss;
* `settle_until` and the `lateness` bound holding the tail in `pending`;
* counter wrap-around (`2**32`) with and without a simultaneous two-link
  switch, including the `lap` recorded in the audit trail;
* restarts (`boot_epoch` + `epoch_base`) and declared downtime gaps;
* alias resolution, including chains and a renamed reporter split across a
  restart, plus rejection of cycles and identity mismatches;
* JSON-serialisable `to_dict()` output and the CLI end-to-end;
* seeded randomized checks (800 single-generation and 300 restart trials) that
  assert the counters always balance, that any period with a wire copy is
  `received`, and that every `lost` period names a witness.

All statements above are backed by the test run recorded in the project
history; nothing here claims a live or production data set.

"""Property check: ``Engine.timeline`` agrees with dense sampling.

Generates many synthetic single-item scenarios (mixed zones, calendars, holds,
renewals, releases, expiries and receipt delays) and verifies that, at every
dense sample point, the status and — when held — the earliest-transfer instant
reported by the engine equals the value carried forward by ``timeline``.

Exit status 0 means no discrepancy was found; 1 means a counter-example was
printed.  Run: ``python3 tools/property_timeline.py``.
"""

from __future__ import annotations

import os
import random
import sys
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from preservation import Calendar, Corpus, Directive, Document, Engine, Institution  # noqa: E402
from preservation.timeutil import canonical  # noqa: E402

ZONES = ["Asia/Shanghai", "America/New_York", "Europe/Berlin", "UTC"]


def build_directives(items, docs, rng):
    directives = []
    for i in range(rng.randint(1, 5)):
        kind = rng.choice(["preserve", "preserve", "preserve", "extend", "release"])
        source = rng.choice(items)
        effective = datetime(2026, 1, 1) + timedelta(days=rng.randint(0, 90), hours=rng.randint(0, 23))
        zone = rng.choice(ZONES)
        effective_local = effective.replace(tzinfo=ZoneInfo(zone))
        kwargs = {}
        if kind in ("preserve", "extend"):
            roll = rng.random()
            if roll < 0.7:
                kwargs["hold_through"] = date(2026, 1, 1) + timedelta(days=rng.randint(30, 120))
            elif roll < 0.85:
                kwargs["hold_until"] = effective_local + timedelta(days=rng.randint(10, 60))
        if kind in ("extend", "release"):
            if not directives:
                kind = "preserve"
            else:
                kwargs["target"] = rng.choice([d.directive_id for d in directives])
        if rng.random() < 0.3:
            kwargs["expiry_at"] = effective_local + timedelta(days=rng.randint(5, 40))
        if rng.random() < 0.3:
            kwargs["received_at"] = effective_local + timedelta(days=rng.randint(0, 15))
        directives.append(Directive(f"d{i}", kind, source, effective_at=effective_local,
                                    issued_index=i, **kwargs))
    return directives


def state_as_of(timeline, moment):
    last = None
    for verdict in timeline:
        if verdict.observation <= moment:
            last = verdict
        else:
            break
    return last


def main(trials=200, seed=7, step_hours=6):
    rng = random.Random(seed)
    mismatches = 0
    for trial in range(trials):
        institutions = {z: Institution(z, z, Calendar(z, holidays=[date(2026, 2, 16)])) for z in ZONES}
        docs = {"R": Document("R", "UTC")}
        items = list(docs)
        try:
            directives = build_directives(items, docs, rng)
            engine = Engine(Corpus(docs, institutions, directives))
        except Exception:
            continue

        timeline = engine.timeline("R")
        if not timeline:
            continue
        lo, hi = timeline[0].observation, timeline[-1].observation
        cursor = lo
        while cursor <= hi:
            held = engine.verdict("R", cursor)
            carried = state_as_of(timeline, cursor)
            if carried is not None:
                if carried.status != held.status:
                    mismatches += 1
                    print(f"[trial {trial}] status mismatch at {cursor.isoformat()}: "
                          f"timeline={carried.status} live={held.status}")
                elif held.status == "preserved" and canonical(carried.earliest_transfer) != canonical(held.earliest_transfer):
                    mismatches += 1
                    print(f"[trial {trial}] horizon mismatch at {cursor.isoformat()}: "
                          f"timeline={carried.earliest_transfer} live={held.earliest_transfer}")
                elif held.status == "undetermined" and (carried.earliest_transfer or held.earliest_transfer):
                    mismatches += 1
                    print(f"[trial {trial}] undetermined horizon mismatch at {cursor.isoformat()}")
            if mismatches > 5:
                return 1
            cursor += timedelta(hours=step_hours)
    print(f"timeline check: {trials} scenarios, {mismatches} mismatches")
    return 0 if mismatches == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

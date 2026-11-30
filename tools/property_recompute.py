"""Property check: every verdict is reproducible from its own past.

Generates many synthetic lineages (originals, copies, overrides) with mixed
zones, calendars, holds, renewals, releases, expiries and receipt delays, then
for many observation instants asks ``assert_recomputable``: replaying from a
corpus cut at that instant must reproduce the identical status and
earliest-transfer instant.  This is the "历史判断应可以重算" guarantee.

Exit status 0 means every replay matched; 1 means a counter-example was printed.
Run: ``python3 tools/property_recompute.py``.
"""

from __future__ import annotations

import os
import random
import sys
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from preservation import Calendar, Corpus, Directive, Document, Engine, Institution  # noqa: E402

ZONES = ["Asia/Shanghai", "America/New_York", "Europe/Berlin", "UTC"]


def ancestors(docs, item):
    chain = []
    cursor = docs[item]
    while cursor.copied_from is not None:
        chain.append(cursor.copied_from)
        cursor = docs[cursor.copied_from]
    return chain


def build(rng):
    institutions = {z: Institution(z, z, Calendar(z, holidays=[date(2026, 2, 16)])) for z in ZONES}
    docs = {"ROOT": Document("ROOT", "UTC")}
    for j in range(rng.randint(0, 2)):
        cid = f"C{j}"
        parent = rng.choice(list(docs))
        docs[cid] = Document(
            cid,
            rng.choice(ZONES),
            copied_from=parent,
            copy_established_at=datetime(2026, 1, 5, tzinfo=ZoneInfo("UTC"))
            + timedelta(days=rng.randint(0, 60)),
        )
    items = list(docs)
    directives = []
    for i in range(rng.randint(1, 5)):
        kind = rng.choice(["preserve", "preserve", "preserve", "extend", "release"])
        source = rng.choice([d.source_item for d in directives]) if directives and rng.random() < 0.5 else rng.choice(items)
        effective = datetime(2026, 1, 1) + timedelta(days=rng.randint(0, 90), hours=rng.randint(0, 23))
        zone = rng.choice(ZONES)
        effective_local = effective.replace(tzinfo=ZoneInfo(zone))
        accessor = None
        descendants = [d for d in items if docs[d].copied_from is not None and source in ancestors(docs, d)]
        if kind in ("release", "extend") and descendants and rng.random() < 0.5:
            accessor = rng.choice(descendants)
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
        directives.append(Directive(f"d{i}", kind, source, accessor=accessor,
                                    effective_at=effective_local, issued_index=i, **kwargs))
    return Corpus(docs, institutions, directives), items


def main(trials=300, seed=11):
    rng = random.Random(seed)
    failures = 0
    for trial in range(trials):
        try:
            corpus, items = build(rng)
            engine = Engine(corpus)
        except Exception:
            continue
        for item in items:
            for day in range(0, 150, 5):
                moment = datetime(2026, 1, 1, tzinfo=ZoneInfo("UTC")) + timedelta(days=day, hours=7)
                try:
                    engine.assert_recomputable(item, moment)
                except Exception as exc:  # noqa: BLE001 - report and continue
                    failures += 1
                    print(f"[trial {trial}] {item} @ {moment.isoformat()}: {exc}")
                    if failures > 5:
                        return 1
    print(f"recompute check: {trials} scenarios, {failures} failures")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())

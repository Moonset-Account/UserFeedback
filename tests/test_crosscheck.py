"""Randomised cross-check: the matching engine against exhaustive search.

Every generated manifest is small enough to enumerate all injective
receipt->page maps, so possible pages, forced relations and feasibility
are compared to ground truth rather than to the implementation itself.
"""

from __future__ import annotations

import itertools
import random
import unittest

from _helpers import ROOT, brute_force_pairings, manifest

from receipt_archive import build_archive
from receipt_archive.patterns import candidate_positions
from receipt_archive.solver import analyse, windows_overlap

MARKS = ["X", "Y", "Z"]


def _local(day: int, hour: int) -> str:
    """Local stamp, rolling whole days so 23:00 + 2h becomes 01:00 next day."""

    from datetime import datetime, timedelta

    stamp = datetime(2026, 11, 30, 0, 0) + timedelta(days=day - 30, hours=hour)
    return stamp.strftime("%Y-%m-%d %H:%M")


def random_manifest(rng: random.Random) -> dict:
    book_count = rng.choice([1, 1, 2])
    books = []
    for b in range(book_count):
        pages = []
        for index in range(rng.randint(1, 3)):
            marks = [rng.choice(MARKS) for _ in range(rng.randint(1, 3))]
            entry = {"ref": str(index + 1), "marks": marks}
            if rng.random() < 0.3:
                day = 30
                start_h = rng.randint(0, 22)
                entry["available"] = [
                    {
                        "locale": "Asia/Shanghai",
                        "start": _local(day, start_h),
                        "end": _local(day, start_h + 1),
                    }
                ]
            pages.append(entry)
        books.append(
            {
                "id": chr(ord("A") + b),
                "page_order": [p["ref"] for p in pages],
                "pages": pages,
                "default_locale": "Asia/Shanghai",
            }
        )

    receipts = []
    for r in range(rng.randint(1, 4)):
        pattern = [rng.choice(MARKS) for _ in range(rng.randint(1, 2))]
        start_h = rng.randint(0, 21)
        entry = {
            "id": f"R{r + 1}",
            "pattern": pattern,
            "window": {
                "locale": "Asia/Shanghai",
                "start": _local(30, start_h),
                "end": _local(30, start_h + rng.randint(1, 3)),
            },
        }
        if rng.random() < 0.4:
            entry["book"] = books[rng.randrange(len(books))]["id"]
        receipts.append(entry)

    data = {"books": books, "receipts": receipts}
    if rng.random() < 0.4:
        all_refs = [(b["id"], p["ref"]) for b in books for p in b["pages"]]
        picks = rng.sample(all_refs, k=rng.randint(1, min(2, len(all_refs))))
        data["voided_pages"] = [{"book": b, "ref": r} for b, r in picks]
    return data


class RandomisedCrossCheck(unittest.TestCase):
    def test_engine_matches_exhaustive_search(self):
        rng = random.Random(20261130)
        checked = 0
        feasible_seen = 0
        infeasible_seen = 0
        for _ in range(300):
            data = random_manifest(rng)
            archive = build_archive(data)
            report = analyse(archive)
            allowed, pairings = brute_force_pairings(data)

            self.assertEqual(
                report.feasible,
                bool(pairings),
                msg=f"feasibility mismatch for {data}",
            )
            if not pairings:
                self.assertFalse(report.feasible)
                self.assertTrue(report.conflicts)
                # The named receipts must genuinely be short of pages.
                for conflict in report.conflicts:
                    self.assertLess(len(conflict.available_pages), len(conflict.receipts))

            if pairings:
                feasible_seen += 1
                for rid in allowed:
                    witnessed = {p[rid] for p in pairings}
                    self.assertEqual(
                        set(report.feasible_pages[rid]),
                        witnessed,
                        msg=f"possible pages mismatch for {rid} in {data}",
                    )
                    if len(witnessed) == 1:
                        self.assertEqual(report.forced_relations()[rid], _flat(next(iter(witnessed))))
                    else:
                        self.assertNotIn(rid, report.forced)
            else:
                infeasible_seen += 1
            checked += 1

        self.assertEqual(checked, 300)
        # The generator must exercise both branches for this to mean much.
        self.assertGreater(feasible_seen, 20)
        self.assertGreater(infeasible_seen, 5)

    def test_enumeration_matches_exhaustive_search(self):
        rng = random.Random(7)
        compared = 0
        for _ in range(120):
            data = random_manifest(rng)
            archive = build_archive(data)
            report = analyse(archive, include_pairings=True)
            _, pairings = brute_force_pairings(data)
            if not pairings:
                continue
            got = {tuple(sorted(p.items())) for p in report.pairings}
            want = {tuple(sorted(p.items())) for p in pairings}
            self.assertEqual(got, want, msg=f"pairing mismatch for {data}")
            compared += 1
        self.assertGreater(compared, 10)


def _flat(key):
    return f"{key[0]}:{key[1]}"


if __name__ == "__main__":
    unittest.main()

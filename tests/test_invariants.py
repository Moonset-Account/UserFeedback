"""Seeded randomized invariant checks.

These do not assert specific counts; they assert properties that must hold for
*every* input: the counters balance, dedup never double-counts a period, and a
period is only ever lost when a complete settled record witnessed it.
"""

from __future__ import annotations

import random
import unittest

from _helpers import Generation, LinkReport, Packet, ProbeGroup, merge_probe_groups


def _random_group(rng: random.Random, base: int, length: int):
    links = []
    for li in range(rng.randint(1, 3)):
        lo = rng.randint(base, base + length - 1)
        hi = rng.randint(lo, base + length - 1)
        seqs = sorted({rng.randint(0, length - 1) for _ in range(length)})
        pkts = tuple(
            Packet(seq, float(i))
            for i, seq in enumerate(seqs)
            if lo <= base + seq <= hi
        )
        links.append(
            LinkReport(
                f"L{li}",
                pkts,
                live_from=lo,
                live_until=hi,
                completeness=rng.choice(["complete", "truncated"]),
                history_cutoff=rng.randint(base, base + length + 2),
            )
        )
    return ProbeGroup("g", (Generation(1, base),), tuple(links))


class InvariantTests(unittest.TestCase):
    def test_random_inputs_keep_invariants(self):
        rng = random.Random(20261130)
        for _ in range(800):
            base = rng.randint(-5, 50)
            length = rng.randint(1, 12)
            group = _random_group(rng, base, length)
            result = merge_probe_groups([group], interval=(base, base + length))
            gm = result.group("g")
            stats = gm.stats
            self.assertEqual(
                stats.received + stats.lost + stats.pending,
                stats.expected,
                msg=f"unbalanced counters for {group}",
            )
            decisions = {p: gm.trace(p)["decision"] for p in gm.basis}
            self.assertEqual(set(decisions), set(range(base, base + length)))
            self.assertEqual(
                stats.received,
                sum(1 for d in decisions.values() if d == "received"),
            )
            self.assertEqual(
                stats.lost,
                sum(1 for d in decisions.values() if d == "lost"),
            )
            # every period that has a wire copy must be received
            for copy in gm.copies:
                self.assertEqual(decisions[copy.period], "received")
            # every "lost" period must name at least one witness
            for period, decision in decisions.items():
                if decision == "lost":
                    self.assertTrue(
                        gm.trace(period)["witnesses"],
                        msg=f"lost period {period} without witness",
                    )

    def test_random_restarts_keep_gap_exclusion(self):
        rng = random.Random(4242)
        for _ in range(300):
            base1 = rng.randint(0, 40)
            gap = rng.randint(1, 20)
            base2 = base1 + rng.randint(30, 60)
            if gap >= base2 - base1:
                continue
            interval = (base1, base2 + 5)
            links = []
            for li in range(rng.randint(1, 2)):
                pkts = []
                for seq in range(0, 5):
                    if rng.random() < 0.7:
                        pkts.append(Packet(seq, float(seq), boot_epoch=1))
                for seq in range(0, 5):
                    if rng.random() < 0.7:
                        pkts.append(Packet(seq, 10.0 + seq, boot_epoch=2))
                links.append(
                    LinkReport(
                        f"L{li}", tuple(pkts),
                        live_from=base1, live_until=base2 + 4,
                        completeness="truncated",
                    )
                )
            group = ProbeGroup(
                "g",
                (Generation(1, base1), Generation(2, base2, gap)),
                tuple(links),
            )
            result = merge_probe_groups([group], interval=interval)
            gm = result.group("g")
            # downtime periods are never in the basis
            for period in range(base2 - gap, base2):
                self.assertNotIn(period, gm.basis)
            stats = gm.stats
            self.assertEqual(stats.received + stats.lost + stats.pending, stats.expected)


if __name__ == "__main__":
    unittest.main()

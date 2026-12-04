"""Deterministic randomized differential tests.

For many small synthetic networks (random topology, directed edges, zero and
fractional minutes, ticket subsets, permission flags and transfer tables) the
test independently compares the original-network oracle against the published
connection graph for every ticket class and every seeded continuation.  This
is a property check of the contraction equivalence, not a fixed-example test.
"""

import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import routepublish as rp  # noqa: E402


def build_random_network(rng: random.Random) -> rp.RouteNetwork:
    n_public = rng.randint(1, 4)
    n_internal = rng.randint(0, 3)
    public_ids = [f"P{i}" for i in range(n_public)]
    internal_ids = [f"I{i}" for i in range(n_internal)]
    all_stops = public_ids + internal_ids

    n_lines = rng.randint(1, 3)
    line_ids = [f"L{k}" for k in range(n_lines)]
    ticket_classes = rng.choice([["T0"], ["T0", "T1"]])

    b = rp.NetworkBuilder()
    for pid in public_ids:
        b.add_stop(pid, f"公共站{pid}", public=True)
    for iid in internal_ids:
        b.add_internal_stop(iid, f"保密库区{iid}")
    for lid in line_ids:
        b.add_line(lid, f"线路{lid}")
    b.set_ticket_classes(ticket_classes)

    minutes_choices = [0, 0, 1, 2, 3, 5, 8, 1.5]
    n_segments = rng.randint(0, 12)
    for e in range(n_segments):
        lid = rng.choice(line_ids)
        src = rng.choice(all_stops)
        dst = rng.choice(all_stops)
        minutes = rng.choice(minutes_choices)
        if rng.random() < 0.7:
            tickets = rng.choice(
                [
                    ticket_classes,
                    [rng.choice(ticket_classes)],
                    ticket_classes[:1],
                ]
            )
        else:
            tickets = None  # defaults to every declared class
        b.add_segment(f"E{e}", lid, src, dst, minutes, tickets)

    # Random permissions, sometimes stop-wide (line=None).
    for _ in range(rng.randint(0, 8)):
        stop = rng.choice(all_stops)
        line = rng.choice(line_ids) if rng.random() < 0.8 else None
        b.set_permission(
            stop,
            line,
            board=rng.random() < 0.8,
            alight=rng.random() < 0.8,
        )

    # Random directed transfer table (missing pairs fall back to default 0).
    for a in line_ids:
        for c in line_ids:
            if a != c and rng.random() < 0.5:
                b.set_transfer(a, c, rng.choice([0, 1, 2, 3, 5, 1.5]))
    return b.build()


class RandomizedEquivalenceTests(unittest.TestCase):
    def test_200_random_networks_match_oracle_and_are_clean(self):
        rng = random.Random(20261205)
        for iteration in range(200):
            with self.subTest(iteration=iteration):
                net = build_random_network(rng)
                publication = rp.publish_network(net, scan_plans=False)
                report = publication.report
                if not report.all_passed:
                    details = [m.to_dict() for m in report.mismatches()[:8]]
                    self.fail(
                        f"random network #{iteration} equivalence mismatch: {details}\n"
                        f"stops={[(s.id, s.public) for s in net.stops.values()]}\n"
                        f"segments={[(s.id, s.line_id, s.from_stop, s.to_stop, s.minutes, sorted(s.ticket_classes)) for s in net.segments]}\n"
                        f"transfers={net.transfer.as_dict()}"
                    )
                # The published document must never contain internal tokens.
                import json

                doc_text = json.dumps(publication.public_document(), ensure_ascii=False)
                for stop in net.internal_stops():
                    self.assertNotIn(stop.id, doc_text)
                    self.assertNotIn(stop.name, doc_text)

    def test_random_networks_full_plan_scan_clean_on_sample(self):
        rng = random.Random(424242)
        for iteration in range(25):
            net = build_random_network(rng)
            publication = rp.publish_network(net, scan_plans=True)
            self.assertTrue(
                publication.privacy.ok,
                msg=[str(l) for l in publication.privacy.leaks[:5]],
            )


class BoundaryTests(unittest.TestCase):
    def test_zero_minute_internal_chain(self):
        b = rp.NetworkBuilder()
        b.add_stop("A", "甲门").add_stop("B", "乙门")
        b.add_internal_stop("X", "零分钟库")
        b.add_line("L", "零时线")
        b.set_ticket_classes(["T"])
        b.add_segment("e1", "L", "A", "X", 0, ["T"])
        b.add_segment("e2", "L", "X", "B", 0, ["T"])
        net = b.build()
        pub = rp.publish_network(net)
        self.assertTrue(pub.report.all_passed)
        self.assertEqual(pub.plan("T", "A", "B").total_minutes, 0)
        self.assertTrue(pub.privacy.ok)

    def test_single_public_stop_no_segments(self):
        b = rp.NetworkBuilder()
        b.add_stop("ONLY", "唯一公共站")
        b.add_line("L", "无 segment 线")
        net = b.build()
        pub = rp.publish_network(net)
        self.assertTrue(pub.report.all_passed)
        self.assertEqual(pub.connections, [])
        times = pub.public_map.shortest_times("default", "ONLY")
        self.assertEqual(times, {"ONLY": 0})
        doc = pub.public_document()
        self.assertEqual(doc["connections"], [])

    def test_fractional_minutes_preserved(self):
        b = rp.NetworkBuilder()
        b.add_stop("A", "甲").add_stop("B", "乙")
        b.add_internal_stop("X", "分库")
        b.add_line("L")
        b.set_ticket_classes(["T"])
        b.add_segment("e1", "L", "A", "X", 1.25, ["T"])
        b.add_segment("e2", "L", "X", "B", 2.5, ["T"])
        b.set_transfer("L", "L", 0)  # same line forced zero anyway
        net = b.build()
        conns, _ = rp.build_connections(net)
        self.assertEqual(conns[0].minutes, 3.75)
        report = rp.verify_equivalence(net, conns)
        self.assertTrue(report.all_passed)


if __name__ == "__main__":
    unittest.main(verbosity=2)

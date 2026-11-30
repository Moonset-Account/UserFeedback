"""Focused tests: queue cancellation, invariants, and deterministic replay."""

import unittest

from locksvc import DESC, INF, PROC, RD, WR, LockService


class WaiterCancellationTest(unittest.TestCase):
    def test_exit_removes_queued_requests_of_that_process(self):
        s = LockService()
        holder = s.spawn()
        s.hold(holder, "f", 0, 10, WR)
        w1 = s.spawn()
        w2 = s.spawn()
        s.hold(w1, "f", 0, 10, RD)
        s.hold(w2, "f", 0, 10, RD)
        self.assertEqual([p["owner"] for p in s.pending("f")], [w1, w2])
        s.exit(w1)
        self.assertEqual([p["owner"] for p in s.pending("f")], [w2])
        s.release(holder, "f", 0, 10)
        self.assertEqual([g["owner"] for g in s.drain_grants()], [w2])

    def test_last_close_removes_queued_description_requests(self):
        s = LockService()
        a = s.open(0, "f")
        b = s.open(0, "f")       # second description, same process
        s.hold_desc_fd(0, a, 0, 10, WR)
        s.hold_desc_fd(0, b, 0, 10, RD)  # description b waits on a
        self.assertEqual([p["owner"] for p in s.pending("f")], [2])
        s.close(0, b)
        self.assertEqual(s.pending("f"), [])
        s.release_desc_fd(0, a, 0, 10)
        self.assertEqual(s.drain_grants(), [])

    def test_invariants_hold_after_scripted_mix(self):
        s = LockService()
        s.run_events([
            {"kind": "open", "pid": 0, "file": "f", "as": "a"},
            {"kind": "fork", "parent": 0, "as": "c1"},
            {"kind": "dup", "pid": "c1", "fd": "a", "as": "a2"},
            {"kind": "hdesc", "pid": "c1", "fd": "a2", "start": 0, "end": 20,
             "type": "wr"},
            {"kind": "hold", "pid": 0, "fd": "a", "start": 100, "type": "rd"},
            {"kind": "fork", "parent": 0, "as": "c2"},
            {"kind": "hold", "pid": "c2", "fd": "a", "start": 0, "end": 20,
             "type": "rd"},
            {"kind": "release", "pid": 0, "fd": "a", "start": 100, "end": 200},
            {"kind": "readfile", "file": "f"},
            {"kind": "exit", "pid": "c1"},
            {"kind": "readfile", "file": "f"},
        ])
        s.check_invariants()


class DeterminismTest(unittest.TestCase):
    def test_two_identical_runs_produce_identical_traces(self):
        script = [
            {"kind": "open", "pid": 0, "file": "f", "as": "a"},
            {"kind": "hdesc", "pid": 0, "fd": "a", "start": 0, "type": "wr"},
            {"kind": "fork", "parent": 0, "as": "child"},
            {"kind": "close", "pid": 0, "fd": "a"},
            {"kind": "hdesc", "pid": "child", "fd": "a", "start": 5, "end": 9,
             "type": "wr"},
            {"kind": "readfile", "file": "f"},
        ]
        t1 = LockService().run_events(script)
        t2 = LockService().run_events(script)
        self.assertEqual(t1, t2)
        self.assertEqual(t1[5]["rendered"], ["[0, EOF): desc#1=wr"])


class UniverseCoverageTest(unittest.TestCase):
    def test_segments_tile_the_covered_union(self):
        s = LockService()
        s.hold(0, "f", 0, 10, RD)
        other = s.spawn()
        fd = s.open(other, "f")
        s.hold_desc_fd(other, fd, 5, 20, RD)
        segs = s.segments("f")
        # every segment boundary is a record boundary and they are contiguous
        for (s0, e0, _), (s1, _e1, _) in zip(segs, segs[1:]):
            self.assertEqual(e0, s1)
        # [0, 5) reader only, [5, 10) both readers, [10, 20) description only
        self.assertEqual([seg[:2] for seg in segs], [[0, 5], [5, 10], [10, 20]])
        self.assertEqual([len(seg[2]) for seg in segs], [1, 2, 1])
        # each record is exactly the union of the segments naming its holder
        for lock in s.locks("f"):
            covered = [(start, end) for start, end, holders in segs
                       if (lock.owner, lock.owner_id, lock.type) in holders]
            self.assertEqual(covered[0][0], lock.start)
            self.assertEqual(covered[-1][1], lock.end)
            for (a, b), (c, d) in zip(covered, covered[1:]):
                self.assertEqual(b, c)

    def test_future_eof_segment_ends_at_inf(self):
        s = LockService()
        s.hold(0, "f", 0, INF, WR)
        segs = s.segments("f")
        self.assertEqual(segs[-1][1], INF)

    def test_empty_file_has_no_segments(self):
        s = LockService()
        self.assertEqual(s.segments("nothing"), [])
        self.assertEqual(s.render("nothing"), [])


if __name__ == "__main__":
    unittest.main()

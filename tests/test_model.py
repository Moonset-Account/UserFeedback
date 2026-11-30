"""Tests for the mixed process/description byte-lock service model."""

import unittest

from locksvc import (
    DESC,
    INF,
    PROC,
    RD,
    WR,
    ConflictError,
    InvalidArgument,
    LockService,
    OpError,
)


def tags(records):
    return [r.tag() for r in records]


class RangeBasicsTest(unittest.TestCase):
    def test_set_read_and_write_records(self):
        s = LockService()
        s.hold(0, "f", 0, 10, RD)
        s.hold(0, "f", 20, 30, WR)
        self.assertEqual(s.canonical("f"), {(PROC, 0): [[0, 10, RD], [20, 30, WR]]})

    def test_adjacent_same_type_ranges_merge(self):
        s = LockService()
        s.hold(0, "f", 0, 10, WR)
        s.hold(0, "f", 10, 20, WR)
        self.assertEqual(s.canonical("f"), {(PROC, 0): [[0, 20, WR]]})
        self.assertEqual(s.render("f"), ["[0, 20): proc#0=wr"])

    def test_partial_unlock_splits_record(self):
        s = LockService()
        s.hold(0, "f", 0, 100, WR)
        s.release(0, "f", 40, 60)
        self.assertEqual(s.canonical("f"), {(PROC, 0): [[0, 40, WR], [60, 100, WR]]})
        self.assertEqual(
            s.render("f"), ["[0, 40): proc#0=wr", "[60, 100): proc#0=wr"]
        )

    def test_unlock_prefix_and_suffix_trim(self):
        s = LockService()
        s.hold(0, "f", 10, 50, RD)
        s.release(0, "f", 0, 20)
        self.assertEqual(s.canonical("f"), {(PROC, 0): [[20, 50, RD]]})
        s.release(0, "f", 45, INF)
        self.assertEqual(s.canonical("f"), {(PROC, 0): [[20, 45, RD]]})
        s.release(0, "f", 20, 45)
        self.assertEqual(s.canonical("f"), {})

    def test_unlock_hole_is_noop(self):
        s = LockService()
        s.hold(0, "f", 0, 10, WR)
        s.release(0, "f", 50, 60)
        self.assertEqual(s.canonical("f"), {(PROC, 0): [[0, 10, WR]]})

    def test_write_over_read_splits_and_retypes(self):
        s = LockService()
        s.hold(0, "f", 0, 100, RD)
        s.hold(0, "f", 30, 70, WR)
        self.assertEqual(
            s.canonical("f"),
            {(PROC, 0): [[0, 30, RD], [30, 70, WR], [70, 100, RD]]},
        )

    def test_record_to_future_eof(self):
        s = LockService()
        s.hold(0, "f", 20, INF, WR)
        self.assertEqual(s.canonical("f"), {(PROC, 0): [[20, INF, WR]]})
        self.assertEqual(s.render("f"), ["[20, EOF): proc#0=wr"])
        self.assertEqual(
            tags(s.conflicts("f", 10 ** 9, INF, RD, (PROC, 1))), ["proc#0=wr"]
        )

    def test_future_eof_unlock_extends(self):
        s = LockService()
        s.hold(0, "f", 0, INF, WR)
        s.release(0, "f", 100, INF)
        self.assertEqual(s.canonical("f"), {(PROC, 0): [[0, 100, WR]]})

    def test_read_does_not_conflict_with_read(self):
        s = LockService()
        s.hold(0, "f", 0, 50, RD)
        self.assertEqual(s.conflicts("f", 0, 50, RD, (PROC, 7)), [])
        self.assertEqual(tags(s.conflicts("f", 0, 50, WR, (PROC, 7))), ["proc#0=rd"])

    def test_bad_spans_rejected(self):
        s = LockService()
        with self.assertRaises(InvalidArgument):
            s.hold(0, "f", 5, 5, WR)
        with self.assertRaises(InvalidArgument):
            s.hold(0, "f", 6, 5, WR)
        with self.assertRaises(InvalidArgument):
            s.hold(0, "f", INF, INF, WR)
        with self.assertRaises(InvalidArgument):
            s.hold(0, "f", -1, 5, WR)
        with self.assertRaises(InvalidArgument):
            s.hold(0, "f", 0, 1, "rw")

    def test_redundant_same_type_request_keeps_single_record(self):
        s = LockService()
        s.hold(0, "f", 0, 100, WR)
        s.hold(0, "f", 20, 30, WR)
        self.assertEqual(s.canonical("f"), {(PROC, 0): [[0, 100, WR]]})

    def test_adjacent_different_types_are_not_merged(self):
        s = LockService()
        s.hold(0, "f", 0, 10, RD)
        s.hold(0, "f", 10, 20, WR)
        self.assertEqual(s.canonical("f"), {(PROC, 0): [[0, 10, RD], [10, 20, WR]]})


class ProcessFamilyTest(unittest.TestCase):
    def test_close_any_descriptor_drops_all_process_locks_on_that_file(self):
        s = LockService()
        a = s.open(0, "f")
        b = s.dup(0, a)
        s.hold(0, "f", 0, 10, WR)
        s.hold(0, "f", 20, 30, RD)
        s.close(0, a)
        self.assertEqual(s.canonical("f"), {})
        self.assertIn(b, s.fd_view(0))

    def test_close_keeps_process_locks_on_other_files(self):
        s = LockService()
        f = s.open(0, "f")
        g = s.open(0, "g")
        s.hold(0, "f", 0, 10, WR)
        s.hold(0, "g", 0, 10, WR)
        s.close(0, g)
        self.assertNotIn(g, s.fd_view(0))
        self.assertEqual(s.canonical("f"), {(PROC, 0): [[0, 10, WR]]})
        self.assertEqual(s.canonical("g"), {})
        self.assertIn(f, s.fd_view(0))

    def test_exit_drops_process_locks(self):
        s = LockService()
        child = s.spawn()
        s.hold(child, "f", 0, 10, WR)
        s.hold(0, "f", 20, 30, WR)
        s.exit(child)
        self.assertEqual(s.canonical("f"), {(PROC, 0): [[20, 30, WR]]})

    def test_root_process_may_exit_for_event_scripts(self):
        s = LockService()
        s.hold(0, "f", 0, 10, WR)
        s.exit(0)
        self.assertEqual(s.canonical("f"), {})
        with self.assertRaises(OpError):
            s.exit(0)

    def test_unknown_process_and_fd_rejected(self):
        s = LockService()
        with self.assertRaises(OpError):
            s.open(4242, "f")
        with self.assertRaises(OpError):
            s.hold(4242, "f", 0, 1, WR)
        with self.assertRaises(OpError):
            s.close(0, 999)

    def test_close_of_other_process_fd_rejected(self):
        s = LockService()
        a = s.open(0, "f")
        child = s.spawn()
        with self.assertRaises(OpError):
            s.close(child, a)


class DescriptionFamilyTest(unittest.TestCase):
    def test_dup_shares_description_and_lock_survives_close(self):
        s = LockService()
        a = s.open(0, "f")
        b = s.dup(0, a)
        self.assertEqual(s.fd_info(0, a)[1], s.fd_info(0, b)[1])
        s.hold_desc_fd(0, a, 0, 10, WR)
        s.close(0, a)
        self.assertEqual(s.canonical("f"), {(DESC, 1): [[0, 10, WR]]})
        s.close(0, b)
        self.assertEqual(s.canonical("f"), {})

    def test_fork_shares_description_and_child_keeps_lock(self):
        s = LockService()
        a = s.open(0, "f")
        s.hold_desc_fd(0, a, 0, 10, WR)
        child, mapping = s.spawn_with_fds(0)
        self.assertEqual(s.desc_users(1), {0, child})
        self.assertEqual(s.fd_info(child, mapping[a])[1], 1)
        s.close(0, a)
        self.assertEqual(s.canonical("f"), {(DESC, 1): [[0, 10, WR]]})
        s.exit(child)
        self.assertEqual(s.canonical("f"), {})

    def test_separate_opens_are_separate_owners(self):
        s = LockService()
        a = s.open(0, "f")
        b = s.open(0, "f")
        self.assertNotEqual(s.fd_info(0, a)[1], s.fd_info(0, b)[1])
        s.hold_desc_fd(0, a, 0, 10, WR)
        with self.assertRaises(ConflictError):
            s.hold_desc_fd(0, b, 0, 10, RD, block=False)

    def test_description_partial_unlock_splits(self):
        s = LockService()
        a = s.open(0, "f")
        s.hold_desc_fd(0, a, 0, 100, WR)
        s.release_desc_fd(0, a, 50, 60)
        self.assertEqual(s.canonical("f"), {(DESC, 1): [[0, 50, WR], [60, 100, WR]]})

    def test_two_readers_on_two_descriptions(self):
        s = LockService()
        a = s.open(0, "f")
        b = s.open(0, "f")
        s.hold_desc_fd(0, a, 0, 10, RD)
        s.hold_desc_fd(0, b, 0, 10, RD)
        self.assertEqual(len(s.locks("f")), 2)

    def test_dup_does_not_create_second_owner(self):
        s = LockService()
        a = s.open(0, "f")
        b = s.dup(0, a)
        self.assertEqual(s.owner_set_for(DESC, 1), {0})
        s.hold_desc_fd(0, a, 0, 10, WR)
        # same description: same actual owner, so no self-conflict
        s.hold_desc_fd(0, b, 0, 10, WR)
        self.assertEqual(s.canonical("f"), {(DESC, 1): [[0, 10, WR]]})


class CrossFamilyTest(unittest.TestCase):
    def test_description_write_blocks_unrelated_process_read(self):
        s = LockService()
        child = s.spawn()            # child exists before the open: no share
        a = s.open(0, "f")
        s.hold_desc_fd(0, a, 0, 10, WR)
        self.assertEqual(s.desc_users(1), {0})
        with self.assertRaises(ConflictError):
            s.hold(child, "f", 0, 10, RD, block=False)

    def test_process_write_blocks_unrelated_description_read(self):
        s = LockService()
        child = s.spawn()            # no descriptor inherited
        s.hold(0, "f", 0, 10, WR)
        a = s.open(child, "f")
        with self.assertRaises(ConflictError):
            s.hold_desc_fd(child, a, 0, 10, RD, block=False)

    def test_readers_of_both_families_coexist(self):
        s = LockService()
        a = s.open(0, "f")
        s.hold(0, "f", 0, 10, RD)
        s.hold_desc_fd(0, a, 0, 10, RD)
        self.assertEqual(len(s.locks("f")), 2)

    def test_same_process_via_own_description_never_self_conflicts(self):
        s = LockService()
        a = s.open(0, "f")
        s.hold(0, "f", 0, 10, WR)
        # the description's owner set is {0}, which overlaps the process lock's
        # owner set {0}: same actual owner, so the two coexist
        s.hold_desc_fd(0, a, 0, 10, WR)
        self.assertEqual(len(s.locks("f")), 2)

    def test_shared_description_owner_set_includes_child(self):
        s = LockService()
        a = s.open(0, "f")
        child, _ = s.spawn_with_fds(0)
        s.hold_desc_fd(0, a, 0, 10, WR)
        self.assertEqual(s.owner_set_for(DESC, 1), {0, child})
        # child is in the owner set, so its own process lock is not blocked
        s.hold(child, "f", 0, 10, RD)
        self.assertEqual(len(s.locks("f")), 2)


class BlockingTest(unittest.TestCase):
    def test_blocked_conversion_keeps_old_read_lock(self):
        s = LockService()
        s.hold(0, "f", 0, 10, RD)
        child = s.spawn()
        s.hold(child, "f", 0, 10, RD)
        req = s.hold(0, "f", 0, 10, WR, convert=True)
        self.assertTrue(req.waiting)
        self.assertEqual(
            s.canonical("f"),
            {(PROC, 0): [[0, 10, RD]], (PROC, child): [[0, 10, RD]]},
        )
        self.assertEqual(
            [(p["owner"], p["type"], p["conversion"]) for p in s.pending("f")],
            [(0, WR, True)],
        )

    def test_max_grantable_prefix_in_input_order(self):
        s = LockService()
        holder = s.spawn()
        s.hold(holder, "f", 0, 10, WR)
        a = s.spawn()
        b = s.spawn()
        c = s.spawn()
        ra = s.hold(a, "f", 0, 10, RD)
        rb = s.hold(b, "f", 0, 10, RD)
        # c requests a free span, but must wait because the queue is non-empty
        rc = s.hold(c, "f", 20, 30, RD)
        self.assertEqual([r.waiting for r in (ra, rb, rc)], [True, True, True])
        s.release(holder, "f", 0, 10)
        # all three form a grantable prefix: readers a, b then free-span c
        self.assertEqual([g["owner"] for g in s.drain_grants()], [a, b, c])
        self.assertEqual(s.pending("f"), [])

    def test_blocked_head_stops_the_prefix(self):
        s = LockService()
        r1 = s.spawn()
        r2 = s.spawn()
        r3 = s.spawn()
        s.hold(r1, "f", 0, 10, RD)
        s.hold(r2, "f", 0, 10, WR)          # head, blocked by r1's read
        s.hold(r3, "f", 20, 30, RD)         # behind a blocking head
        self.assertEqual([p["owner"] for p in s.pending("f")], [r2, r3])
        s.release(r1, "f", 0, 10)
        self.assertEqual([g["owner"] for g in s.drain_grants()], [r2, r3])
        self.assertEqual(s.pending("f"), [])

    def test_conversion_waits_behind_older_request(self):
        s = LockService()
        child = s.spawn()                 # spawned first: no shared description
        s.hold(0, "f", 0, 10, RD)
        old = s.hold(child, "f", 0, 10, WR)          # queued first, blocked
        conv = s.hold(0, "f", 0, 10, WR, convert=True)
        self.assertTrue(old.waiting and conv.waiting)
        self.assertEqual([p["owner"] for p in s.pending("f")], [child, 0])
        self.assertEqual(s.canonical("f"), {(PROC, 0): [[0, 10, RD]]})
        s.release(0, "f", 0, 10)
        # older request wins; the conversion stays queued behind it
        self.assertEqual([g["owner"] for g in s.drain_grants()], [child])
        self.assertEqual([p["owner"] for p in s.pending("f")], [0])
        s.exit(child)
        self.assertEqual([g["owner"] for g in s.drain_grants()], [0])
        self.assertEqual(s.canonical("f"), {(PROC, 0): [[0, 10, WR]]})

    def test_nonblocking_request_raises_without_queueing(self):
        s = LockService()
        s.hold(0, "f", 0, 10, WR)
        child = s.spawn()
        with self.assertRaises(ConflictError):
            s.hold(child, "f", 0, 10, RD, block=False)
        self.assertEqual(s.pending("f"), [])

    def test_fully_covered_request_is_not_queued(self):
        s = LockService()
        s.hold(0, "f", 0, 10, RD)
        holder = s.spawn()
        s.hold(holder, "f", 0, 10, WR, block=True)
        req = s.hold(0, "f", 2, 8, RD)
        self.assertFalse(req.waiting)
        # a queued unrelated waiter does not change this no-op
        self.assertEqual([p["owner"] for p in s.pending("f")], [holder])

    def test_unrelated_request_waits_behind_queue(self):
        s = LockService()
        s.hold(0, "f", 0, 10, WR)
        b = s.spawn()
        c = s.spawn()
        s.hold(b, "f", 0, 10, RD)
        r = s.hold(c, "f", 20, 30, RD)
        self.assertTrue(r.waiting)  # FIFO, even though the span is free
        self.assertEqual([p["owner"] for p in s.pending("f")], [b, c])


class SameTickTest(unittest.TestCase):
    def test_local_partial_downgrade_and_exit_in_one_tick(self):
        s = LockService()
        trace = s.run_events([
            {"kind": "open", "pid": 0, "file": "f", "as": "a"},
            {"kind": "fork", "parent": 0, "as": "child"},
            {"kind": "hold", "pid": 0, "fd": "a", "start": 0, "end": 100,
             "type": "wr"},
            {"kind": "tick", "events": [
                {"kind": "release", "pid": 0, "fd": "a", "start": 0, "end": 50},
                {"kind": "hold", "pid": 0, "fd": "a", "start": 0, "end": 50,
                 "type": "rd"},
                {"kind": "exit", "pid": "child"},
            ]},
            {"kind": "readfile", "file": "f"},
        ])
        # partial downgrade [0,50) wr -> rd, combined with child exit in one tick
        self.assertEqual(trace[-1]["rendered"], ["[0, 50): proc#0=rd",
                                                "[50, 100): proc#0=wr"])

    def test_exit_and_descriptor_transfer_same_tick(self):
        s = LockService()
        trace = s.run_events([
            {"kind": "open", "pid": 0, "file": "f", "as": "a"},
            {"kind": "hdesc", "pid": 0, "fd": "a", "start": 0, "type": "wr"},
            {"kind": "fork", "parent": 0, "as": "child"},
            {"kind": "tick", "events": [
                {"kind": "exit", "pid": 0},
                {"kind": "readfile", "file": "f"},
            ]},
            {"kind": "readfile", "file": "f"},
        ])
        # parent exit closes its fd; child still holds a copy of the description
        self.assertEqual(trace[-1]["rendered"], ["[0, EOF): desc#1=wr"])
        inner = trace[3]["steps"][1]
        self.assertEqual(inner["rendered"], ["[0, EOF): desc#1=wr"])

    def test_same_tick_release_wakes_queued_request_once(self):
        s = LockService()
        trace = s.run_events([
            {"kind": "open", "pid": 0, "file": "f", "as": "a"},
            {"kind": "hold", "pid": 0, "fd": "a", "start": 0, "end": 10,
             "type": "wr"},
            {"kind": "fork", "parent": 0, "as": "child"},
            {"kind": "hold", "pid": "child", "fd": "a", "start": 0, "end": 10,
             "type": "rd"},
            {"kind": "tick", "events": [
                {"kind": "release", "pid": 0, "fd": "a", "start": 0, "end": 10},
            ]},
        ])
        tick = trace[-1]
        self.assertEqual([g["owner"] for g in tick["woken"]], [1000])

    def test_tick_combines_parent_exit_child_copy_and_local_downgrade(self):
        """Parent exit, child keeps its copy, partial downgrade, one wake."""
        s = LockService()
        s.spawn()                                # unrelated process, no fds
        trace = s.run_events([
            {"kind": "open", "pid": 0, "file": "f", "as": "a"},
            {"kind": "hdesc", "pid": 0, "fd": "a", "start": 0, "end": 100,
             "type": "wr"},
            {"kind": "fork", "parent": 0, "as": "kid"},
            {"kind": "tick", "events": [
                # downgrade only [40, 100) of the shared description to read
                {"kind": "release", "pid": "kid", "fd": "a", "start": 40,
                 "end": 100},
                {"kind": "hdesc", "pid": "kid", "fd": "a", "start": 40,
                 "end": 100, "type": "rd"},
                # parent exits; kid's inherited copy keeps the description
                {"kind": "exit", "pid": 0},
            ]},
            {"kind": "readfile", "file": "f"},
        ])
        self.assertEqual(trace[-1]["canonical"], {(DESC, 1): [[0, 40, WR],
                                                             [40, 100, RD]]})
        self.assertEqual(trace[-1]["rendered"],
                         ["[0, 40): desc#1=wr", "[40, 100): desc#1=rd"])
        kid = trace[2]["pid"]
        self.assertEqual(s.desc_users(1), {kid})  # only the kid is left
        s.check_invariants()


class PendingDeadlockTest(unittest.TestCase):
    def test_blocked_conversion_and_older_writer_stay_queued(self):
        """A conversion that keeps its read lock can deadlock an older writer.

        This is the faithful POSIX F_SETLKW hazard; the model does not silently
        drop either request, it reports both as pending and stays consistent.
        """
        s = LockService()
        older = s.spawn()
        s.hold(0, "f", 0, 10, RD)
        s.hold(older, "f", 0, 10, WR)             # queued first, blocked
        s.hold(0, "f", 0, 10, WR, convert=True)   # keeps its read lock
        self.assertEqual([p["owner"] for p in s.pending("f")], [older, 0])
        self.assertEqual(s.canonical("f"), {(PROC, 0): [[0, 10, RD]]})
        s.check_invariants()


class EventScriptTest(unittest.TestCase):
    def test_fork_then_parent_exit_keeps_description_lock(self):
        s = LockService()
        trace = s.run_events([
            {"kind": "open", "pid": 0, "file": "f", "as": "a"},
            {"kind": "hdesc", "pid": 0, "fd": "a", "start": 0, "type": "wr"},
            {"kind": "fork", "parent": 0, "as": "child"},
            {"kind": "exit", "pid": 0},
            {"kind": "readfile", "file": "f"},
        ])
        self.assertEqual(trace[-1]["rendered"], ["[0, EOF): desc#1=wr"])

    def test_parent_exit_drops_process_locks_but_child_keeps_description(self):
        s = LockService()
        trace = s.run_events([
            {"kind": "open", "pid": 0, "file": "f", "as": "a"},
            {"kind": "hold", "pid": 0, "fd": "a", "start": 0, "end": 10,
             "type": "wr"},
            {"kind": "hdesc", "pid": 0, "fd": "a", "start": 20, "end": 30,
             "type": "rd"},
            {"kind": "fork", "parent": 0, "as": "child"},
            {"kind": "exit", "pid": 0},
            {"kind": "readfile", "file": "f"},
        ])
        self.assertEqual(trace[-1]["rendered"], ["[20, 30): desc#1=rd"])

    def test_child_locks_through_inherited_descriptor(self):
        s = LockService()
        trace = s.run_events([
            {"kind": "open", "pid": 0, "file": "f", "as": "a"},
            {"kind": "fork", "parent": 0, "as": "child"},
            {"kind": "close", "pid": 0, "fd": "a"},
            {"kind": "hdesc", "pid": "child", "fd": "a", "start": 5, "end": 15,
             "type": "wr"},
            {"kind": "readfile", "file": "f"},
            {"kind": "exit", "pid": "child"},
            {"kind": "readfile", "file": "f"},
        ])
        self.assertEqual(trace[4]["rendered"], ["[5, 15): desc#1=wr"])
        self.assertEqual(trace[-1]["segments"], [])

    def test_error_in_event_is_raised(self):
        s = LockService()
        with self.assertRaises(OpError):
            s.run_events([{"kind": "open", "pid": 99, "file": "f", "as": "a"}])

    def test_unknown_event_kind(self):
        s = LockService()
        with self.assertRaises(InvalidArgument):
            s.run_events([{"kind": "nope"}])

    def test_ambiguous_alias_rejected(self):
        s = LockService()
        with self.assertRaises(OpError):
            s.run_events([
                {"kind": "open", "pid": 0, "file": "a", "as": "x"},
                {"kind": "open", "pid": 0, "file": "b", "as": "y"},
                {"kind": "close", "pid": 0, "fd": "missing"},
            ])


if __name__ == "__main__":
    unittest.main()

"""Tests for the single-threaded mailbox scheduling model.

Run from the workspace root:

    python3 -m unittest discover -s tests -v
"""

import unittest

from mailbox_scheduler import Scheduler, Workload
from scenarios import (
    build_nested_callback_workload,
    build_timeout_workload,
    build_two_chain_workload,
)


def dispatches_by_msg(result):
    """msg_id -> (step_index, Dispatch) for every dispatched message."""
    out = {}
    for step in result.steps:
        for d in step.dispatches:
            out[d.msg_id] = (step.index, d)
    return out


class TestArrivalOrder(unittest.TestCase):
    def test_plain_requests_run_in_arrival_order(self):
        w = Workload()
        w.add_service("solo")
        for mid in ("m1", "m2", "m3"):
            w.add_message(mid, "call", "solo", "op", chain=f"c-{mid}", initial=True)
        res = Scheduler(w).run()
        order = [d.msg_id for s in res.steps for d in s.dispatches]
        self.assertEqual(order, ["m1", "m2", "m3"])
        self.assertTrue(all(d.via == "head" for s in res.steps for d in s.dispatches))
        self.assertEqual(res.status, "completed")
        self.assertEqual(set(res.results), {"m1", "m2", "m3"})

    def test_simple_call_return_unblocks_caller(self):
        w = Workload()
        w.add_service("x")
        w.add_service("y")
        w.add_message("a", "call", "x", "m", chain="X",
                      invokes=["b"], waits_for="b", initial=True)
        w.add_message("b", "call", "y", "n")
        res = Scheduler(w).run()
        self.assertEqual(res.status, "completed")
        self.assertIn("a", res.results)
        by = dispatches_by_msg(res)
        self.assertEqual(by["ret:b"][1].via, "return")
        # caller blocked between sending b and receiving its return
        self.assertLess(by["a"][0], by["b"][0])
        self.assertLess(by["b"][0], by["ret:b"][0])


class TestReentrancy(unittest.TestCase):
    def test_callback_jumps_queued_head(self):
        # While alpha waits, a plain request sits at the mailbox head; the
        # allowed callback with the matching chain must overtake it.
        w = build_two_chain_workload()
        res = Scheduler(w).run()
        by = dispatches_by_msg(res)
        self.assertEqual(by["cb1"][1].via, "reentrant")
        self.assertEqual(by["m2"][1].via, "head")
        self.assertLess(by["cb1"][0], by["m2"][0])  # cb1 ran while m2 was queued

    def test_nested_wait_inside_callback(self):
        res = Scheduler(build_nested_callback_workload()).run()
        self.assertEqual(res.status, "completed")
        self.assertIn("r", res.results)
        depth = max(
            len(d.stack_after)
            for s in res.steps
            for d in s.dispatches
            if d.service == "a"
        )
        self.assertEqual(depth, 2)  # callback frame stacked above the waiting frame
        by = dispatches_by_msg(res)
        self.assertEqual(by["cb"][1].via, "reentrant")
        self.assertEqual(by["c2"][1].via, "head")

    def test_disallowed_method_cannot_reenter(self):
        w = Workload()
        w.add_service("a", reentrant_methods={"other"})
        w.add_service("b")
        w.add_message("r", "call", "a", "m", chain="X",
                      invokes=["c1"], waits_for="c1", initial=True)
        w.add_message("c1", "call", "b", "w", invokes=["cb"], waits_for="cb")
        w.add_message("cb", "callback", "a", "probe")  # chain matches, method not allowed
        res = Scheduler(w).run()
        self.assertEqual(res.status, "stuck")
        self.assertEqual(res.deadlock.minimal_cycle, ("a", "b"))
        self.assertEqual(res.mailboxes["a"], ("cb",))
        self.assertNotIn("r", res.results)


class TestTwoChainsSharedServices(unittest.TestCase):
    """The scenario required by the problem statement: two chains through the
    same services, one with a legal callback, one with a same-named callback
    carrying an unrelated call identity."""

    def test_final_states(self):
        res = Scheduler(build_two_chain_workload()).run()
        # chain-1 completes, chain-2 never does
        self.assertEqual(res.status, "stuck")
        self.assertIn("m1", res.results)
        self.assertNotIn("m2", res.results)
        # both mailboxes stop: alpha waits on beta, beta waits on alpha
        self.assertEqual(set(res.deadlock.waiting_edges),
                         {("alpha", "beta"), ("beta", "alpha")})
        self.assertEqual(res.deadlock.minimal_cycle, ("alpha", "beta"))
        # the foreign-identity callback stays queued at alpha
        self.assertEqual(res.mailboxes["alpha"], ("cb2",))
        # real call stacks at the stall
        self.assertEqual([f.msg_id for f in res.stacks["alpha"]], ["m2"])
        self.assertEqual(res.stacks["alpha"][-1].waiting_on, "c2")
        self.assertEqual(res.stacks["alpha"][-1].chain, "chain-2")
        self.assertEqual([f.msg_id for f in res.stacks["beta"]], ["c2"])
        self.assertEqual(res.stacks["beta"][-1].waiting_on, "cb2")

    def test_step_by_step_runnable_and_stacks(self):
        sch = Scheduler(build_two_chain_workload())
        rec1 = sch.step()
        self.assertEqual([d.msg_id for d in rec1.dispatches], ["m1"])
        stack = sch.call_stack("alpha")
        self.assertEqual([f.msg_id for f in stack], ["m1"])
        self.assertEqual(stack[-1].waiting_on, "c1")
        # next runnable: only beta's head message; alpha is blocked
        self.assertEqual([(c.service, c.msg_id, c.via) for c in sch.runnable()],
                         [("beta", "c1", "head")])
        sch.step()  # beta runs c1, emits cb1, waits
        cands = {(c.service, c.msg_id, c.via) for c in sch.runnable()}
        self.assertEqual(cands, {("alpha", "cb1", "reentrant")})
        # per-step stack snapshot is recorded; cb1 completes within its step
        rec3 = sch.step()
        self.assertEqual([(d.msg_id, d.via) for d in rec3.dispatches],
                         [("cb1", "reentrant")])
        self.assertEqual(dict(rec3.stacks)["alpha"], ("m1",))
        self.assertEqual(dict(rec3.stacks)["beta"], ("c1",))


class TestTimeout(unittest.TestCase):
    def test_cancel_outer_and_archive_late_inner_return(self):
        res = Scheduler(build_timeout_workload()).run()
        self.assertEqual(res.status, "completed")
        # the cancelled outer call never completes; the later request does
        self.assertNotIn("g1", res.results)
        self.assertIn("g2", res.results)
        # timeout fired exactly once, cancelling the frame waiting on s1
        fired = [t for s in res.steps for t in s.timeouts]
        self.assertEqual(fired, ["s1"])
        self.assertEqual(res.cancelled["gateway"], ("g1",))
        # the late inner return is archived onto the original frame only
        self.assertEqual(res.archived_returns["gateway"], {"g1": ("ret:s1",)})
        by = dispatches_by_msg(res)
        self.assertEqual(by["ret:s1"][1].via, "archive")
        # gateway was already idle again before the late return arrived
        self.assertLess(by["g2"][0], by["ret:s1"][0])

    def test_timeout_after_completion_is_a_noop(self):
        w = Workload()
        w.add_service("x")
        w.add_service("y")
        w.add_message("a", "call", "x", "m", chain="X",
                      invokes=["b"], waits_for="b", initial=True)
        w.add_message("b", "call", "y", "n")
        w.add_timeout(at_step=5, call_id="b")  # b long finished by then
        res = Scheduler(w).run()
        self.assertEqual(res.status, "completed")
        self.assertIn("a", res.results)
        self.assertEqual(res.cancelled, {})
        self.assertTrue(all(s.timeouts == () for s in res.steps))


class TestDeadlockCycles(unittest.TestCase):
    def test_self_call_is_a_length_one_cycle(self):
        w = Workload()
        w.add_service("s")
        w.add_message("m", "call", "s", "op", chain="X",
                      invokes=["c"], waits_for="c", initial=True)
        w.add_message("c", "call", "s", "inner")
        res = Scheduler(w).run()
        self.assertEqual(res.status, "stuck")
        self.assertEqual(res.deadlock.minimal_cycle, ("s",))
        self.assertEqual(res.deadlock.waiting_edges, (("s", "s"),))

    def test_minimal_cycle_is_selected_among_several(self):
        w = Workload()
        for n in "pqrst":
            w.add_service(n)
        # 2-cycle: p <-> q
        w.add_message("p0", "call", "p", "m", chain="P",
                      invokes=["p1"], waits_for="p1", initial=True)
        w.add_message("p1", "call", "q", "m", invokes=["p2"], waits_for="p2")
        w.add_message("p2", "call", "p", "m")
        # 3-cycle: r -> s -> t -> r
        w.add_message("r0", "call", "r", "m", chain="R",
                      invokes=["r1"], waits_for="r1", initial=True)
        w.add_message("r1", "call", "s", "m", invokes=["r2"], waits_for="r2")
        w.add_message("r2", "call", "t", "m", invokes=["r3"], waits_for="r3")
        w.add_message("r3", "call", "r", "m")
        res = Scheduler(w).run()
        self.assertEqual(res.status, "stuck")
        self.assertEqual(set(res.deadlock.waiting_edges),
                         {("p", "q"), ("q", "p"),
                          ("r", "s"), ("s", "t"), ("t", "r")})
        self.assertEqual(res.deadlock.minimal_cycle, ("p", "q"))


class TestValidation(unittest.TestCase):
    def test_waits_for_must_be_invoked(self):
        w = Workload()
        w.add_service("a")
        w.add_message("m", "call", "a", "op", chain="X",
                      invokes=["c"], waits_for="nope", initial=True)
        w.add_message("c", "call", "a", "p")
        with self.assertRaises(ValueError):
            Scheduler(w)

    def test_initial_message_needs_chain(self):
        w = Workload()
        w.add_service("a")
        w.add_message("m", "call", "a", "op", initial=True)
        with self.assertRaises(ValueError):
            Scheduler(w)


if __name__ == "__main__":
    unittest.main()

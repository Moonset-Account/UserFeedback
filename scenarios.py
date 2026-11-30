"""Synthetic workloads used by the demo and the tests.

All data is local and synthetic; no external service is contacted.
"""

from mailbox_scheduler import Workload


def build_two_chain_workload() -> Workload:
    """Two chains through the same services alpha/beta.

    chain-1 (legal): alpha ``handle`` -> beta ``work`` -> callback ``probe``
    back into alpha carrying the chain-1 credential; ``probe`` is allowed
    for re-entry, so the callback unblocks the wait.

    chain-2 (poisoned identity): identical shape, but the callback ``cb2``
    carries the *same method name* ``probe`` with an *unrelated* call-chain
    credential (``chain-1`` instead of the ``chain-2`` the frame waits on),
    so it may not re-enter and the two services end up deadlocked.
    """
    w = Workload()
    w.add_service("alpha", reentrant_methods={"probe"})
    w.add_service("beta")
    # chain-1: legal re-entrant callback
    w.add_message("m1", "call", "alpha", "handle", chain="chain-1",
                  invokes=["c1"], waits_for="c1", initial=True)
    w.add_message("c1", "call", "beta", "work", invokes=["cb1"], waits_for="cb1")
    w.add_message("cb1", "callback", "alpha", "probe")  # inherits chain-1
    # chain-2: same method name, unrelated call identity
    w.add_message("m2", "call", "alpha", "handle", chain="chain-2",
                  invokes=["c2"], waits_for="c2", initial=True)
    w.add_message("c2", "call", "beta", "work", invokes=["cb2"], waits_for="cb2")
    w.add_message("cb2", "callback", "alpha", "probe", chain="chain-1")
    return w


def build_nested_callback_workload() -> Workload:
    """A re-entrant callback that itself blocks on a further call."""
    w = Workload()
    w.add_service("a", reentrant_methods={"cb"})
    w.add_service("b")
    w.add_service("c")
    w.add_message("r", "call", "a", "m", chain="X",
                  invokes=["c1"], waits_for="c1", initial=True)
    w.add_message("c1", "call", "b", "w", invokes=["cb"], waits_for="cb")
    w.add_message("cb", "callback", "a", "cb", invokes=["c2"], waits_for="c2")
    w.add_message("c2", "call", "c", "q")
    return w


def build_timeout_workload() -> Workload:
    """Outer frame cancelled by a timeout; the late inner return is archived.

    Step 1: gateway runs ``g1`` and blocks on ``s1``.
    Step 2: the timeout cancels the ``g1`` frame; store then runs ``s1``
            (blocking on ``s2``) and gateway moves on to ``g2``.
    Later:  archive completes ``s2``, store completes ``s1``, and the late
            return ``ret:s1`` reaches gateway, where it is archived onto the
            cancelled ``g1`` frame instead of being processed.
    """
    w = Workload()
    w.add_service("gateway", reentrant_methods={"ping"})
    w.add_service("store")
    w.add_service("archive")
    w.add_message("g1", "call", "gateway", "op", chain="t1",
                  invokes=["s1"], waits_for="s1", initial=True)
    w.add_message("s1", "call", "store", "save", invokes=["s2"], waits_for="s2")
    w.add_message("s2", "call", "archive", "put")
    w.add_message("g2", "call", "gateway", "other", chain="t2", initial=True)
    w.add_timeout(at_step=2, call_id="s1")
    return w

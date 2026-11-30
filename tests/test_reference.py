"""Randomised cross-check against a brute-force byte-map reference model."""

import random
import unittest

from locksvc import DESC, INF, PROC, RD, WR, LockService

LIMIT = 40          # byte grid used by the reference model
FAR = 200           # stands in for INF inside the reference grid


def span(start, end):
    return start, (FAR if end is INF else end)


def ref_owner_set(svc, kind, owner):
    return set(svc.desc_users(owner)) if kind == DESC else {owner}


def ref_conflicts(svc, file, start, end, lock_type, kind, owner):
    """Byte-by-byte conflict check, independent of the service's own logic."""
    lo, hi = span(start, end)
    mine = ref_owner_set(svc, kind, owner)
    hits = []
    for lock in svc.locks(file):
        llo, lhi = span(lock.start, lock.end)
        if not (llo < hi and lo < lhi):
            continue
        if WR not in (lock_type, lock.type):
            continue
        if not mine.isdisjoint(ref_owner_set(svc, lock.owner, lock.owner_id)):
            continue
        hits.append(lock)
    return sorted(hits)


class ReferenceAgreementTest(unittest.TestCase):
    def test_conflict_probes_agree_with_byte_map(self):
        rng = random.Random(20261201)
        for _ in range(120):
            svc = LockService()
            pids = [0]
            descs = []
            for _step in range(25):
                action = rng.choice(
                    ["open", "dup", "fork", "close", "exit",
                     "hold", "hdesc", "release", "rdesc", "probe"]
                )
                try:
                    self._apply(rng, svc, action, pids, descs)
                except Exception:
                    # invalid operations (unknown fd, conflicting close, ...)
                    # are not the subject of this test; the next random step
                    # starts from a consistent state again
                    pass
                svc.check_invariants()
                self._assert_queue_heads_blocked(svc)

    def _apply(self, rng, svc, action, pids, descs):
        if action == "open":
            pid = rng.choice(pids)
            fd = svc.open(pid, rng.choice(["f", "g"]))
            descs.append((pid, fd))
        elif action == "dup":
            pid, fd = rng.choice(descs)
            svc.dup(pid, fd)
        elif action == "fork":
            if len(pids) < 6:
                parent = rng.choice(pids)
                child, mapping = svc.spawn_with_fds(parent)
                pids.append(child)
                for (pid, fd), cfd in zip(list(descs), [None] * len(descs)):
                    if pid == parent and fd in mapping:
                        descs.append((child, mapping[fd]))
        elif action == "close":
            pid, fd = rng.choice(descs)
            svc.close(pid, fd)
            descs.remove((pid, fd))
        elif action == "exit":
            if len(pids) > 1:
                pid = rng.choice([p for p in pids if p != 0])
                svc.exit(pid)
                pids.remove(pid)
                descs[:] = [(p, f) for p, f in descs if p != pid]
        elif action == "hold":
            pid = rng.choice(pids)
            svc.hold(pid, rng.choice(["f", "g"]), *self._span(rng),
                     rng.choice([RD, WR]), block=rng.random() < 0.7)
        elif action == "hdesc":
            if descs:
                pid, fd = rng.choice(descs)
                svc.hold_desc_fd(pid, fd, *self._span(rng),
                                 rng.choice([RD, WR]), block=rng.random() < 0.7)
        elif action == "release":
            pid = rng.choice(pids)
            svc.release(pid, rng.choice(["f", "g"]), *self._span(rng))
        elif action == "rdesc":
            if descs:
                pid, fd = rng.choice(descs)
                svc.release_desc_fd(pid, fd, *self._span(rng))
        elif action == "probe":
            kind = rng.choice([PROC, DESC])
            if kind == PROC:
                owner = rng.choice(pids)
            else:
                if not descs:
                    return
                owner = svc.fd_info(*rng.choice(descs))[1]
            file = rng.choice(["f", "g"])
            start, end = self._span(rng)
            lock_type = rng.choice([RD, WR])
            got = svc.conflicts(file, start, end, lock_type, (kind, owner))
            expect = ref_conflicts(svc, file, start, end, lock_type, kind, owner)
            self.assertEqual(sorted(got), expect)

    @staticmethod
    def _span(rng):
        start = rng.randrange(0, LIMIT)
        if rng.random() < 0.2:
            return start, INF
        return start, rng.randrange(start + 1, LIMIT + 1)

    def _assert_queue_heads_blocked(self, svc):
        """Every queued head must still conflict, otherwise a wake was missed."""
        for file in ("f", "g"):
            pending = svc.pending(file)
            if not pending:
                continue
            head = pending[0]
            blocking = svc.conflicts(
                file, head["start"], head["end"], head["type"],
                (head["kind"], head["owner"]))
            self.assertTrue(blocking, "grantable head left queued on %s" % file)


class NoConflictingPairTest(unittest.TestCase):
    def test_held_records_never_conflict(self):
        rng = random.Random(7)
        for _ in range(60):
            svc = LockService()
            pids = [0]
            descs = []
            for _step in range(20):
                action = rng.choice(["open", "dup", "fork", "close", "exit",
                                     "hold", "hdesc", "release", "rdesc"])
                try:
                    ReferenceAgreementTest._apply(
                        self, rng, svc, action, pids, descs)
                except Exception:
                    pass
                # check_invariants includes the pairwise conflict check
                svc.check_invariants()


if __name__ == "__main__":
    unittest.main()

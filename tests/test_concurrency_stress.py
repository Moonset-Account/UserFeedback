"""Repeated, high-contention stress tests for the one-claim invariant."""

import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

from ringcred.core import keygen, sign
from ringcred.group import build_small_group
from ringcred.ledger import RedemptionLedger


class TestHighContention(unittest.TestCase):
    def test_same_image_many_threads_repeated(self):
        g = build_small_group()
        keys = [keygen(g, b"k%d" % i) for i in range(3)]
        ring = [pub for _, pub in keys]
        for trial in range(20):
            ledger = RedemptionLedger(g, "scope", 100 + trial, ring)
            x, _ = keys[1]
            # A distinct, but image-identical, request per thread.
            sigs = [sign(g, ring, "scope", 100 + trial, b"m-%d" % k, 1, x,
                         b"n-%d" % k) for k in range(12)]
            self.assertEqual(len({s.image for s in sigs}), 1)

            barrier = threading.Barrier(len(sigs))
            results = []

            def attempt(k, sig):
                barrier.wait()
                results.append(ledger.redeem(b"m-%d" % k, sig))

            with ThreadPoolExecutor(max_workers=len(sigs)) as pool:
                futures = [pool.submit(attempt, k, s)
                           for k, s in enumerate(sigs)]
                for f in futures:
                    f.result(timeout=60)

            issued = [r for r in results if r.status == "issued"]
            rejected = [r for r in results if r.status == "rejected"]
            self.assertEqual(len(issued), 1, (trial, results))
            self.assertEqual(len(rejected), len(sigs) - 1, (trial, results))
            self.assertEqual(ledger.used_image_count(), 1)

    def test_identical_request_many_threads_repeated(self):
        g = build_small_group()
        keys = [keygen(g, b"k%d" % i) for i in range(3)]
        ring = [pub for _, pub in keys]
        for trial in range(20):
            ledger = RedemptionLedger(g, "scope", 200 + trial, ring)
            x, _ = keys[0]
            sig = sign(g, ring, "scope", 200 + trial, b"m", 0, x, b"n")
            barrier = threading.Barrier(16)
            results = []

            def attempt():
                barrier.wait()
                results.append(ledger.redeem(b"m", sig))

            with ThreadPoolExecutor(max_workers=16) as pool:
                futures = [pool.submit(attempt) for _ in range(16)]
                for f in futures:
                    f.result(timeout=60)

            issued = [r for r in results if r.status == "issued"]
            replayed = [r for r in results if r.status == "replayed"]
            self.assertEqual(len(issued), 1, (trial, results))
            self.assertEqual(len(replayed), 15, (trial, results))
            receipt_ids = {r.receipt.receipt_id for r in results}
            self.assertEqual(len(receipt_ids), 1)
            self.assertEqual(ledger.used_image_count(), 1)


if __name__ == "__main__":
    unittest.main()

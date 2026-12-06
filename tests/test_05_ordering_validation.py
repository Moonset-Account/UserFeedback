"""Event ordering, marker aliases, checkpoint placement and input validation."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from boot_measure import BootVerificationError, LibrarySpec, Verdict, verify_boot  # noqa: E402
from boot_measure.model import BootInput, Checkpoint, Event  # noqa: E402
from _helpers import extend, h, zero_register  # noqa: E402

A = "sha256"


def simple_boot(events, checkpoints, initial=None):
    z = initial or zero_register(A)
    return {
        "boot_id": "ordering",
        "libraries": {A: A},
        "initial": {f"{A}:pcr0": z.hex()},
        "events": events,
        "checkpoints": checkpoints,
    }


class MarkerAndOrderTests(unittest.TestCase):
    def test_marker_aliases_are_record_only_even_with_targets_listed(self):
        for kind in ("marker", "标记", "annotation", "note"):
            with self.subTest(kind=kind):
                boot = simple_boot(
                    events=[
                        {"id": "mk", "kind": kind, "note": "just a note",
                         "register": "pcr0", "libraries": [A],
                         "digests": {}},  # no material whatsoever
                    ],
                    checkpoints=[
                        {"id": "cp", "after": 1, "signed": True,
                         "values": {f"{A}:pcr0": zero_register(A).hex()}},
                    ],
                )
                report = verify_boot(boot)
                self.assertEqual(report.verdict_map()["cp"], Verdict.MATCH, kind)
                self.assertEqual(report.gaps, [], kind)
                rec = report.event_records[0]
                self.assertEqual(rec.kind, "marker")
                self.assertEqual(rec.effects[0].status, "marker_only")

    def test_checkpoint_position_forms(self):
        z = zero_register(A)
        p1, p2, p3 = b"one", b"two", b"three"
        r1 = extend(A, z, h(A, p1))
        r2 = extend(A, r1, h(A, p2))
        r3 = extend(A, r2, h(A, p3))
        events = [
            {"id": "e1", "kind": "normal", "register": "pcr0",
             "libraries": [A], "payload": p1.hex()},
            {"id": "e2", "kind": "normal", "register": "pcr0",
             "libraries": [A], "payload": p2.hex()},
            {"id": "e3", "kind": "normal", "register": "pcr0",
             "libraries": [A], "payload": p3.hex()},
        ]
        checkpoints = [
            {"id": "cp-zero", "after": 0, "signed": True,
             "values": {f"{A}:pcr0": z.hex()}},
            {"id": "cp-after1", "after": 1, "signed": True,
             "values": {f"{A}:pcr0": r1.hex()}},
            {"id": "cp-at-e2", "at_event": "e2", "signed": True,
             "values": {f"{A}:pcr0": r2.hex()}},
            {"id": "cp-default-end", "signed": True,
             "values": {f"{A}:pcr0": r3.hex()}},
        ]
        report = verify_boot(simple_boot(events, checkpoints))
        self.assertEqual(report.verdict_map(), {
            "cp-zero": Verdict.MATCH,
            "cp-after1": Verdict.MATCH,
            "cp-at-e2": Verdict.MATCH,
            "cp-default-end": Verdict.MATCH,
        })
        by_id = {cp.id: cp for cp in report.checkpoint_results}
        self.assertEqual(by_id["cp-zero"].after, 0)
        self.assertEqual(by_id["cp-after1"].after, 1)
        self.assertEqual(by_id["cp-at-e2"].after, 2)
        self.assertEqual(by_id["cp-default-end"].after, 3)

    def test_checkpoint_results_keep_input_order_regardless_of_position(self):
        z = zero_register(A)
        events = [
            {"id": "e1", "kind": "normal", "register": "pcr0",
             "libraries": [A], "payload": b"a".hex()},
        ]
        checkpoints = [
            {"id": "late", "after": 1, "signed": True,
             "values": {f"{A}:pcr0": extend(A, z, h(A, b"a")).hex()}},
            {"id": "early", "after": 0, "signed": True,
             "values": {f"{A}:pcr0": z.hex()}},
        ]
        report = verify_boot(simple_boot(events, checkpoints))
        self.assertEqual([cp.id for cp in report.checkpoint_results],
                         ["late", "early"])

    def test_interleaved_markers_normals_and_checkpoints(self):
        z = zero_register(A)
        boot = {
            "boot_id": "interleave",
            "libraries": {A: A},
            "initial": {f"{A}:pcr0": z.hex()},
            "events": [
                {"id": "m0", "kind": "marker", "note": "start"},
                {"id": "e1", "kind": "normal", "register": "pcr0",
                 "libraries": [A], "payload": b"1".hex()},
                {"id": "m1", "kind": "marker", "note": "mid"},
                {"id": "e2", "kind": "normal", "register": "pcr0",
                 "libraries": [A], "payload": b"2".hex()},
                {"id": "m2", "kind": "marker", "note": "end"},
            ],
            "checkpoints": [
                {"id": "cp-before", "after": 0, "signed": True,
                 "values": {f"{A}:pcr0": z.hex()}},
                {"id": "cp-between", "after": 4, "signed": True,
                 "values": {f"{A}:pcr0": extend(A, extend(A, z, h(A, b"1")),
                                                 h(A, b"2")).hex()}},
                {"id": "cp-end", "signed": True,
                 "values": {f"{A}:pcr0": extend(A, extend(A, z, h(A, b"1")),
                                                 h(A, b"2")).hex()}},
            ],
        }
        report = verify_boot(boot)
        self.assertEqual(set(report.verdict_map().values()), {Verdict.MATCH})
        self.assertEqual([r.step for r in report.event_records], [1, 2, 3, 4, 5])
        self.assertEqual([r.kind for r in report.event_records],
                         ["marker", "normal", "marker", "normal", "marker"])


class ValidationTests(unittest.TestCase):
    def test_after_out_of_range_raises(self):
        boot = simple_boot([], [{"id": "cp", "after": 1, "signed": True, "values": {}}])
        with self.assertRaises(BootVerificationError):
            verify_boot(boot)

    def test_negative_after_raises(self):
        boot = simple_boot([], [{"id": "cp", "after": -1, "values": {}}])
        with self.assertRaises(BootVerificationError):
            verify_boot(boot)

    def test_unknown_at_event_raises(self):
        boot = simple_boot(
            [{"id": "e1", "kind": "normal", "register": "pcr0",
              "libraries": [A], "payload": b"x".hex()}],
            [{"id": "cp", "at_event": "nope", "values": {}}],
        )
        with self.assertRaises(BootVerificationError):
            verify_boot(boot)

    def test_normal_event_without_register_raises(self):
        boot = simple_boot(
            [{"id": "e", "kind": "normal", "libraries": [A], "payload": b"x".hex()}],
            [],
        )
        with self.assertRaises(BootVerificationError):
            verify_boot(boot)

    def test_normal_event_without_libraries_raises(self):
        boot = simple_boot(
            [{"id": "e", "kind": "normal", "register": "pcr0", "payload": b"x".hex()}],
            [],
        )
        with self.assertRaises(BootVerificationError):
            verify_boot(boot)

    def test_unknown_hash_algorithm_raises_at_construction(self):
        with self.assertRaises(BootVerificationError):
            BootInput.from_dict({
                "libraries": {"weird": "not-a-real-hash"},
                "initial": {}, "events": [], "checkpoints": [],
            })

    def test_bad_hex_raises_with_context(self):
        boot = simple_boot(
            [{"id": "e", "kind": "normal", "register": "pcr0",
              "libraries": [A], "payload": "zzzz"}],
            [],
        )
        with self.assertRaises(BootVerificationError) as ctx:
            verify_boot(boot)
        self.assertIn("events[0].payload", str(ctx.exception))

    def test_verify_boot_rejects_unsupported_type(self):
        with self.assertRaises(BootVerificationError):
            verify_boot([1, 2, 3])  # type: ignore[arg-type]

    def test_dataclass_objects_passed_directly(self):
        z = zero_register(A)
        boot = BootInput(
            libraries={"sha256": LibrarySpec(name="sha256", algorithm="sha256")},
            initial={("sha256", "pcr0"): z},
            events=[Event(id="e", register="pcr0", libraries=["sha256"],
                         payload=b"x")],
            checkpoints=[Checkpoint(id="cp", after=1, signed=True,
                                     values={("sha256", "pcr0"):
                                             extend(A, z, h(A, b"x"))})],
        )
        report = verify_boot(boot)
        self.assertEqual(report.verdict_map()["cp"], Verdict.MATCH)


if __name__ == "__main__":
    unittest.main(verbosity=2)

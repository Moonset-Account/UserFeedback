"""Tests for the acyclic weighted-state offset index.

All data is synthetic and generated locally; no network or external target
is involved.
"""

import json
import os
import random
import sys
import tempfile
import unittest

# Make the workspace importable even under "python3 -I" (isolated mode),
# which omits the current directory from sys.path.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from offset_index import LoadedOffsetIndex, OffsetIndex  # noqa: E402


def reference_minimized_state_count(items):
    """Independent reference: full trie, subtree minima, weighted interning.

    Returns the number of distinct states (root included) produced by the
    problem's sharing rule: states merge only when the terminal tail and
    every byte edge's (target, increment) coincide.
    """
    trie = {}  # node id -> {"term": offset|None, "edges": {byte: child_id}}
    counter = [0]

    def new_node():
        nid = counter[0]
        counter[0] += 1
        trie[nid] = {"term": None, "edges": {}}
        return nid

    root = new_node()
    for key, offset in items:
        node = root
        for b in key:
            nxt = trie[node]["edges"].get(b)
            if nxt is None:
                nxt = new_node()
                trie[node]["edges"][b] = nxt
            node = nxt
        trie[node]["term"] = offset

    # Postorder subtree minima.
    minimum = {}

    def compute_min(nid):
        if nid in minimum:
            return minimum[nid]
        values = []
        if trie[nid]["term"] is not None:
            values.append(trie[nid]["term"])
        for child in trie[nid]["edges"].values():
            values.append(compute_min(child))
        minimum[nid] = min(values)
        return minimum[nid]

    compute_min(root)

    # Bottom-up weighted interning.
    canonical = {}
    remap = {}

    def intern(nid):
        if nid in remap:
            return remap[nid]
        term = trie[nid]["term"]
        # None marks a non-terminal state explicitly, so a terminal state
        # whose tail is zero never merges with a non-terminal one.
        tail_key = None if term is None else term - minimum[nid]
        signature = (
            tail_key,
            tuple(
                (
                    b,
                    intern(trie[nid]["edges"][b]),
                    minimum[trie[nid]["edges"][b]] - minimum[nid],
                )
                for b in sorted(trie[nid]["edges"])
            ),
        )
        if signature not in canonical:
            canonical[signature] = len(canonical)
        remap[nid] = canonical[signature]
        return remap[nid]

    intern(root)
    return len(canonical)


def assert_non_negative(testcase, idx):
    """Every edge increment and every terminal tail value is non-negative."""
    for st in idx.states():
        if hasattr(st, "minimum"):
            # Build state: tail is terminal minus the subtree minimum.
            if st.terminal is not None:
                testcase.assertGreaterEqual(st.terminal - st.minimum, 0)
            for edge in st.edges.values():
                testcase.assertGreaterEqual(edge.delta, 0)
        else:
            # Loaded state stores only relative tail values and increments.
            if st.terminal is not None:
                testcase.assertGreaterEqual(st.terminal, 0)
            for edge in st.edges.values():
                testcase.assertGreaterEqual(edge.delta, 0)


def assert_earliest_push(testcase, items):
    """For every non-empty trie prefix, the entering increment equals
    (minimum below the prefix) - (minimum below its parent): the smallest
    reachable offset is pushed onto the entering path as early as possible.
    """
    mapping = dict(items)

    def subtree_min(prefix):
        return min(off for key, off in mapping.items() if key.startswith(prefix))

    root_min = min(offset for _, offset in items)
    idx = OffsetIndex.build(items)
    testcase.assertEqual(idx._base(), root_min)

    prefixes = {key[:i] for key, _ in items for i in range(1, len(key) + 1)}
    for prefix in prefixes:
        parent = idx.find_state(prefix[:-1])
        testcase.assertIsNotNone(parent)
        entering = parent.edges[prefix[-1]]
        parent_min = root_min if not prefix[:-1] else subtree_min(prefix[:-1])
        expected_delta = subtree_min(prefix) - parent_min
        testcase.assertEqual(entering.delta, expected_delta, prefix)


class TestExactLookup(unittest.TestCase):
    def setUp(self):
        self.items = [
            (b"a", 10),
            (b"ab", 25),
            (b"abc", 25),
            (b"abd", 40),
            (b"b", 7),
            (b"xyz", 1000),
        ]
        self.idx = OffsetIndex.build(self.items)

    def test_exact_hits(self):
        for key, offset in self.items:
            self.assertEqual(self.idx.get(key), offset)
            self.assertIn(key, self.idx)

    def test_misses(self):
        for key in (b"", b"aa", b"ac", b"abcde", b"x", b"xy", b"zzz"):
            self.assertIsNone(self.idx.get(key))
            self.assertNotIn(key, self.idx)

    def test_len_and_iteration_order(self):
        self.assertEqual(len(self.idx), len(self.items))
        self.assertEqual(list(self.idx), [k for k, _ in self.items])
        self.assertEqual(list(self.idx.values()), [v for _, v in self.items])
        self.assertEqual(list(self.idx.items()), self.items)

    def test_type_guards(self):
        with self.assertRaises(TypeError):
            self.idx.get("a")  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            self.idx.find_state("a")  # type: ignore[arg-type]


class TestStateSharing(unittest.TestCase):
    """Same suffix, whole offsets differing by a constant -> shared states."""

    def test_constant_shift_branches_share_suffix(self):
        # Shared suffix "log/shard/..." under prefixes p1/ and p2/.  The
        # terminal offsets below the shared suffix are identical in absolute
        # terms; the whole p2 branch sits a constant 500 higher, which is
        # carried solely by the increment on the edge entering p2/.
        suffixes = [b"log/shard/0", b"log/shard/1", b"log/shard/9"]
        base_offsets = [100, 110, 190]
        items = []
        for suffix, offset in zip(suffixes, base_offsets):
            items.append((b"p1/" + suffix, offset))
        for suffix, offset in zip(suffixes, base_offsets):
            items.append((b"p2/" + suffix, offset + 500))  # constant branch shift
        items.sort()

        idx = OffsetIndex.build(items)

        for key, offset in items:
            self.assertEqual(idx.get(key), offset)

        p1 = idx.find_state(b"p1/")
        p2 = idx.find_state(b"p2/")
        self.assertIsNotNone(p1)
        self.assertIsNotNone(p2)

        # The constant 500 is carried by the increments on the diverging
        # prefix edges, never inside the shared suffix states.  Compare the
        # entering increments on the edges p1 -> ... vs p2 -> ... at the
        # first diverging byte (the '1' / '2' edge out of state "p").
        p_state = idx.find_state(b"p")
        delta_1 = p_state.edges[ord("1")].delta
        delta_2 = p_state.edges[ord("2")].delta
        self.assertEqual(delta_2 - delta_1, 500)

        # Walk byte-by-byte along an identical suffix and check identity.
        a, b = p1, p2
        for byte in b"log/shard/0":
            a = a.edges[byte].target
            b = b.edges[byte].target
            self.assertIs(a, b, "constant-shift suffix states must be shared")

        # Must be as small as the independent reference minimization.
        self.assertEqual(idx.state_count(), reference_minimized_state_count(items))
        # And strictly smaller than the unminimized trie, which keeps two
        # physical copies of every suffix state.
        trie_states = 1 + sum(len(k) for k, _ in items)
        self.assertLess(idx.state_count(), trie_states)

    def test_loaded_graph_preserves_sharing(self):
        # Identical suffix offsets; branch shift is carried on prefix edges.
        items = [
            (b"aa/x", 3),
            (b"aa/y", 8),
            (b"bb/x", 103),
            (b"bb/y", 108),
        ]
        idx = OffsetIndex.build(items)
        # Structural sharing already holds in memory.
        self.assertIs(
            idx.find_state(b"aa/x"), idx.find_state(b"bb/x")
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "idx.json")
            idx.save(path)
            loaded = OffsetIndex.load(path)

        a = loaded.find_state(b"aa/")
        b = loaded.find_state(b"bb/")
        a = a.edges[ord("x")].target
        b = b.edges[ord("x")].target
        self.assertIs(a, b, "shared node id must resolve to one state object")
        self.assertEqual(loaded.state_count(), idx.state_count())
        for key, offset in items:
            self.assertEqual(loaded.get(key), offset)


class TestNoOvermerge(unittest.TestCase):
    """One differing terminal tail value forbids merging the states."""

    def test_single_tail_mismatch_blocks_merge(self):
        # The states reached by suffix "y" are *internal* terminals: each
        # also has a smaller child "y/lo", so their terminal tail is
        # non-zero.  Everything else is identical; only the terminal tail at
        # "y" differs (5 vs 6), so those states must not merge and neither
        # may their branch parents.
        items = [
            (b"aa/y", 15),
            (b"aa/y/lo", 10),
            (b"aa/z", 30),
            (b"bb/y", 16),  # tail 16 - 10 = 6 (vs 15 - 10 = 5 on the aa side)
            (b"bb/y/lo", 10),
            (b"bb/z", 30),
        ]
        idx = OffsetIndex.build(items)

        for key, offset in items:
            self.assertEqual(idx.get(key), offset)

        # The smaller child leaves and the z leaves still share.
        self.assertIs(idx.find_state(b"aa/y/lo"), idx.find_state(b"bb/y/lo"))
        self.assertIs(idx.find_state(b"aa/z"), idx.find_state(b"bb/z"))

        y_aa = idx.find_state(b"aa/y")
        y_bb = idx.find_state(b"bb/y")
        # The single terminal-tail mismatch forces distinct y states.
        self.assertIsNot(y_aa, y_bb)
        self.assertEqual(y_aa.tail(), 5)
        self.assertEqual(y_bb.tail(), 6)
        # And the branch states cannot merge either, since their y edges
        # point at different states.
        self.assertIsNot(idx.find_state(b"aa/"), idx.find_state(b"bb/"))
        self.assertEqual(idx.state_count(), reference_minimized_state_count(items))

    def test_delta_mismatch_blocks_merge(self):
        # Same outgoing byte, same terminal tail, but different increment:
        # the (target, delta) edge identity differs, so no merge.
        items = [
            (b"a/k", 0),
            (b"a/m", 10),
            (b"b/k", 0),
            (b"b/m", 5),
        ]
        idx = OffsetIndex.build(items)
        for key, offset in items:
            self.assertEqual(idx.get(key), offset)
        self.assertEqual(idx.state_count(), reference_minimized_state_count(items))
        # State reached by "a" and "b" must be distinct structures.
        self.assertIsNot(idx.find_state(b"a"), idx.find_state(b"b"))


class TestRootAsKey(unittest.TestCase):
    def test_root_terminal_alone(self):
        idx = OffsetIndex.build([(b"", 42)])
        self.assertEqual(idx.get(b""), 42)
        self.assertIn(b"", idx)
        self.assertEqual(list(idx.items()), [(b"", 42)])

    def test_root_terminal_with_other_keys(self):
        items = [(b"", 5), (b"a", 9), (b"ab", 20), (b"z", 5)]
        idx = OffsetIndex.build(items)
        for key, offset in items:
            self.assertEqual(idx.get(key), offset)
        # Root base is the global minimum 5; root tail is 0, key "z" tail 0.
        self.assertEqual(idx._base(), 5)
        self.assertEqual(idx._root.tail(), 0)
        self.assertEqual(list(idx.items()), items)


class TestPrefixEnumeration(unittest.TestCase):
    def setUp(self):
        self.items = [
            (b"app", 1),
            (b"apple", 4),
            (b"application", 9),
            (b"banana", 3),
        ]
        self.idx = OffsetIndex.build(self.items)

    def test_enumerate_from_intermediate_state(self):
        handle = self.idx.find_state(b"app")
        self.assertIsNotNone(handle)
        self.assertEqual(
            list(self.idx.items(b"app")),
            [(b"app", 1), (b"apple", 4), (b"application", 9)],
        )
        self.assertEqual(list(self.idx.keys(b"app")),
                         [b"app", b"apple", b"application"])
        self.assertEqual(list(self.idx.values(b"app")), [1, 4, 9])

    def test_enumerate_prefix_that_is_not_a_key(self):
        self.assertEqual(
            list(self.idx.items(b"appl")),
            [(b"apple", 4), (b"application", 9)],
        )

    def test_unknown_prefix(self):
        self.assertIsNone(self.idx.find_state(b"zzz"))
        self.assertEqual(list(self.idx.items(b"zzz")), [])

    def test_root_enumeration_is_sorted_and_complete(self):
        self.assertEqual(list(self.idx.items()), self.items)


class TestSerialization(unittest.TestCase):
    def setUp(self):
        self.items = [
            (b"", 2),
            (b"a", 2),
            (b"ab", 30),
            (b"ac", 7),
            (b"b", 100),
            (b"bc", 100),
        ]
        self.idx = OffsetIndex.build(self.items)

    def test_round_trip_lookups(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "dir.idx")
            self.idx.save(path)
            loaded = OffsetIndex.load(path)
            self.assertIsInstance(loaded, LoadedOffsetIndex)
            for key, offset in self.items:
                self.assertEqual(loaded.get(key), offset)
                self.assertIn(key, loaded)
            for key in (b"aa", b"abc", b"c"):
                self.assertIsNone(loaded.get(key))
            self.assertEqual(len(loaded), len(self.items))

    def test_round_trip_enumeration(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "dir.idx")
            self.idx.save(path)
            loaded = OffsetIndex.load(path)
            self.assertEqual(list(loaded.items()), self.items)
            self.assertEqual(list(loaded.items(b"a")),
                             [kv for kv in self.items if kv[0].startswith(b"a")])

    def test_byte_for_byte_reproducible(self):
        with tempfile.TemporaryDirectory() as tmp:
            p1 = os.path.join(tmp, "one.json")
            p2 = os.path.join(tmp, "two.json")
            self.idx.save(p1)
            OffsetIndex.build(self.items).save(p2)
            with open(p1, "rb") as fh:
                first = fh.read()
            with open(p2, "rb") as fh:
                second = fh.read()
            self.assertEqual(first, second)

            # Reloading and re-saving produces the same bytes.
            loaded = OffsetIndex.load(p1)
            p3 = os.path.join(tmp, "three.json")
            loaded.save(p3)
            with open(p3, "rb") as fh:
                third = fh.read()
            self.assertEqual(first, third)

    def test_json_is_self_describing(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "dir.idx")
            self.idx.save(path)
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            self.assertEqual(data["format"], "weighted-dawg-offset-index/v1")
            self.assertEqual(data["count"], len(self.items))
            self.assertEqual(data["base"], 2)
            self.assertIn("nodes", data)

    def test_bad_format_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "bad.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump({"format": "something-else"}, fh)
            with self.assertRaises(ValueError):
                OffsetIndex.load(path)


class TestBinaryAndLargeOffsets(unittest.TestCase):
    def test_full_byte_domain_keys(self):
        # Keys exercising 0x00 and 0xff bytes and embedded NULs.
        items = [
            (b"\x00", 0),
            (b"\x00\xff", 5),
            (b"\x00\xff\x00", 9),
            (b"\x7f", 3),
            (b"\xff", 7),
            (b"\xff\xff", 11),
        ]
        idx = OffsetIndex.build(items)
        for key, offset in items:
            self.assertEqual(idx.get(key), offset)
        self.assertEqual(list(idx.items()), items)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "b.json")
            idx.save(path)
            loaded = OffsetIndex.load(path)
            for key, offset in items:
                self.assertEqual(loaded.get(key), offset)
            self.assertEqual(list(loaded.items()), items)

    def test_arbitrarily_large_offsets(self):
        big = 10**40
        items = [(b"k", big), (b"kk", big + 2), (b"z", big + 2)]
        idx = OffsetIndex.build(items)
        for key, offset in items:
            self.assertEqual(idx.get(key), offset)
        # JSON round-trip keeps arbitrary integer precision.
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "big.json")
            idx.save(path)
            loaded = OffsetIndex.load(path)
            for key, offset in items:
                self.assertEqual(loaded.get(key), offset)

    def test_shared_state_entered_at_different_increments(self):
        # One shared suffix state is entered from several parents, each with
        # its own (non-negative) increment; enumeration from every prefix must
        # still reconstruct the exact offsets.
        items = [
            (b"a/suf/data", 100),
            (b"b/suf/data", 250),
            (b"c/suf/data", 999),
        ]
        idx = OffsetIndex.build(items)
        handles = [idx.find_state(prefix + b"/suf")
                   for prefix in (b"a", b"b", b"c")]
        # The suffix state is physically shared across all three branches.
        self.assertEqual(len({id(h) for h in handles}), 1)
        for prefix, (_, expected) in zip((b"a", b"b", b"c"), items):
            self.assertEqual(
                list(idx.items(prefix + b"/suf")),
                [(prefix + b"/suf/data", expected)],
            )
        # Entering increments differ but stay non-negative.
        root = idx._root
        increments = [root.edges[b].delta for b in (ord("a"), ord("b"), ord("c"))]
        self.assertEqual(len(set(increments)), 3)
        self.assertTrue(all(d >= 0 for d in increments))


class TestInvariantsAndFuzz(unittest.TestCase):
    def test_non_negative_weights_handcrafted(self):
        items = [
            (b"", 50),
            (b"a", 10),
            (b"ab", 10),
            (b"az", 99),
            (b"b", 11),
        ]
        idx = OffsetIndex.build(items)
        assert_non_negative(self, idx)
        assert_earliest_push(self, items)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "i.json")
            idx.save(path)
            assert_non_negative(self, OffsetIndex.load(path))

    def test_empty_index(self):
        idx = OffsetIndex.build([])
        self.assertEqual(len(idx), 0)
        self.assertEqual(list(idx.items()), [])
        self.assertIsNone(idx.get(b"x"))
        self.assertIsNotNone(idx.find_state(b""))
        self.assertEqual(idx.state_count(), 1)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "empty.json")
            idx.save(path)
            loaded = OffsetIndex.load(path)
            self.assertEqual(len(loaded), 0)
            self.assertEqual(list(loaded.items()), [])
            self.assertEqual(loaded.state_count(), 1)
            self.assertEqual(loaded.get(b""), None)

    def test_zero_offsets(self):
        items = [(b"k", 0), (b"kk", 0), (b"z", 0)]
        idx = OffsetIndex.build(items)
        for key, offset in items:
            self.assertEqual(idx.get(key), offset)
        assert_non_negative(self, idx)

    def test_input_validation(self):
        idx = OffsetIndex()
        idx.add(b"a", 1)
        with self.assertRaises(ValueError):
            idx.add(b"a", 2)  # duplicate
        with self.assertRaises(ValueError):
            idx.add(b"`", 1)  # out of order
        with self.assertRaises(TypeError):
            idx.add("a", 1)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            idx.add(b"b", -1)
        with self.assertRaises(ValueError):
            idx.add(b"b", 1.5)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            idx.add(b"b", True)  # bool is not accepted
        idx.finish()
        with self.assertRaises(ValueError):
            idx.add(b"c", 3)

    def test_randomized_matches_reference(self):
        rng = random.Random(20261203)
        alphabet = (0, 1, 2)
        for trial in range(40):
            n = rng.randint(1, 60)
            keys = set()
            while len(keys) < n:
                length = rng.randint(0, 6)
                keys.add(bytes(rng.choice(alphabet) for _ in range(length)))
            ordered = sorted(keys)
            style = rng.choice(("monotone", "random", "constant_shift", "zeros"))
            if style == "monotone":
                offsets = [rng.randint(0, 5) + i * rng.randint(0, 7)
                           for i in range(n)]
            elif style == "random":
                offsets = [rng.randint(0, 10_000) for _ in range(n)]
            elif style == "zeros":
                offsets = [0] * n
            else:
                shift = rng.randint(0, 500)
                offsets = [rng.randint(0, 20) + (shift if k[:1] == b"\x02" else 0)
                           for k in ordered]
            items = list(zip(ordered, offsets))

            idx = OffsetIndex.build(items)

            # 1. Every stored lookup is exact.
            for key, offset in items:
                self.assertEqual(idx.get(key), offset, (trial, key))
            # 2. Enumeration is complete and byte-sorted.
            self.assertEqual(list(idx.items()), items, trial)
            # 3. Minimality against the independent reference implementation.
            self.assertEqual(
                idx.state_count(),
                reference_minimized_state_count(items),
                trial,
            )
            # 4. All increments/tails non-negative, minima pushed earliest.
            assert_non_negative(self, idx)
            assert_earliest_push(self, items)

            # 5. Round-trip preserves everything.
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, "fuzz.json")
                idx.save(path)
                loaded = OffsetIndex.load(path)
                for key, offset in items:
                    self.assertEqual(loaded.get(key), offset, (trial, key))
                self.assertEqual(list(loaded.items()), items, trial)
                self.assertEqual(loaded.state_count(), idx.state_count(), trial)
                assert_non_negative(self, loaded)


if __name__ == "__main__":
    unittest.main(verbosity=2)

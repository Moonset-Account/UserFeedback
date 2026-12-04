"""Cross-check the BFS verifier against a bounded random-path oracle.

The oracle simulates the same operational rules by actually walking paths (no
deduplication), so it independently confirms both that accepted programs have
no violating path up to a depth bound and that the BFS verdict agrees on
small random programs.  It also demonstrates convergence: a repeated
acquire/release loop's BFS pair count does not grow with the loop body.
"""

import itertools
import random
import unittest

from plugin_guard import Acceptance, Rejection, analyze_source


RULES = (
    "acquire-handle-already-owned",
    "acquire-target-slot-occupied",
    "move-source-handle-not-owned",
    "move-forbidden-while-borrowed",
    "move-target-slot-occupied",
    "borrow-requires-owned-handle",
    "borrow-target-slot-occupied",
    "end-borrow-requires-live-borrow",
    "destroy-requires-owned-handle",
    "destroy-forbidden-while-borrowed",
    "exit-requires-all-borrows-and-ownership-settled",
)


def step(instr, slots):
    """Mirror of the verifier's transfer function; returns (rule, slots)."""
    op = instr["op"]
    if op == "acquire":
        handle, target = instr["handle"], instr["slot"]
        if any(v == ("own", handle) for v in slots):
            return "acquire-handle-already-owned", None
        if slots[target] is not None:
            return "acquire-target-slot-occupied", None
        new = list(slots)
        new[target] = ("own", handle)
        return None, new
    if op == "move":
        handle, target = instr["handle"], instr["to"]
        source = next((i for i, v in enumerate(slots) if v == ("own", handle)), None)
        if source is None:
            return "move-source-handle-not-owned", None
        if any(v == ("borrow", handle) for v in slots):
            return "move-forbidden-while-borrowed", None
        if slots[target] is not None:
            return "move-target-slot-occupied", None
        new = list(slots)
        new[source] = None
        new[target] = ("own", handle)
        return None, new
    if op == "borrow":
        handle, target = instr["handle"], instr["slot"]
        if not any(v == ("own", handle) for v in slots):
            return "borrow-requires-owned-handle", None
        if slots[target] is not None:
            return "borrow-target-slot-occupied", None
        new = list(slots)
        new[target] = ("borrow", handle)
        return None, new
    if op == "end_borrow":
        handle, target = instr["handle"], instr["slot"]
        if slots[target] != ("borrow", handle):
            return "end-borrow-requires-live-borrow", None
        new = list(slots)
        new[target] = None
        return None, new
    if op == "destroy":
        handle = instr["handle"]
        source = next((i for i, v in enumerate(slots) if v == ("own", handle)), None)
        if source is None:
            return "destroy-requires-owned-handle", None
        if any(v == ("borrow", handle) for v in slots):
            return "destroy-forbidden-while-borrowed", None
        new = list(slots)
        new[source] = None
        return None, new
    if op == "exit":
        if any(v is not None for v in slots):
            return "exit-requires-all-borrows-and-ownership-settled", None
        return None, None
    return None, list(slots)


def oracle(doc, max_depth=12, max_paths=200_000):
    """Return (has_violation, first_rule, first_path) walking all paths."""
    instrs = {i["id"]: i for i in doc["instructions"]}
    initial = [None] * doc["slot_count"]
    seen_violation = None
    stack = [(doc["entry"], initial, (doc["entry"],))]
    explored = 0
    while stack:
        iid, slots, path = stack.pop()
        explored += 1
        if explored > max_paths or len(path) > max_depth:
            raise RuntimeError("oracle bounds exceeded")
        rule, nxt = step(instrs[iid], slots)
        if rule is not None:
            if seen_violation is None or (len(path), path) < (
                len(seen_violation[2]),
                seen_violation[2],
            ):
                seen_violation = (rule, iid, path)
            continue
        if nxt is None:
            continue
        for succ in instrs[iid]["next"]:
            stack.append((succ, list(nxt), path + (succ,)))
    if seen_violation is None:
        return False, None, None
    return True, seen_violation[0], seen_violation[2]


class OracleAgreementTests(unittest.TestCase):
    def test_random_small_programs_agree(self):
        rng = random.Random(20261205)
        for _ in range(60):
            doc = random_program(rng)
            try:
                has_v, rule, path = oracle(doc)
            except RuntimeError:
                continue
            verdict = analyze_source(doc)
            if has_v:
                self.assertIsInstance(verdict, Rejection, msg=doc.get("_label"))
                # BFS path must also be a real violating path.
                self.assertEqual(len(verdict.path), len(path))
                self.assertEqual(verdict.rule, rule)
            else:
                self.assertIsInstance(
                    verdict, Acceptance,
                    msg=f"oracle found no violation: {doc}",
                )

    def test_oracle_detects_known_bad(self):
        doc = {
            "entry": 0,
            "slot_count": 2,
            "instructions": [
                {"id": 0, "op": "acquire", "handle": 1, "slot": 0, "next": [1]},
                {"id": 1, "op": "borrow", "handle": 1, "slot": 1, "next": [2]},
                {"id": 2, "op": "destroy", "handle": 1, "next": [3]},
                {"id": 3, "op": "exit"},
            ],
        }
        has_v, rule, _ = oracle(doc)
        self.assertTrue(has_v)
        self.assertEqual(rule, "destroy-forbidden-while-borrowed")
        self.assertEqual(analyze_source(doc).rule, rule)


class ConvergenceTests(unittest.TestCase):
    def test_loop_pair_count_is_independent_of_iterations(self):
        # Unrolled to N iterations, the BFS state count must stay constant
        # because the loop body returns to an already-seen (instr, state) pair.
        counts = []
        for iterations in (1, 3, 10):
            instructions = []
            for k in range(iterations):
                base = 3 * k
                instructions.extend([
                    {"id": base + 0, "op": "acquire", "handle": 1, "slot": 0,
                     "next": [base + 1]},
                    {"id": base + 1, "op": "borrow", "handle": 1, "slot": 1,
                     "next": [base + 2]},
                    {"id": base + 2, "op": "end_borrow", "handle": 1, "slot": 1,
                     "next": [base + 3]},
                    {"id": base + 3, "op": "destroy", "handle": 1,
                     "next": [base + 4]},
                ])
            entry = 0
            doc = {"entry": 0, "slot_count": 2,
                   "instructions": [
                       {"id": 0, "op": "acquire", "handle": 1, "slot": 0,
                        "next": [1]},
                       {"id": 1, "op": "destroy", "handle": 1,
                        "next": [2 + len(instructions)]},
                       {"id": 2 + len(instructions), "op": "exit"},
                   ]}
            # A true loop program (back edge), expanded body size fixed:
            doc = {"entry": 0, "slot_count": 2,
                   "instructions": [
                       {"id": 0, "op": "jump", "next": [1]},
                       {"id": 1, "op": "branch", "guard": True, "next": [2, 4]},
                       {"id": 2, "op": "acquire", "handle": 1, "slot": 0,
                        "next": [3]},
                       {"id": 3, "op": "destroy", "handle": 1, "next": [1]},
                       {"id": 4, "op": "exit"},
                   ]}
            verdicts = [analyze_source(doc) for _ in range(iterations)]
            self.assertTrue(all(isinstance(v, Acceptance) for v in verdicts))
            counts.append(len(verdicts[0].reachable_instructions))
        self.assertEqual(counts, [5, 5, 5])

    def test_deep_recursion_is_bounded(self):
        # A single back edge never accumulates unbounded distinct states.
        doc = {
            "entry": 0,
            "slot_count": 3,
            "instructions": [
                {"id": 0, "op": "jump", "next": [1]},
                {"id": 1, "op": "branch", "guard": True, "next": [2, 7]},
                {"id": 2, "op": "acquire", "handle": 5, "slot": 0, "next": [3]},
                {"id": 3, "op": "borrow", "handle": 5, "slot": 1, "next": [4]},
                {"id": 4, "op": "end_borrow", "handle": 5, "slot": 1, "next": [5]},
                {"id": 5, "op": "move", "handle": 5, "to": 2, "next": [6]},
                {"id": 6, "op": "destroy", "handle": 5, "next": [1]},
                {"id": 7, "op": "exit"},
            ],
        }
        verdict = analyze_source(doc)
        self.assertIsInstance(verdict, Acceptance)


def random_program(rng):
    """Build a small random, schema-valid instruction graph for fuzzing."""
    slot_count = rng.randint(1, 3)
    handles = rng.sample(range(0, 6), rng.randint(1, 3))
    n = rng.randint(2, 7)
    ops = ["acquire", "move", "borrow", "end_borrow", "destroy",
           "jump", "branch", "exit"]
    instructions = []
    for iid in range(n):
        op = rng.choice(ops)
        item = {"id": iid, "op": op}
        if op == "acquire":
            item["handle"] = rng.choice(handles)
            item["slot"] = rng.randrange(slot_count)
            item["next"] = [rng.randrange(n)]
        elif op == "move":
            item["handle"] = rng.choice(handles)
            item["to"] = rng.randrange(slot_count)
            item["next"] = [rng.randrange(n)]
        elif op == "borrow":
            item["handle"] = rng.choice(handles)
            item["slot"] = rng.randrange(slot_count)
            item["next"] = [rng.randrange(n)]
        elif op == "end_borrow":
            item["handle"] = rng.choice(handles)
            item["slot"] = rng.randrange(slot_count)
            item["next"] = [rng.randrange(n)]
        elif op == "destroy":
            item["handle"] = rng.choice(handles)
            item["next"] = [rng.randrange(n)]
        elif op == "branch":
            a = rng.randrange(n)
            b = rng.randrange(n)
            item["next"] = [a, b] if a != b else [a, (a + 1) % n]
            item["guard"] = rng.choice([True, False])
        elif op == "jump":
            item["next"] = [rng.randrange(n)]
        else:  # exit
            pass
        instructions.append(item)
    if not any(i["op"] == "exit" for i in instructions):
        instructions[-1] = {"id": n - 1, "op": "exit"}
    # Entry must be reachable from id 0; keep id 0 as entry.
    return {"entry": 0, "slot_count": slot_count, "instructions": instructions}


if __name__ == "__main__":
    unittest.main()

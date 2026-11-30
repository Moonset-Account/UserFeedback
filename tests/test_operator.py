import unittest

import helpers  # noqa: F401  (sys.path bootstrap for python -I)
from balance import (
    INF,
    NEG_INF,
    IntegerInterval,
    Summary,
    concat,
    decode_summary,
    encode_summary,
    evaluate,
    identity,
    leaf_summary,
    preimage,
)
from balance.interval import EMPTY_INTERVAL


class LeafSummaryTests(unittest.TestCase):
    def test_add_saturates(self):
        s = leaf_summary({"op": "add", "c": 5, "lo": 0, "hi": 10})
        self.assertEqual(evaluate(s, 3), 8)
        self.assertEqual(evaluate(s, -100), 0)   # clamped to lower endpoint
        self.assertEqual(evaluate(s, 100), 10)   # clamped to upper endpoint

    def test_sub_is_constant_minus_current(self):
        # f(x) = clamp(10 - x, 0, 20)
        s = leaf_summary({"op": "sub", "c": 10, "lo": 0, "hi": 20})
        self.assertEqual(evaluate(s, 4), 6)
        self.assertEqual(evaluate(s, 100), 0)    # 10 - 100 -> clamp
        self.assertEqual(evaluate(s, -100), 20)  # 10 + 100 -> clamp

    def test_reset_is_constant(self):
        s = leaf_summary({"op": "reset", "c": 99, "lo": 0, "hi": 10})
        self.assertEqual(s, Summary(1, 10, 10, 10))
        for x in (-10**50, -1, 0, 7, 10**50):
            self.assertEqual(evaluate(s, x), 10)

    def test_invalid_rows(self):
        with self.assertRaises(ValueError):
            leaf_summary({"op": "mul", "c": 1, "lo": 0, "hi": 1})
        with self.assertRaises(ValueError):
            leaf_summary({"op": "add", "c": 1, "lo": 5, "hi": 4})
        with self.assertRaises(TypeError):
            leaf_summary({"op": "add", "c": 1.5, "lo": 0, "hi": 1})
        with self.assertRaises(ValueError):
            leaf_summary({"op": "add", "lo": 0, "hi": 1})


class ConcatTests(unittest.TestCase):
    def test_identity_laws(self):
        s = leaf_summary({"op": "add", "c": 3, "lo": -5, "hi": 5})
        self.assertEqual(concat(identity(), s), s)
        self.assertEqual(concat(s, identity()), s)
        self.assertEqual(identity(), Summary(1, 0, NEG_INF, INF))

    def test_two_adds_compose_like_rowwise_execution(self):
        a = leaf_summary({"op": "add", "c": 5, "lo": -100, "hi": 100})
        b = leaf_summary({"op": "add", "c": -2, "lo": -10, "hi": 10})
        merged = concat(a, b)
        for x in (-50, -7, 0, 6, 40):
            self.assertEqual(evaluate(merged, x), evaluate(b, evaluate(a, x)))
        # x + 5 (image clamped to [-100,100]) then - 2 with bounds [-10, 10]:
        # the second clamp reaches both endpoints, so the merged image stays
        # exactly [-10, 10].
        self.assertEqual(merged, Summary(1, 3, -10, 10))

    def test_sign_flip_chain(self):
        # negate twice with different clamps; sign must end positive again.
        a = leaf_summary({"op": "sub", "c": 0, "lo": -8, "hi": 8})
        b = leaf_summary({"op": "sub", "c": 0, "lo": -3, "hi": 3})
        merged = concat(a, b)
        self.assertEqual(merged.sign, 1)
        for x in range(-20, 21):
            self.assertEqual(evaluate(merged, x), evaluate(b, evaluate(a, x)))

    def test_reset_in_middle_discards_prior_state(self):
        a = leaf_summary({"op": "add", "c": 1000, "lo": -5, "hi": 5})
        r = leaf_summary({"op": "reset", "c": 2, "lo": 0, "hi": 9})
        b = leaf_summary({"op": "sub", "c": 10, "lo": 0, "hi": 9})
        merged = concat(concat(a, r), b)
        for x in range(-20, 21):
            expected = evaluate(b, evaluate(r, evaluate(a, x)))
            self.assertEqual(evaluate(merged, x), expected)
        # Constant result independent of x (reset wiped the state).
        self.assertEqual(merged.lo, merged.hi)

    def test_concat_rejects_bad_types(self):
        with self.assertRaises(TypeError):
            concat(identity(), (1, 0, NEG_INF, INF))


class WideIntegerTests(unittest.TestCase):
    def test_arbitrary_precision_preserved(self):
        huge = 10**120
        s = leaf_summary({"op": "add", "c": huge, "lo": -huge, "hi": huge * 2})
        self.assertEqual(evaluate(s, huge), 2 * huge)
        merged = concat(s, s)
        # First pass: huge + huge = 2*huge (exactly the upper bound).
        # Second pass would give 3*huge but must saturate back to 2*huge.
        self.assertEqual(evaluate(merged, huge), 2 * huge)
        # An unsaturated interior value keeps full precision end to end.
        self.assertEqual(evaluate(merged, 0), 2 * huge)

    def test_no_float_infinity_in_summary(self):
        s = identity()
        self.assertNotIsInstance(s.lo, float)
        self.assertNotIsInstance(s.hi, float)


class SerialisationTests(unittest.TestCase):
    def test_roundtrip(self):
        s = concat(
            leaf_summary({"op": "sub", "c": -7, "lo": -11, "hi": 13}),
            leaf_summary({"op": "add", "c": 2, "lo": -100, "hi": 100}),
        )
        payload = encode_summary(s)
        self.assertEqual(set(payload), {"sign", "c", "lo", "hi"})
        self.assertEqual(decode_summary(payload), s)
        # Endpoints may be infinity sentinels once a summary leaves them open.
        wide = concat(
            leaf_summary({"op": "add", "c": 0, "lo": -5, "hi": 5}),
            leaf_summary({"op": "add", "c": 100, "lo": -1000, "hi": 1000}),
        )
        self.assertEqual(decode_summary(encode_summary(wide)), wide)

    def test_identity_roundtrip(self):
        payload = encode_summary(identity())
        self.assertEqual(payload["lo"], "-inf")
        self.assertEqual(payload["hi"], "+inf")
        self.assertEqual(decode_summary(payload), identity())


class PreimageHandCalculatedTests(unittest.TestCase):
    def test_monotone_increasing_partial_band(self):
        # f(x) = clamp(x + 10, 0, 100); want outputs in [20, 30] -> x in [10, 20]
        s = leaf_summary({"op": "add", "c": 10, "lo": 0, "hi": 100})
        self.assertEqual(preimage(s, 20, 30), IntegerInterval(10, 20))

    def test_monotone_decreasing_partial_band(self):
        # f(x) = clamp(100 - x, 0, 100); want [20, 30] -> x in [70, 80]
        s = leaf_summary({"op": "sub", "c": 100, "lo": 0, "hi": 100})
        self.assertEqual(preimage(s, 20, 30), IntegerInterval(70, 80))

    def test_tail_inputs_included_when_saturating_on_endpoint(self):
        s = leaf_summary({"op": "add", "c": 10, "lo": 0, "hi": 100})
        # Everything <= -10 saturates onto lo = 0.
        self.assertEqual(preimage(s, 0, 0), IntegerInterval(NEG_INF, -10))
        # Everything >= 90 saturates onto hi = 100.
        self.assertEqual(preimage(s, 100, 100), IntegerInterval(90, INF))
        # Band that reaches both endpoints spans the whole integer line.
        self.assertEqual(preimage(s, 0, 100), IntegerInterval(NEG_INF, INF))

    def test_decreasing_tails(self):
        s = leaf_summary({"op": "sub", "c": 100, "lo": 0, "hi": 100})
        # f = clamp(100-x,0,100): x >= 100 -> 0 (upper tail); x <= 0 -> 100 (lower tail).
        self.assertEqual(preimage(s, 0, 0), IntegerInterval(100, INF))
        self.assertEqual(preimage(s, 100, 100), IntegerInterval(NEG_INF, 0))

    def test_unreachable_target_is_empty(self):
        s = leaf_summary({"op": "reset", "c": 5, "lo": 5, "hi": 5})
        self.assertIs(preimage(s, 6, 9), EMPTY_INTERVAL)
        self.assertEqual(preimage(s, 5, 5), IntegerInterval(NEG_INF, INF))

    def test_domain_intersection(self):
        s = leaf_summary({"op": "add", "c": 10, "lo": 0, "hi": 100})
        # Domain reaches into the lower saturated tail x in (-inf, -10].
        domain = IntegerInterval(-20, 15)
        self.assertEqual(preimage(s, 0, 0, domain), IntegerInterval(-20, -10))
        self.assertEqual(preimage(s, 20, 30, domain), IntegerInterval(10, 15))
        # Narrower domain excludes every output-0 start entirely.
        self.assertIs(
            preimage(s, 0, 0, IntegerInterval(-5, 15)), EMPTY_INTERVAL
        )
        self.assertIs(preimage(s, 90, 100, domain), EMPTY_INTERVAL)

    def test_bad_targets(self):
        s = identity()
        with self.assertRaises(ValueError):
            preimage(s, 5, 4)
        with self.assertRaises(TypeError):
            preimage(s, 0.0, 4)


if __name__ == "__main__":
    unittest.main()

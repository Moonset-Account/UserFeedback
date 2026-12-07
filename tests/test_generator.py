"""Tests for AffineGenerator jump-ahead and direct state recovery."""

from __future__ import annotations

import unittest

from lcg_substreams import AffineGenerator, Substream


def naive_states(generator: AffineGenerator, count: int) -> list[int]:
    """Independent oracle: walk the recurrence one step at a time."""
    states = [generator.seed]
    for _ in range(count):
        states.append((generator.multiplier * states[-1] + generator.increment) % generator.modulus)
    return states


def orbit_oracle(generator: AffineGenerator) -> tuple[int, int, list[int]]:
    """Return (pre_period, period, states) by brute force over a small modulus."""
    seen: dict[int, int] = {}
    states: list[int] = []
    x = generator.seed
    while x not in seen:
        seen[x] = len(states)
        states.append(x)
        x = (generator.multiplier * x + generator.increment) % generator.modulus
    return seen[x], len(states) - seen[x], states


class JumpAheadTests(unittest.TestCase):
    def test_small_jumps_match_naive_walk_for_coprime_and_non_coprime(self) -> None:
        cases = [
            # multiplier - 1 = 4, invertible modulo 11
            (5, 3, 11, 1),
            # multiplier - 1 = 25, not invertible modulo 100
            (26, 7, 100, 3),
            # modulus not prime and multiplier degenerate
            (2, 0, 64, 5),
            # multiplier 0 collapses to a fixed point
            (0, 9, 17, 4),
            # multiplier 1 with non-invertible increment (pure translation)
            (1, 10, 100, 7),
            # large non-prime modulus, non-coprime stride factors
            (123456789, 987654321, 2 ** 61 - 1, 12345),
        ]
        for multiplier, increment, modulus, seed in cases:
            with self.subTest(modulus=modulus, multiplier=multiplier):
                g = AffineGenerator(multiplier, increment, modulus, seed)
                states = naive_states(g, 40)
                for step in range(41):
                    self.assertEqual(g.state_at(step), states[step])

    def test_composition_law_holds(self) -> None:
        g = AffineGenerator(26, 7, 100, 3)
        for left in range(0, 30):
            for right in range(0, 30):
                self.assertEqual(g.state_at(left + right), g.advance(g.state_at(left), right))
                self.assertEqual(g.advance(g.advance(g.seed, left), right), g.state_at(left + right))

    def test_huge_step_matches_brute_force_orbit_on_small_modulus(self) -> None:
        # Prime modulus, invertible multiplier: the orbit is purely periodic.
        g = AffineGenerator(13, 5, 97, 1)
        pre, period, states = orbit_oracle(g)
        self.assertEqual(pre, 0)
        huge = 10 ** 40 + 123456789
        expected = states[huge % period]
        self.assertEqual(g.state_at(huge), expected)

    def test_huge_step_with_rho_orbit_on_composite_modulus(self) -> None:
        for multiplier, increment, modulus, seed in [
            (26, 7, 100, 3),
            (2, 3, 64, 41),
            (40, 30, 256, 200),
            (7, 0, 81, 50),
        ]:
            with self.subTest(modulus=modulus, multiplier=multiplier):
                g = AffineGenerator(multiplier, increment, modulus, seed)
                pre, period, states = orbit_oracle(g)
                for digits in (1, 2, 5, 20, 40):
                    huge = int("9" * digits)
                    if huge < pre:
                        expected = states[huge]
                    else:
                        expected = states[pre + (huge - pre) % period]
                    self.assertEqual(g.state_at(huge), expected, msg=f"step=9*{digits}")

    def test_jump_coefficients_identity_and_zero(self) -> None:
        g = AffineGenerator(26, 7, 100, 3)
        self.assertEqual(g.jump_coefficients(0), (1, 0))
        a, c = g.jump_coefficients(7)
        self.assertEqual((a * g.seed + c) % 100, g.state_at(7))
        self.assertEqual((a * 55 + c) % 100, g.advance(55, 7))

    def test_seed_override_matches_explicit_origin(self) -> None:
        g = AffineGenerator(11, 4, 97, 0)
        for origin in (0, 1, 55, 96):
            for step in (0, 1, 9, 10 ** 30):
                self.assertEqual(
                    g.state_at(step, seed=origin),
                    g.advance(origin, step),
                )

    def test_negative_and_non_integer_arguments_rejected(self) -> None:
        g = AffineGenerator(1, 1, 7, 0)
        with self.assertRaises(ValueError):
            g.state_at(-1)
        with self.assertRaises(ValueError):
            g.jump_coefficients(-1)
        with self.assertRaises(TypeError):
            g.state_at(3.0)  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            g.state_at("3")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            AffineGenerator(1, 1, 0, 0)

    def test_huge_steps_on_large_composite_modulus_vs_matrix_oracle(self) -> None:
        # Independent oracle: exponentiate the full 2x2 matrix [[m, c], [0, 1]]
        # with ordinary matrix multiplication (reduced mod modulus every step,
        # multiplication and addition only - no modular inverse anywhere, so
        # this is valid in the non-invertible setting), then apply it to the
        # seed.  Structurally different from the library's scalar affine merge.
        cases = [
            (2, 3, 2 ** 64, 41),
            (0x5DEECE66D, 0xB, 2 ** 48, 123456789),
            (123456789, 987654321, 10 ** 30 + 57, 42),
        ]
        steps = [0, 1, 2, 17, 10 ** 20, 10 ** 40, 10 ** 60 + 12345]

        def multiply(
            left: tuple[int, int, int, int],
            right: tuple[int, int, int, int],
            modulus: int,
        ) -> tuple[int, int, int, int]:
            la, lb, lc, ld = left
            ra, rb, rc, rd = right
            return (
                (la * ra + lb * rc) % modulus,
                (la * rb + lb * rd) % modulus,
                (lc * ra + ld * rc) % modulus,
                (lc * rb + ld * rd) % modulus,
            )

        def matrix_power(
            multiplier: int, increment: int, steps: int, modulus: int
        ) -> tuple[int, int]:
            result = (1 % modulus, 0, 0, 1)
            base = (multiplier % modulus, increment % modulus, 0, 1)
            n = steps
            while n:
                if n & 1:
                    result = multiply(result, base, modulus)
                base = multiply(base, base, modulus)
                n >>= 1
            return result[0], result[1]

        # Pure translation (multiplier == 1): x(n) == seed + n*increment, an
        # independent closed form that needs no exponentiation at all.
        h = AffineGenerator(1, 10 ** 20, 10 ** 30, 7)
        for step in steps:
            self.assertEqual(h.state_at(step), (h.seed + step * h.increment) % h.modulus)

        for multiplier, increment, modulus, seed in cases:
            g = AffineGenerator(multiplier, increment, modulus, seed)
            m = g.multiplier
            c = g.increment
            for step in steps:
                with self.subTest(modulus=modulus, step=step):
                    coeff_a, coeff_c = matrix_power(m, c, step, modulus)
                    self.assertEqual(g.state_at(step), (coeff_a * g.seed + coeff_c) % modulus)

    def test_parameters_normalised(self) -> None:
        g = AffineGenerator(-1, -1, 7, 20)
        self.assertEqual(g.parameters, (6, 6, 7, 6))
        self.assertEqual(AffineGenerator(6, 6, 7, 6).parameters, g.parameters)


class RecurrenceMatchesSequentialSubstreamTests(unittest.TestCase):
    def test_substream_values_equal_naive_walk(self) -> None:
        g = AffineGenerator(26, 7, 100, 3)
        states = naive_states(g, 700)
        for start, step, length in [(0, 1, 10), (7, 5, 20), (13, 97, 3), (400, 60, 5)]:
            with self.subTest(start=start, step=step):
                s = Substream(g, start, step, length)
                for i, value in enumerate(s):
                    self.assertEqual(value, states[start + step * i])


if __name__ == "__main__":
    unittest.main()

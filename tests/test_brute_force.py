"""Cross-check exact evidence against an independent brute-force oracle.

The oracle enumerates every joint configuration of source draws and gear
drawals explicitly, without sharing any code with the implementation under
test beyond the model objects.
"""

import itertools
import random
import unittest
from fractions import Fraction

from forensic_origin import EvidenceModel, Segment, Source


def brute_force(sources, segments, gear_prior, gear_records):
    """Return (shared, independent) by full enumeration."""

    gears = sorted(gear_prior)
    sessions = sorted({segment.session_id for segment in segments})
    symbol_prob = {}
    for source in sources:
        for gear, row in source.tables.items():
            for symbol, probability in row.items():
                symbol_prob[(source.name, gear, symbol)] = probability

    def obs_prob(source, gear, observation):
        if observation is None:
            return sum(
                symbol_prob.get((source.name, gear, symbol), Fraction(0))
                for symbol in _all_symbols
            )
        if isinstance(observation, str):
            return symbol_prob.get((source.name, gear, observation), Fraction(0))
        return sum(
            symbol_prob.get((source.name, gear, symbol), Fraction(0))
            for symbol in observation
        )

    _all_symbols = sorted(
        {symbol for source in sources for row in source.tables.values() for symbol in row}
    )

    def gear_weight(session):
        if session in gear_records:
            return {gear_records[session]: Fraction(1)}
        return {g: Fraction(str(w)) for g, w in gear_prior.items()}

    # Shared: sum over source, then over all gear assignments for sessions.
    shared = Fraction(0)
    for source in sources:
        source_term = Fraction(0)
        for assignment in itertools.product(gears, repeat=len(sessions)):
            weight = Fraction(1)
            likelihood = Fraction(1)
            for session, gear in zip(sessions, assignment):
                weight *= gear_weight(session).get(gear, Fraction(0))
                for segment in segments:
                    if segment.session_id == session:
                        likelihood *= obs_prob(source, gear, segment.observation)
            source_term += weight * likelihood
        shared += source.prior * source_term

    # Independent: sum over gear assignments and per-segment source draws.
    independent = Fraction(0)
    for assignment in itertools.product(gears, repeat=len(sessions)):
        weight = Fraction(1)
        per_session = Fraction(1)
        for session, gear in zip(sessions, assignment):
            weight *= gear_weight(session).get(gear, Fraction(0))
            likelihood = Fraction(1)
            for segment in segments:
                if segment.session_id == session:
                    # source is drawn independently for each segment
                    likelihood *= sum(
                        (
                            source.prior * obs_prob(source, gear, segment.observation)
                            for source in sources
                        ),
                        Fraction(0),
                    )
            per_session *= likelihood
        independent += weight * per_session

    return shared, independent


class BruteForceTests(unittest.TestCase):
    def _check(self, sources, segments, gear_prior=None, gear_records=None):
        if gear_prior is None:
            gears = sorted({gear for source in sources for gear in source.tables})
            gear_prior = {gear: Fraction(1, len(gears)) for gear in gears}
        expected = brute_force(sources, segments, gear_prior, gear_records or {})
        model = EvidenceModel(
            sources, segments, gear_prior=gear_prior, gear_records=gear_records
        )
        self.assertEqual(model.shared_evidence(), expected[0])
        self.assertEqual(model.independent_evidence(), expected[1])
        self.assertEqual(model.shared_evidence() / model.independent_evidence(),
                         expected[0] / expected[1])

    def test_small_fixed_model(self):
        sources = [
            Source("A", "2/5", {"g1": {"x": "1/3", "y": "2/3"}, "g2": {"x": "2/3", "y": "1/3"}}),
            Source("B", "1/5", {"g1": {"x": "1/2", "y": "1/2"}, "g2": {"x": "1/4", "y": "3/4"}}),
            Source("unknown", "2/5", {"g1": {"x": "1/4", "y": "3/4"}, "g2": {"x": "3/4", "y": "1/4"}}),
        ]
        self._check(
            sources,
            [Segment("s1", "p1", "x"), Segment("s2", "p1", None), Segment("s3", "p2", "y")],
        )

    def test_non_uniform_gear_prior_and_records(self):
        sources = [
            Source("A", "1/2", {"lo": {"x": "1/2", "y": "1/2"}, "hi": {"x": "1/5", "y": "4/5"}}),
            Source("B", "1/2", {"lo": {"x": "3/4", "y": "1/4"}, "hi": {"x": "1/3", "y": "2/3"}}),
        ]
        self._check(
            sources,
            [
                Segment("s1", "p1", frozenset({"x", "y"})),
                Segment("s2", "p2", "x"),
                Segment("s3", "p3", "y"),
            ],
            gear_prior={"lo": "3/5", "hi": "2/5"},
            gear_records={"p2": "hi"},
        )

    def test_random_models(self):
        rng = random.Random(20261203)
        for trial in range(60):
            gears = ["g0", "g1", "g2"][: rng.randint(1, 3)]
            symbols = ["x", "y", "z"][: rng.randint(1, 3)]
            k_sources = rng.randint(1, 3)
            sources = []
            priors = self._random_parts(rng, k_sources, 6)
            for index in range(k_sources):
                tables = {}
                for gear in gears:
                    parts = self._random_parts(rng, len(symbols), 6)
                    tables[gear] = dict(zip(symbols, parts))
                name = "unknown" if index == k_sources - 1 else "S%d" % index
                sources.append(Source(name, priors[index], tables))
            k_sessions = rng.randint(1, 3)
            segments = []
            for session_index in range(k_sessions):
                for seg_index in range(rng.randint(1, 3)):
                    symbol = rng.choice(symbols + [None])
                    segments.append(
                        Segment(
                            f"s{session_index}_{seg_index}",
                            f"p{session_index}",
                            symbol,
                        )
                    )
            gear_prior = None
            if rng.random() < 0.5:
                parts = self._random_parts(rng, len(gears), 6)
                gear_prior = dict(zip(gears, parts))
            records = None
            if rng.random() < 0.4:
                records = {f"p{rng.randrange(k_sessions)}": rng.choice(gears)}

            # Skip trials whose independent evidence is zero: the ratio is
            # undefined there and is covered by the dedicated error test.
            probes = brute_force(sources, segments, gear_prior or {
                g: Fraction(1, len(gears)) for g in gears
            }, records or {})
            if probes[1] == 0:
                continue
            self._check(sources, segments, gear_prior=gear_prior, gear_records=records)

    @staticmethod
    def _random_parts(rng, count, denominator):
        """Return ``count`` non-negative fractions summing exactly to one."""

        numerators = [rng.randint(0, denominator) for _ in range(count - 1)]
        total = sum(numerators)
        if total > denominator:
            scale = denominator / total
            numerators = [int(n * scale) for n in numerators]
        last = denominator - sum(numerators)
        parts = [Fraction(n, denominator) for n in numerators] + [Fraction(last, denominator)]
        if any(p < 0 for p in parts):
            raise AssertionError("bad random partition")
        return parts


if __name__ == "__main__":
    unittest.main()

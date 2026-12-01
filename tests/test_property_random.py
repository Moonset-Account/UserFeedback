"""Deterministic randomized round-trip property tests.

For each fixed seed we generate a random three-media batch with known integer
ground truth (random rounding modes/granularities, offset intervals containing
the truth offset, random tool rule pairs, sparse missing rows), emit the
observations through the same rounding/offset pipeline, and assert:

1. the generated ground-truth assignment itself verifies against the batch
   (the generator and the solver's link semantics agree);
2. the solver finds the single asserted candidate feasible and its returned
   integer witness independently re-verifies every observation.

No randomness is unbounded and no network/external data is involved.
"""

import random
import unittest

from forensic_ts import (
    Anchor,
    Batch,
    CopyTool,
    Explanation,
    Field,
    Interval,
    MediumProfile,
    Observation,
    RuleKind,
    RoundingMode,
    RoundingSpec,
    Witness,
    solve_batch,
    verify_explanation,
)
from forensic_ts.synthetic import R0

MODES = [RoundingMode.EXACT, RoundingMode.FLOOR, RoundingMode.CEIL, RoundingMode.ROUND]
GRANULARITIES = [1, 2, 3, 4, 5, 10, 30]
RULES = [RuleKind.PRESERVE, RuleKind.TRANSFER_START, RuleKind.TRANSFER_END]
SEEDS = range(60)


def random_rounding(rng: random.Random) -> RoundingSpec:
    mode = rng.choice(MODES)
    g = 1 if mode is RoundingMode.EXACT else rng.choice(GRANULARITIES)
    return RoundingSpec(mode, g)


def random_offset(rng: random.Random):
    """Return (Interval, truth_offset) where the interval contains the truth."""
    d = rng.randint(-40, 40)
    lo = d - rng.randint(0, 25)
    hi = d + rng.randint(0, 25)
    return Interval(lo, hi), d


def build_random_batch(seed: int):
    rng = random.Random(seed)
    offsets = {}
    media = []
    for mid in ("M0", "M1", "M2"):
        off, d = random_offset(rng)
        offsets[mid] = d
        media.append(MediumProfile(
            id=mid,
            created=random_rounding(rng),
            modified=random_rounding(rng),
            offset=off,
        ))

    n_files = rng.randint(1, 5)
    files = [f"f{i}" for i in range(n_files)]
    base = R0 + rng.randint(-50_000, 50_000)

    xc, xm, starts, ends = {}, {}, {}, {}
    step = rng.randint(120, 320)  # fixed manifest spacing; exceeds jitter range
    for i, fid in enumerate(files):
        xc[fid] = base - rng.randint(1_000, 60_000) + i * rng.randint(1, 400)
        xm[fid] = base - rng.randint(500, 40_000) + i * rng.randint(1, 700)
        # Strictly increasing completion times: gap = step + j_{i+1} - j_i
        # >= 120 - 40 > 0, so the default manifest order holds in ground truth.
        ends[fid] = base + 10_000 + i * step + rng.randint(0, 40)
        duration = rng.randint(0, 50)
        starts[fid] = ends[fid] - duration

    tool = CopyTool(
        f"random-tool-{seed}",
        created=rng.choice(RULES),
        modified=rng.choice(RULES),
        description="randomized property test tool",
    )

    def anchor_true(mid: str, fid: str, fld: Field) -> int:
        if mid == "M0":  # source medium always reads original field times
            return xc[fid] if fld is Field.CREATED else xm[fid]
        if mid == "M2":  # third medium is an independent source-field image
            return xc[fid] if fld is Field.CREATED else xm[fid]
        rule = tool.rule_for(fld)
        if rule is RuleKind.PRESERVE:
            return xc[fid] if fld is Field.CREATED else xm[fid]
        if rule is RuleKind.TRANSFER_START:
            return starts[fid]
        return ends[fid]

    observations = []
    for mid in ("M0", "M1", "M2"):
        profile = next(m for m in media if m.id == mid)
        for fid in files:
            for fld in (Field.CREATED, Field.MODIFIED):
                roll = rng.random()
                if roll < 0.12:
                    continue  # wholly absent directory entry field
                spec = profile.rounding(fld)
                true_time = anchor_true(mid, fid, fld)
                observed = spec.round_value(true_time + offsets[mid])
                if roll < 0.20:
                    observations.append(Observation(fid, mid, fld, None))
                else:
                    observations.append(Observation(fid, mid, fld, observed))

    batch = Batch(
        media=media,
        files=files,
        observations=observations,
        tools=[tool],
        channel=("M0", "M1"),
        extra_links={
            "M2": {Field.CREATED: Anchor.SOURCE_FIELD,
                   Field.MODIFIED: Anchor.SOURCE_FIELD},
        },
        require_completion_order=True,
        strict_completion_order=False,
        sequential_channel=False,
    )

    truth_witness = Witness(
        offsets=dict(offsets),
        starts=dict(starts),
        ends=dict(ends),
        anchor_values={
            **{f"x|{fid}|created": xc[fid] for fid in files},
            **{f"x|{fid}|modified": xm[fid] for fid in files},
        },
    )
    truth_expl = Explanation(
        channel=("M0", "M1"),
        tool_id=tool.id,
        tool=tool,
        session_start=Interval(min(starts.values()), min(starts.values())),
        session_end=Interval(max(ends.values()), max(ends.values())),
        outer_range=Interval(min(starts.values()), max(ends.values())),
        witness=truth_witness,
        variable_bounds={},
    )
    return batch, tool, truth_expl


class TestRandomRoundTrip(unittest.TestCase):
    def test_random_consistent_batches_all_solve_and_verify(self):
        for seed in SEEDS:
            with self.subTest(seed=seed):
                batch, tool, truth_expl = build_random_batch(seed)

                # 1) The generated ground truth must be a valid explanation.
                gt_violations = verify_explanation(batch, truth_expl)
                self.assertEqual(
                    gt_violations, [],
                    msg=f"seed {seed} ground truth failed:\n" + "\n".join(gt_violations),
                )

                # 2) The solver must find the asserted candidate feasible and
                #    return a witness that independently replays every obs.
                result = solve_batch(batch, check_files=False)
                self.assertTrue(
                    result.consistent,
                    msg=f"seed {seed} expected consistent; summary:\n{result.summary()}",
                )
                self.assertEqual(len(result.explanations), 1)
                expl = result.explanations[0]
                self.assertEqual(expl.tool_id, tool.id)
                self.assertTrue(expl.verified)
                violations = verify_explanation(batch, expl)
                self.assertEqual(
                    violations, [],
                    msg=f"seed {seed} solver witness failed:\n" + "\n".join(violations),
                )

    def test_random_batches_are_deterministic(self):
        a = build_random_batch(1234)[0]
        b = build_random_batch(1234)[0]
        self.assertEqual(
            [(o.file, o.medium, o.field.value, o.value) for o in a.observations],
            [(o.file, o.medium, o.field.value, o.value) for o in b.observations],
        )


if __name__ == "__main__":
    unittest.main()

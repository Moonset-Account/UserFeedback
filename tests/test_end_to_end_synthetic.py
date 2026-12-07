import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO

from slo_judge import (
    SLOVerdict,
    build_request_domains,
    order_statistic,
    solve_dict,
    solve_windows,
)
from slo_judge.__main__ import main as slo_main
from slo_judge.model import Observation, OmittedRequest, TimeWindow


def synthetic_windows() -> list[TimeWindow]:
    """Deterministic interleaving scenario.

    Window 1 has seven request slots: three exact retained buckets and four
    omitted ranges.  Window 2 has six slots: three exact buckets and three
    omitted ranges.  ``req-r1`` is exact b2 in window 1 and only a [1, 3]
    range in window 2, so its deduplicated true domain is exactly b2.
    """
    return [
        TimeWindow(
            period="2026-12-08T00:00Z",
            total_requests=7,
            sampled=[
                Observation(request_id="req-r1", bucket=2),
                Observation(request_id="req-r2", bucket=3),
                Observation(request_id="req-r3", bucket=5),
            ],
            omitted=[
                OmittedRequest(bucket_range=[0, 1]),
                OmittedRequest(bucket_range=[2, 2]),
                OmittedRequest(bucket_range=[6, 7]),
                OmittedRequest(request_id="req-r7", bucket_range=[3, 4]),
            ],
        ),
        TimeWindow(
            period="2026-12-08T01:00Z",
            total_requests=6,
            sampled=[
                Observation(request_id="req-r4", bucket=1),
                Observation(request_id="req-r5", bucket=4),
                Observation(request_id="req-r6", bucket=6),
            ],
            omitted=[
                OmittedRequest(request_id="req-r1", bucket_range=[1, 3]),
                OmittedRequest(bucket_range=[0, 0]),
                OmittedRequest(bucket_range=[3, 5]),
            ],
        ),
    ]


class EndToEndSyntheticTests(unittest.TestCase):
    def test_main_interleaving_scenario_yields_expected_bounds_and_verdict(self) -> None:
        windows = synthetic_windows()
        domains = build_request_domains(windows, bucket_count=8)
        self.assertEqual(len(domains), 12)
        by_id = {domain.request_id: domain for domain in domains}
        self.assertEqual((by_id["req-r1"].low_bucket, by_id["req-r1"].high_bucket), (2, 2))
        self.assertEqual(len(by_id["req-r1"].constraints), 2)

        assessment = solve_windows(
            windows,
            max_allowed_bucket=4,
            quantile="0.75",
            bucket_count=8,
        )
        bounds = assessment.bounds

        self.assertEqual(bounds.request_count, 12)
        self.assertEqual(bounds.rank, 9)  # ceil(0.75 * 12)
        self.assertEqual((bounds.earliest_bucket, bounds.latest_bucket), (4, 5))
        self.assertEqual(assessment.verdict, SLOVerdict.INSUFFICIENT_SAMPLING)
        self.assertTrue(assessment.earliest_meets_slo)
        self.assertFalse(assessment.latest_meets_slo)

        for assignment in (bounds.earliest_assignment, bounds.latest_assignment):
            domain_by_id = {d.request_id: d for d in domains}
            self.assertEqual(set(assignment.buckets), set(domain_by_id))
            for request_id, bucket in assignment.entries:
                self.assertTrue(domain_by_id[request_id].allows(bucket))
            self.assertEqual(
                order_statistic(assignment.buckets.values(), bounds.rank),
                assignment.quantile_bucket,
            )

        # The two witness assignments are genuinely different at rank 9.
        self.assertEqual(bounds.earliest_assignment.quantile_bucket, 4)
        self.assertEqual(bounds.latest_assignment.quantile_bucket, 5)

    def test_same_data_classifies_all_three_verdicts_by_threshold(self) -> None:
        windows = synthetic_windows()
        bounds = solve_windows(
            windows,
            max_allowed_bucket=4,
            quantile=0.75,
            bucket_count=8,
        ).bounds

        meet = solve_windows(windows, max_allowed_bucket=5, quantile=0.75, bucket_count=8)
        breach = solve_windows(windows, max_allowed_bucket=3, quantile=0.75, bucket_count=8)

        self.assertEqual(meet.verdict, SLOVerdict.GUARANTEED_MEET)
        self.assertTrue(meet.latest_meets_slo)
        self.assertEqual(breach.verdict, SLOVerdict.GUARANTEED_BREACH)
        self.assertFalse(breach.earliest_meets_slo)
        self.assertEqual(bounds.earliest_bucket, 4)

    def test_higher_quantile_can_become_deterministically_breaching(self) -> None:
        assessment = solve_windows(
            synthetic_windows(),
            max_allowed_bucket=4,
            quantile=0.90,
            bucket_count=8,
        )
        # ceil(0.90 * 12) = 11; both endpoint order statistics are b6.
        self.assertEqual(assessment.bounds.rank, 11)
        self.assertEqual(
            (assessment.bounds.earliest_bucket, assessment.bounds.latest_bucket),
            (6, 6),
        )
        self.assertEqual(assessment.verdict, SLOVerdict.GUARANTEED_BREACH)

    def test_json_payload_and_cli_demo_are_consistent(self) -> None:
        payload = {
            "bucket_count": 8,
            "quantile": 0.75,
            "max_allowed_bucket": 4,
            "windows": [
                {
                    "period": "p1",
                    "total_requests": 2,
                    "sampled": [{"request_id": "r1", "bucket": 2}],
                    "omitted": [{"bucket_range": [0, 1]}],
                }
            ],
        }
        report = solve_dict(payload).to_dict()
        self.assertEqual(report["quantile_bounds"]["request_count"], 2)

        mismatched = json.loads(json.dumps(payload))
        mismatched["windows"][0]["total_requests"] = 3
        with self.assertRaises(Exception):
            solve_dict(mismatched)

        output = StringIO()
        with redirect_stdout(output):
            exit_code = slo_main(["--demo"])
        self.assertEqual(exit_code, 0)
        report = json.loads(output.getvalue())
        self.assertEqual(report["verdict"], "insufficient_sampling")
        self.assertEqual(
            (
                report["quantile_bounds"]["earliest_bucket"],
                report["quantile_bounds"]["latest_bucket"],
            ),
            (4, 5),
        )

    def test_cli_invalid_input_returns_error_code(self) -> None:
        stdout = StringIO()
        stderr = StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            exit_code = slo_main(["--input", "/nonexistent/slo-input.json"])
        self.assertEqual(exit_code, 2)
        self.assertIn("cannot read input", stderr.getvalue())
        self.assertEqual(stdout.getvalue(), "")


if __name__ == "__main__":
    unittest.main()

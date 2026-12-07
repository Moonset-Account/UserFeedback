import unittest

from slo_judge import (
    BucketRange,
    CountMismatchError,
    InconsistentConstraintsError,
    Observation,
    OmittedRequest,
    TimeWindow,
    build_request_domains,
)


def window() -> TimeWindow:
    return TimeWindow(
        period="p1",
        total_requests=4,
        sampled=[
            Observation(request_id="req-same", bucket=2, period="p1"),
            Observation(request_id="req-exact", bucket=5),
        ],
        omitted=[
            OmittedRequest(request_id="req-same", bucket_range=[1, 3]),
            OmittedRequest(bucket_range=[0, 1]),
        ],
    )


class DeduplicationTests(unittest.TestCase):
    def test_cross_period_constraints_are_intersected_by_request_id(self) -> None:
        domains = build_request_domains([window()], bucket_count=8)
        by_id = {domain.request_id: domain for domain in domains}

        self.assertEqual(
            set(by_id),
            {
                "req-same",
                "req-exact",
                "__anonymous__:window#0:p1:omitted#1",
            },
        )
        same = by_id["req-same"]
        self.assertEqual((same.low_bucket, same.high_bucket), (2, 2))
        self.assertEqual(len(same.constraints), 2)
        self.assertEqual(same.sources, ("p1", "p1"))

    def test_three_overlapping_retransmission_constraints_intersect(self) -> None:
        windows = [
            TimeWindow(
                period="p1",
                total_requests=1,
                sampled=[Observation(request_id="r", bucket_range=[0, 4])],
            ),
            TimeWindow(
                period="p2",
                total_requests=1,
                omitted=[OmittedRequest(request_id="r", bucket_range=[2, 6])],
            ),
            TimeWindow(
                period="p3",
                total_requests=1,
                sampled=[Observation(request_id="r", bucket_range=[1, 3])],
            ),
        ]
        domains = build_request_domains(windows)
        self.assertEqual(len(domains), 1)
        self.assertEqual((domains[0].low_bucket, domains[0].high_bucket), (2, 3))

    def test_disjoint_retransmission_constraints_raise_conflict(self) -> None:
        windows = [
            TimeWindow(
                period="p1",
                total_requests=1,
                sampled=[Observation(request_id="r", bucket=1)],
            ),
            TimeWindow(
                period="p2",
                total_requests=1,
                omitted=[OmittedRequest(request_id="r", bucket_range=[3, 4])],
            ),
        ]
        with self.assertRaises(InconsistentConstraintsError) as context:
            build_request_domains(windows)
        self.assertEqual(context.exception.request_id, "r")

    def test_window_total_mismatch_is_rejected_by_default(self) -> None:
        bad = TimeWindow(
            period="bad",
            total_requests=5,
            sampled=[Observation(request_id="r", bucket=0)],
            omitted=[OmittedRequest(bucket_range=[0, 1])],
        )
        with self.assertRaises(CountMismatchError):
            build_request_domains([bad])

    def test_count_policy_ignore_allows_partial_records(self) -> None:
        bad = TimeWindow(
            period="bad",
            total_requests=5,
            sampled=[Observation(request_id="r", bucket=0)],
        )
        domains = build_request_domains([bad], count_policy="ignore")
        self.assertEqual((domains[0].low_bucket, domains[0].high_bucket), (0, 0))

    def test_fill_universal_adds_distinct_anonymous_domains(self) -> None:
        partial = TimeWindow(
            period="partial",
            total_requests=3,
            sampled=[Observation(request_id="known", bucket=1)],
        )
        domains = build_request_domains(
            [partial], bucket_count=4, count_policy="fill_universal"
        )
        self.assertEqual(len(domains), 3)
        by_id = {d.request_id: d for d in domains}
        self.assertEqual(
            (by_id["known"].low_bucket, by_id["known"].high_bucket), (1, 1)
        )
        fillers = [d for rid, d in by_id.items() if rid.startswith("__unaccounted__")]
        self.assertEqual(len(fillers), 2)
        self.assertEqual({(d.low_bucket, d.high_bucket) for d in fillers}, {(0, 3)})

    def test_records_beyond_true_total_always_error(self) -> None:
        too_many = TimeWindow(
            period="too-many",
            total_requests=1,
            sampled=[
                Observation(request_id="a", bucket=0),
                Observation(request_id="b", bucket=1),
            ],
        )
        with self.assertRaises(CountMismatchError):
            build_request_domains([too_many], count_policy="fill_universal", bucket_count=8)

    def test_bucket_count_validates_constraint_indices(self) -> None:
        window = TimeWindow(
            period="grid",
            total_requests=1,
            omitted=[OmittedRequest(bucket_range=BucketRange(0, 8))],
        )
        with self.assertRaises(Exception):
            build_request_domains([window], bucket_count=8)


if __name__ == "__main__":
    unittest.main()

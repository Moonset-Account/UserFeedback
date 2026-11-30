"""BatchController 的单元测试.

运行: python3 -m unittest discover -s tests -v
覆盖: 正常成功/失败流程、按原因计数或忽略、重试上限、失败上限、
成功规则不可达、世代冲突(替补与旧实例同时回报)、未确认记录、
重复事件、乱序快照回放收敛、成功组重叠、单索引耗尽重试但整体成功。
"""

import itertools
import unittest

from controller import (
    CAUSE_FAILURE_LIMIT,
    CAUSE_UNREACHABLE,
    BatchController,
    ExitRecord,
    JobStatus,
    SuccessRule,
)


def rec(index, generation, outcome, reason="", confirmed=True):
    return ExitRecord(index=index, generation=generation, outcome=outcome,
                      reason=reason, confirmed=confirmed)


def ok(index, generation=1, reason="Completed", confirmed=True):
    return rec(index, generation, "success", reason, confirmed)


def fail(index, generation=1, reason="Error", confirmed=True):
    return rec(index, generation, "failure", reason, confirmed)


class TestBasicFlow(unittest.TestCase):
    def test_initial_state_running_and_all_pending(self):
        c = BatchController([0, 1, 2], [({0, 1, 2}, 2)], job_failure_limit=3)
        self.assertEqual(c.status, JobStatus.RUNNING)
        self.assertEqual(c.pending_dispatches(), [0, 1, 2])
        self.assertEqual(c.terminated_reasons(), {})

    def test_success_when_threshold_reached(self):
        c = BatchController([0, 1, 2], [({0, 1, 2}, 2)], job_failure_limit=3)
        report = c.apply_snapshot([ok(0), ok(1)])
        self.assertEqual(report.status, JobStatus.SUCCEEDED)
        self.assertEqual(report.pending, ())
        self.assertEqual(c.pending_dispatches(), [])
        # 成功的索引以退出原因作为终止原因
        self.assertEqual(c.terminated_reasons(), {0: "Completed", 1: "Completed"})

    def test_success_is_latched_and_dispatch_stops(self):
        c = BatchController([0, 1, 2], [({0, 1, 2}, 1)], job_failure_limit=3)
        c.apply_snapshot([ok(0)])
        self.assertEqual(c.status, JobStatus.SUCCEEDED)
        # 成功后再来的快照不改变终态, 也不再派发
        report = c.apply_snapshot([fail(1), fail(2)])
        self.assertEqual(report.status, JobStatus.SUCCEEDED)
        self.assertEqual(report.pending, ())

    def test_settled_reports_newly_effective_records(self):
        c = BatchController([0, 1], [({0, 1}, 2)], job_failure_limit=3)
        report = c.apply_snapshot([ok(0), fail(1, reason="Error")])
        self.assertEqual({(r.index, r.generation) for r in report.settled}, {(0, 1), (1, 1)})
        # 已被更高世代取代的记录不再结算
        report2 = c.apply_snapshot([ok(1, generation=2)])
        self.assertEqual({(r.index, r.generation) for r in report2.settled}, {(1, 2)})


class TestFailurePolicies(unittest.TestCase):
    def test_job_failure_limit_exceeded(self):
        c = BatchController([0, 1, 2], [({0, 1, 2}, 3)],
                            job_failure_limit=1, retry_limit=5)
        report = c.apply_snapshot([fail(0), fail(1)])
        self.assertEqual(report.status, JobStatus.FAILED)
        self.assertEqual(report.cause, CAUSE_FAILURE_LIMIT)
        self.assertEqual(report.counted_failures, 2)
        # 未终止的索引在作业失败时以作业级原因收尾
        reasons = c.terminated_reasons()
        self.assertEqual(reasons[2], CAUSE_FAILURE_LIMIT)

    def test_failure_limit_is_exceeded_only_above_limit(self):
        c = BatchController([0, 1], [({0, 1}, 2)],
                            job_failure_limit=1, retry_limit=5)
        report = c.apply_snapshot([fail(0)])
        self.assertEqual(report.status, JobStatus.RUNNING)  # 1 次未超过上限 1
        self.assertEqual(report.pending, (0, 1))

    def test_all_rules_unreachable_declares_failure(self):
        c = BatchController([0, 1, 2], [({0, 1, 2}, 2)],
                            job_failure_limit=10, retry_limit=0)
        report = c.apply_snapshot([fail(0), fail(1)])
        self.assertEqual(report.status, JobStatus.FAILED)
        self.assertEqual(report.cause, CAUSE_UNREACHABLE)
        reasons = c.terminated_reasons()
        self.assertEqual(reasons[0], "Error")
        self.assertEqual(reasons[1], "Error")
        self.assertEqual(reasons[2], CAUSE_UNREACHABLE)

    def test_retry_exhaustion_terminates_index(self):
        c = BatchController([0, 1], [({0, 1}, 1)],
                            job_failure_limit=10, retry_limit=1)
        c.apply_snapshot([fail(0, generation=1)])
        self.assertEqual(c.pending_dispatches(), [0, 1])  # 还有 1 次重试
        c.apply_snapshot([fail(0, generation=2, reason="OOMKilled")])
        self.assertTrue(c.is_terminated(0))
        self.assertEqual(c.terminated_reasons()[0], "OOMKilled")
        self.assertEqual(c.pending_dispatches(), [1])  # 0 不再补发

    def test_ignored_reason_not_counted_and_redispatched(self):
        c = BatchController([0], [({0}, 1)],
                            job_failure_limit=0, retry_limit=0,
                            ignored_reasons={"Preempted"})
        report = c.apply_snapshot([fail(0, reason="Preempted")])
        self.assertEqual(report.status, JobStatus.RUNNING)  # 不计数, 不触上限
        self.assertEqual(report.counted_failures, 0)
        self.assertEqual(report.pending, (0,))  # 需要补发
        report2 = c.apply_snapshot([ok(0, generation=2)])
        self.assertEqual(report2.status, JobStatus.SUCCEEDED)

    def test_success_checked_before_failure_limit_in_same_snapshot(self):
        # 同一快照内先结算成功规则: 成功优先于失败上限
        c = BatchController([0, 1], [({0, 1}, 1)],
                            job_failure_limit=0, retry_limit=0)
        report = c.apply_snapshot([ok(0), fail(1)])
        self.assertEqual(report.status, JobStatus.SUCCEEDED)


class TestGenerationAndConfirmation(unittest.TestCase):
    def test_replacement_and_old_instance_report_together(self):
        # 替补(gen2)与旧实例(gen1)同时回报: 以最高已确认世代为终态依据
        c = BatchController([0], [({0}, 1)], job_failure_limit=5, retry_limit=5)
        c.apply_snapshot([ok(0, generation=1), fail(0, generation=2, reason="Error")])
        self.assertFalse(c.is_succeeded(0))
        self.assertEqual(c.effective_record(0).generation, 2)
        self.assertEqual(c.index_failures(0), 1)

    def test_later_confirmed_success_overrides_earlier_failure(self):
        c = BatchController([0], [({0}, 1)], job_failure_limit=5, retry_limit=5)
        c.apply_snapshot([fail(0, generation=1), ok(0, generation=2)])
        self.assertTrue(c.is_succeeded(0))
        self.assertEqual(c.status, JobStatus.SUCCEEDED)
        # 失败的旧世代仍消耗了一次重试配额
        self.assertEqual(c.index_failures(0), 1)

    def test_unconfirmed_record_does_not_settle(self):
        c = BatchController([0, 1], [({0, 1}, 2)], job_failure_limit=5)
        report = c.apply_snapshot([ok(0, confirmed=False)])
        self.assertEqual(report.status, JobStatus.RUNNING)
        self.assertEqual(report.settled, ())
        self.assertFalse(c.is_succeeded(0))
        # 有未确认的在飞尝试, 不重复补发
        self.assertEqual(report.pending, (1,))

    def test_unconfirmed_superseded_by_confirmed_same_generation(self):
        c = BatchController([0], [({0}, 1)], job_failure_limit=5)
        c.apply_snapshot([ok(0, generation=1, confirmed=False)])
        report = c.apply_snapshot([ok(0, generation=1, confirmed=True)])
        self.assertEqual(report.status, JobStatus.SUCCEEDED)

    def test_conflicting_confirmed_duplicates_keep_first(self):
        c = BatchController([0], [({0}, 1)], job_failure_limit=5, retry_limit=5)
        c.apply_snapshot([fail(0, generation=1, reason="Error")])
        # 同 (index, generation) 的冲突已确认记录: 保留先到的
        c.apply_snapshot([ok(0, generation=1)])
        self.assertFalse(c.is_succeeded(0))
        self.assertEqual(c.index_failures(0), 1)


class TestReplayDeterminism(unittest.TestCase):
    """乱序快照与重复事件回放: 最终状态与到达顺序无关."""

    EVENTS = [
        fail(0, generation=1, reason="Error"),
        ok(0, generation=2),
        ok(1, generation=1),
        fail(2, generation=1, reason="Preempted"),  # 被忽略
        ok(2, generation=2),
    ]

    def make_controller(self):
        return BatchController(
            [0, 1, 2],
            [({0, 1, 2}, 2), ({1, 2}, 2)],
            job_failure_limit=5,
            retry_limit=1,
            ignored_reasons={"Preempted"},
        )

    def snapshot(self, c):
        return (c.status, tuple(c.pending_dispatches()),
                tuple(sorted(c.terminated_reasons().items())),
                c.counted_failures)

    def test_duplicate_events_are_idempotent(self):
        c = self.make_controller()
        c.apply_snapshot(self.EVENTS)
        snap_once = self.snapshot(c)
        c2 = self.make_controller()
        c2.apply_snapshot(self.EVENTS + self.EVENTS)  # 全部重复一遍
        self.assertEqual(snap_once, self.snapshot(c2))
        self.assertEqual(c2.counted_failures, 1)  # 重复事件不重复计数

    def test_out_of_order_snapshots_converge(self):
        reference = self.make_controller()
        reference.apply_snapshot(self.EVENTS)
        expected = self.snapshot(reference)
        self.assertEqual(expected[0], JobStatus.SUCCEEDED)

        # 把事件切成 3 个快照, 枚举全部排列回放
        chunks = [self.EVENTS[:2], self.EVENTS[2:4], self.EVENTS[4:]]
        for perm in itertools.permutations(chunks):
            c = self.make_controller()
            for chunk in perm:
                c.apply_snapshot(chunk)
            self.assertEqual(self.snapshot(c), expected, f"回放顺序 {perm} 不收敛")

    def test_single_event_replay_converges(self):
        reference = self.make_controller()
        reference.apply_snapshot(self.EVENTS)
        expected = self.snapshot(reference)
        for perm in itertools.permutations(self.EVENTS):
            c = self.make_controller()
            for e in perm:
                c.apply_snapshot([e])
            self.assertEqual(self.snapshot(c), expected)


class TestOverlappingGroupsAndDegradedSuccess(unittest.TestCase):
    def test_overlapping_groups_shared_index_satisfies_either(self):
        # 两个成功组互相重叠于索引 2
        c = BatchController(
            [0, 1, 2, 3, 4],
            [({0, 1, 2}, 2), ({2, 3, 4}, 2)],
            job_failure_limit=10,
            retry_limit=0,
        )
        # 共享索引 2 成功, 0/1 终止 -> 组1 不可达, 组2 仍可达
        report = c.apply_snapshot([ok(2), fail(0), fail(1)])
        self.assertEqual(report.status, JobStatus.RUNNING)
        progress = c.group_progress()
        self.assertFalse(progress[0]["reachable"])
        self.assertTrue(progress[1]["reachable"])
        self.assertEqual(report.pending, (3, 4))
        # 组2 达成门槛 -> 整体成功
        report2 = c.apply_snapshot([ok(3)])
        self.assertEqual(report2.status, JobStatus.SUCCEEDED)
        self.assertEqual(report2.pending, ())

    def test_one_index_exhausts_retries_but_job_succeeds(self):
        # 索引 0 耗尽重试被终止, 其余索引仍使整项作业成功
        c = BatchController(
            [0, 1, 2],
            [({0, 1, 2}, 2)],
            job_failure_limit=10,
            retry_limit={0: 1, 1: 0, 2: 0},
        )
        c.apply_snapshot([fail(0, generation=1, reason="Error")])
        self.assertEqual(c.pending_dispatches(), [0, 1, 2])
        report = c.apply_snapshot([fail(0, generation=2, reason="OOMKilled")])
        self.assertTrue(c.is_terminated(0))
        self.assertEqual(c.terminated_reasons()[0], "OOMKilled")
        self.assertEqual(report.pending, (1, 2))
        final = c.apply_snapshot([ok(1), ok(2)])
        self.assertEqual(final.status, JobStatus.SUCCEEDED)
        reasons = c.terminated_reasons()
        self.assertEqual(reasons, {0: "OOMKilled", 1: "Completed", 2: "Completed"})


class TestValidation(unittest.TestCase):
    def test_unknown_index_in_record_rejected(self):
        c = BatchController([0], [({0}, 1)], job_failure_limit=1)
        with self.assertRaises(ValueError):
            c.apply_snapshot([ok(7)])

    def test_invalid_config_rejected(self):
        with self.assertRaises(ValueError):
            BatchController([], [({0}, 1)], job_failure_limit=1)
        with self.assertRaises(ValueError):
            BatchController([0], [], job_failure_limit=1)
        with self.assertRaises(ValueError):
            BatchController([0], [({0}, 0)], job_failure_limit=1)  # 门槛为 0
        with self.assertRaises(ValueError):
            BatchController([0], [({0}, 2)], job_failure_limit=1)  # 门槛超组大小
        with self.assertRaises(ValueError):
            BatchController([0], [({0, 1}, 1)], job_failure_limit=1)  # 未知索引
        with self.assertRaises(ValueError):
            BatchController([0], [({0}, 1)], job_failure_limit=-1)
        with self.assertRaises(ValueError):
            BatchController([0], [({0}, 1)], job_failure_limit=1, retry_limit=-1)

    def test_invalid_record_rejected(self):
        with self.assertRaises(ValueError):
            rec(0, 1, "unknown")
        with self.assertRaises(ValueError):
            rec(0, -1, "success")


if __name__ == "__main__":
    unittest.main()

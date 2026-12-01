import unittest

from batchmerge import (
    AttemptFailed,
    AttemptStarted,
    AttemptSucceeded,
    BatchSealed,
    Canceled,
    Emitted,
    PrefixCached,
    RequestFinished,
    RequestState,
    StaleResult,
    SimulationEngine,
    OverlapRule,
    AttemptOutcome,
    Request,
    VersionSpec,
)


def v1_spec(**overrides):
    base = dict(
        version_id="v1",
        window_size=4,
        stride=2,
        overlap_rule=OverlapRule.MEAN,
        boundary_timeout=None,
        default_timeout=None,
        max_attempts=3,
    )
    base.update(overrides)
    return VersionSpec(**base)


def plan_from(mapping, default_duration=1.0):
    """mapping: {(window_id, attempt): AttemptOutcome}。"""

    def _plan(window, attempt, now, prefix_reused):
        return mapping.get(
            (window.window_id, attempt),
            AttemptOutcome(success=True, duration=default_duration),
        )

    return _plan


def version_score(window, position, attempt):
    base = position + 1
    return float(base + (10 if window.version_id == "v2" else 0))


class HappyPathTest(unittest.TestCase):
    def test_mixed_clients_and_versions_share_physical_batches(self):
        spec1 = VersionSpec("v1", window_size=2, stride=2,
                            overlap_rule=OverlapRule.MEAN)
        spec2 = VersionSpec("v2", window_size=3, stride=3,
                            overlap_rule=OverlapRule.SUM)
        eng = SimulationEngine(capacity=4, max_padding=1,
                               score_fn=version_score)
        eng.deploy(spec1, when=0.0)
        eng.deploy(spec2, when=0.0)
        eng.submit(Request("r1", "client-a", "v1", token_count=4))
        eng.submit(Request("r2", "client-b", "v2", token_count=6))
        result = eng.run()

        # 4 个窗口恰好装满一个物理批次，两个客户端/版本混装。
        self.assertEqual(len(result.batches), 1)
        batch = result.batches[0]
        self.assertEqual(batch.padding_slots, 0)
        versions = {
            eng._window_index[wid].version_id for wid in batch.window_ids
        }
        self.assertEqual(versions, {"v1", "v2"})
        clients = {
            eng._ctx[eng._window_index[wid].request_id].request.client_id
            for wid in batch.window_ids
        }
        self.assertEqual(clients, {"client-a", "client-b"})

        # 位置完整、按序、无缺口。
        self.assertEqual(result.states["r1"], RequestState.COMPLETED)
        self.assertEqual(result.states["r2"], RequestState.COMPLETED)
        self.assertEqual([p for p, _ in result.emissions["r1"]], [0, 1, 2, 3])
        self.assertEqual([p for p, _ in result.emissions["r2"]],
                         [0, 1, 2, 3, 4, 5])

    def test_tail_padding_never_produces_scores(self):
        eng = SimulationEngine(capacity=4, max_padding=1)
        eng.deploy(v1_spec(), when=0.0)
        # n=6, size=4, stride=2 -> w0[0,4), w1[2,6)，共 2 个窗口。
        eng.submit(Request("r1", "c1", "v1", token_count=6))
        result = eng.run()

        sealed = result.events(BatchSealed)
        self.assertEqual(len(sealed), 1)
        self.assertTrue(sealed[0].is_tail)
        self.assertEqual(sealed[0].padding_slots, 2)
        # 填充位不产生任何分数块；分数恰好覆盖 6 个请求位置。
        chunks = result.events(AttemptSucceeded)
        emitted_positions = {
            pos for c in chunks for pos in c.chunk.positions
        }
        self.assertEqual(emitted_positions, set(range(6)))
        self.assertEqual(result.scores_of("r1"),
                         [1.0, 2.0, 3.0, 4.0, 5.0, 6.0])

    def test_overlap_aggregation_uses_declared_version_rule(self):
        spec1 = VersionSpec("v1", 4, 2, OverlapRule.MEAN)
        spec2 = VersionSpec("v2", 4, 2, OverlapRule.SUM)
        eng = SimulationEngine(capacity=4, max_padding=1,
                               score_fn=version_score)
        eng.deploy(spec1, when=0.0)
        eng.deploy(spec2, when=0.0)
        eng.submit(Request("r1", "c1", "v1", token_count=6))
        eng.submit(Request("r2", "c2", "v2", token_count=6))
        result = eng.run()

        scores1 = dict(result.emissions["r1"])
        scores2 = dict(result.emissions["r2"])
        # 位置 2,3 是重叠位。v1 取均值（同分），v2 求和（双份）。
        self.assertEqual(scores1[2], 3.0)
        self.assertEqual(scores1[3], 4.0)
        self.assertEqual(scores2[2], 26.0)
        self.assertEqual(scores2[3], 28.0)

    def test_empty_request_completes_without_batches(self):
        eng = SimulationEngine(capacity=2, max_padding=0)
        eng.deploy(v1_spec(), when=0.0)
        eng.submit(Request("r0", "c1", "v1", token_count=0))
        result = eng.run()
        self.assertEqual(result.states["r0"], RequestState.COMPLETED)
        self.assertEqual(result.emissions["r0"], [])
        self.assertEqual(result.batches, [])

    def test_unknown_version_rejected(self):
        from batchmerge import UnknownVersionError
        eng = SimulationEngine(capacity=2, max_padding=0)
        eng.submit(Request("rx", "c1", "nope", token_count=4))
        with self.assertRaises(UnknownVersionError):
            eng.run()


class RetryTest(unittest.TestCase):
    def test_failed_window_retries_and_then_succeeds(self):
        mapping = {
            ("r1:w0", 1): AttemptOutcome(False, duration=1.0,
                                         reason="transient"),
        }
        eng = SimulationEngine(capacity=4, max_padding=1,
                               attempt_plan=plan_from(mapping))
        eng.deploy(v1_spec(), when=0.0)
        eng.submit(Request("r1", "c1", "v1", token_count=6))
        result = eng.run()

        records = result.attempts_of("r1:w0")
        self.assertEqual([a.attempt for a in records], [1, 2])
        self.assertEqual([a.outcome for a in records], ["failure", "success"])
        failed = result.events(AttemptFailed)
        self.assertEqual(len(failed), 1)
        self.assertTrue(failed[0].will_retry)
        self.assertEqual(result.states["r1"], RequestState.COMPLETED)
        self.assertEqual(len(result.emissions["r1"]), 6)

    def test_exhausting_attempts_marks_request_failed(self):
        def always_fail(window, attempt, now, reused):
            # 同批次窗口耗时一致，保证同步失败、同步重试，避免提前封尾批。
            return AttemptOutcome(False, duration=1.0, reason="boom")

        eng = SimulationEngine(capacity=4, max_padding=1,
                               attempt_plan=always_fail)
        eng.deploy(v1_spec(max_attempts=2), when=0.0)
        eng.submit(Request("r1", "c1", "v1", token_count=6))
        result = eng.run()

        self.assertEqual(result.states["r1"], RequestState.FAILED)
        for window in eng._ctx["r1"].windows:
            attempts = result.attempts_of(window.window_id)
            self.assertEqual(len(attempts), 2)
            self.assertTrue(
                all(a.outcome in ("failure", "timeout", "stale")
                    for a in attempts)
            )
        # 首个重试用尽的窗口必须是失败/超时而非成功。
        terminal = [
            a for a in result.attempts
            if a.outcome in ("failure", "timeout") and a.attempt == 2
        ]
        self.assertTrue(terminal)
        # 其余窗口的迟到结果被标记 stale，不允许出现成功。
        self.assertFalse(
            any(a.outcome == "success" for a in result.attempts)
        )
        # 失败请求不得流出任何位置。
        self.assertEqual(result.emissions["r1"], [])
        finished = [e for e in result.events(RequestFinished)
                    if e.request_id == "r1"]
        self.assertEqual(finished[-1].state, RequestState.FAILED)

    def test_retry_window_mixes_with_other_request_windows(self):
        # 容量 2：首批装 r1:w0、r1:w1；w0 失败重试时，r2 的窗口已排队，
        # 重试窗口应与 r2 的窗口混装在后续物理批次中。
        mapping = {("r1:w0", 1): AttemptOutcome(False, 0.5, "x")}
        eng = SimulationEngine(capacity=2, max_padding=0,
                               attempt_plan=plan_from(mapping, 0.5))
        eng.deploy(v1_spec(), when=0.0)
        eng.submit(Request("r1", "c1", "v1", token_count=6))
        eng.submit(Request("r2", "c2", "v1", token_count=4))
        result = eng.run()

        mixed = [
            b for b in result.batches
            if {eng._window_index[w].request_id for w in b.window_ids}
            == {"r1", "r2"}
        ]
        self.assertTrue(mixed, "重试窗口应与其它请求窗口混装")
        self.assertEqual(result.states["r1"], RequestState.COMPLETED)
        self.assertEqual(result.states["r2"], RequestState.COMPLETED)


class PrefixReuseTest(unittest.TestCase):
    def _retry_engine(self, mapping):
        eng = SimulationEngine(capacity=4, max_padding=1,
                               attempt_plan=plan_from(mapping))
        eng.deploy(v1_spec(), when=0.0)
        eng.submit(Request("r1", "c1", "v1", token_count=6))
        return eng

    def test_reused_when_version_prefix_and_range_match(self):
        mapping = {("r1:w0", 1): AttemptOutcome(False, 1.0, "x")}
        result = self._retry_engine(mapping).run()
        starts = result.events(AttemptStarted)
        w0_starts = [e for e in starts if e.window_id == "r1:w0"]
        self.assertFalse(w0_starts[0].prefix_reused)
        self.assertTrue(w0_starts[1].prefix_reused)
        cached = result.events(PrefixCached)
        cached_summaries = [e.summary for e in cached if e.window_id == "r1:w0"]
        self.assertTrue(cached_summaries)
        self.assertEqual(
            w0_starts[1].reused_summary.fingerprint,
            cached_summaries[0].fingerprint,
        )
        self.assertEqual(
            (w0_starts[1].reused_summary.valid_from,
             w0_starts[1].reused_summary.valid_to),
            (cached_summaries[0].valid_from, cached_summaries[0].valid_to),
        )

    def test_prefix_content_mismatch_blocks_reuse(self):
        window_ref = {}

        def plan(window, attempt, now, reused):
            if window.window_id == "r1:w0" and attempt == 1:
                window_ref["w"] = window
                base = window.prefix_summary()
                fake = type(base)(
                    version_id=base.version_id,
                    fingerprint="different-fingerprint",
                    valid_from=base.valid_from,
                    valid_to=base.valid_to,
                    length=base.length,
                )
                return AttemptOutcome(False, 1.0, "x", prefix_override=fake)
            return AttemptOutcome(True, 1.0)

        eng = SimulationEngine(capacity=4, max_padding=1, attempt_plan=plan)
        eng.deploy(v1_spec(), when=0.0)
        eng.submit(Request("r1", "c1", "v1", token_count=6))
        result = eng.run()
        w0_starts = [e for e in result.events(AttemptStarted)
                     if e.window_id == "r1:w0"]
        self.assertFalse(w0_starts[0].prefix_reused)
        self.assertFalse(w0_starts[1].prefix_reused,
                         "前缀指纹不一致时不得重用")

    def test_version_mismatch_blocks_reuse(self):
        def plan(window, attempt, now, reused):
            if window.window_id == "r1:w0" and attempt == 1:
                base = window.prefix_summary()
                fake = type(base)(
                    version_id="other-version",
                    fingerprint=base.fingerprint,
                    valid_from=base.valid_from,
                    valid_to=base.valid_to,
                    length=base.length,
                )
                return AttemptOutcome(False, 1.0, "x", prefix_override=fake)
            return AttemptOutcome(True, 1.0)

        eng = SimulationEngine(capacity=4, max_padding=1, attempt_plan=plan)
        eng.deploy(v1_spec(), when=0.0)
        eng.submit(Request("r1", "c1", "v1", token_count=6))
        result = eng.run()
        w0_starts = [e for e in result.events(AttemptStarted)
                     if e.window_id == "r1:w0"]
        self.assertFalse(w0_starts[1].prefix_reused,
                         "模型版本不一致时不得重用")

    def test_valid_range_mismatch_blocks_reuse(self):
        def plan(window, attempt, now, reused):
            if window.window_id == "r1:w0" and attempt == 1:
                base = window.prefix_summary()
                fake = type(base)(
                    version_id=base.version_id,
                    fingerprint=base.fingerprint,
                    valid_from=base.valid_from + 1,
                    valid_to=base.valid_to,
                    length=base.length,
                )
                return AttemptOutcome(False, 1.0, "x", prefix_override=fake)
            return AttemptOutcome(True, 1.0)

        eng = SimulationEngine(capacity=4, max_padding=1, attempt_plan=plan)
        eng.deploy(v1_spec(), when=0.0)
        eng.submit(Request("r1", "c1", "v1", token_count=6))
        result = eng.run()
        w0_starts = [e for e in result.events(AttemptStarted)
                     if e.window_id == "r1:w0"]
        self.assertFalse(w0_starts[1].prefix_reused,
                         "有效范围不一致时不得重用")


class TimeoutTest(unittest.TestCase):
    def test_boundary_window_uses_boundary_timeout_and_retries(self):
        # w0 是边界窗口：boundary_timeout=1.0，首次耗时 3.0 超时，
        # 第二次耗时 0.5 成功。
        mapping = {("r1:w0", 1): AttemptOutcome(True, duration=3.0)}
        eng = SimulationEngine(capacity=4, max_padding=1,
                               attempt_plan=plan_from(mapping, 0.5))
        eng.deploy(v1_spec(boundary_timeout=1.0), when=0.0)
        eng.submit(Request("r1", "c1", "v1", token_count=6))
        result = eng.run()

        w0 = result.attempts_of("r1:w0")
        self.assertEqual([a.outcome for a in w0], ["timeout", "success"])
        self.assertEqual(w0[0].deadline, 1.0)
        self.assertTrue(w0[0].is_boundary)
        failed = result.events(AttemptFailed)
        self.assertEqual(failed[0].reason, "timeout")
        self.assertEqual(result.states["r1"], RequestState.COMPLETED)

    def test_internal_window_uses_default_timeout(self):
        # n=10, size=4, stride=2 -> 4 个窗口，w1/w2 为内部窗口。
        mapping = {("r1:w1", 1): AttemptOutcome(True, duration=5.0)}
        eng = SimulationEngine(capacity=4, max_padding=1,
                               attempt_plan=plan_from(mapping, 0.5))
        eng.deploy(v1_spec(default_timeout=1.0), when=0.0)
        eng.submit(Request("r1", "c1", "v1", token_count=10))
        result = eng.run()

        w1 = result.attempts_of("r1:w1")
        self.assertEqual(w1[0].outcome, "timeout")
        self.assertFalse(w1[0].is_boundary)
        self.assertEqual(w1[0].deadline, w1[0].start_time + 1.0)
        self.assertEqual(result.states["r1"], RequestState.COMPLETED)

    def test_deadline_not_set_when_timeout_is_none(self):
        eng = SimulationEngine(capacity=4, max_padding=1)
        eng.deploy(v1_spec(), when=0.0)
        eng.submit(Request("r1", "c1", "v1", token_count=6))
        result = eng.run()
        self.assertTrue(all(a.deadline is None for a in result.attempts))


class CancellationTest(unittest.TestCase):
    def test_cancel_removes_queued_window_before_it_starts(self):
        # 容量 2：t=0 的 r1（3 窗口）与 r3（1 窗口）装满两个封口在途的
        # 批次，全部窗口耗时 5.0；r2 在 t=0.5 提交，t=0.6 在任何在途窗口
        # 完成前取消。此时 r2 要么仍排队，要么刚进入开放批次，但绝不能已经
        # 开始执行，因此取消必须零分数、零迟到结果，且不出现在任何物理批次。
        slow = dict()
        for wid in ("r1:w0", "r1:w1", "r1:w2", "r3:w0"):
            slow[(wid, 1)] = AttemptOutcome(True, duration=5.0)
        eng = SimulationEngine(capacity=2, max_padding=0,
                               attempt_plan=plan_from(slow))
        eng.deploy(v1_spec(window_size=2, stride=2), when=0.0)
        eng.submit(Request("r1", "c1", "v1", token_count=6,
                           submit_time=0.0))
        eng.submit(Request("r3", "c3", "v1", token_count=2,
                           submit_time=0.0))
        eng.submit(Request("r2", "c2", "v1", token_count=2,
                           submit_time=0.5))
        eng.cancel("r2", when=0.6)
        result = eng.run()

        self.assertEqual(result.states["r2"], RequestState.CANCELED)
        self.assertEqual(result.emissions["r2"], [])
        canceled = result.events(Canceled)
        self.assertEqual(len(canceled), 1)
        # 取消发生在窗口开始执行之前：它处于队列或开放批次之一。
        self.assertEqual(
            set(canceled[0].removed_queued)
            | set(canceled[0].removed_from_batch),
            {"r2:w0"},
        )
        self.assertEqual(canceled[0].in_flight, ())
        self.assertEqual(result.events(StaleResult), [])
        # 其余请求不受影响。
        self.assertEqual(result.states["r1"], RequestState.COMPLETED)
        self.assertEqual(result.states["r3"], RequestState.COMPLETED)
        all_window_ids = {w for b in result.batches for w in b.window_ids}
        self.assertNotIn("r2:w0", all_window_ids)

    def test_in_flight_cancel_then_late_result_is_stale(self):
        mapping = {("r1:w0", 1): AttemptOutcome(True, duration=5.0)}
        eng = SimulationEngine(capacity=1, max_padding=0,
                               attempt_plan=plan_from(mapping))
        eng.deploy(v1_spec(), when=0.0)
        eng.submit(Request("r1", "c1", "v1", token_count=4))
        eng.cancel("r1", when=2.0)
        result = eng.run()

        self.assertEqual(result.states["r1"], RequestState.CANCELED)
        self.assertEqual(result.emissions["r1"], [])
        stale = result.events(StaleResult)
        self.assertEqual(len(stale), 1)
        self.assertEqual(stale[0].window_id, "r1:w0")
        self.assertEqual(stale[0].attempt, 1)
        # 迟到结果对应的尝试记录被标记为 stale，且没有成功事件。
        self.assertEqual(result.attempts_of("r1:w0")[0].outcome, "stale")
        self.assertFalse(
            any(e.window_id == "r1:w0" for e in result.events(AttemptSucceeded))
        )

    def test_cancel_pulls_window_from_open_batch(self):
        # 容量 3：提交后的 KICK 在 t=0 把 2 个窗口装入尚未封口的开放批次
        # （计划耗时 5.0，t=0.001 取消时仍未完成、未封口）；
        # 取消把窗口从开放批次撤回，不留下空批次，也不产生任何分数。
        slow = {
            ("r1:w0", 1): AttemptOutcome(True, duration=5.0),
            ("r1:w1", 1): AttemptOutcome(True, duration=5.0),
        }
        eng = SimulationEngine(capacity=3, max_padding=2,
                               attempt_plan=plan_from(slow))
        eng.deploy(v1_spec(), when=-1.0)
        eng.submit(Request("r1", "c1", "v1", token_count=6,
                           submit_time=0.0))
        eng.cancel("r1", when=0.001)
        result = eng.run()

        self.assertEqual(result.states["r1"], RequestState.CANCELED)
        self.assertEqual(result.batches, [])
        canceled = result.events(Canceled)
        self.assertEqual(len(canceled), 1)
        self.assertEqual(canceled[0].removed_queued, ())
        self.assertEqual(
            set(canceled[0].removed_from_batch), {"r1:w0", "r1:w1"}
        )
        self.assertEqual(result.emissions["r1"], [])
        self.assertEqual(result.events(StaleResult), [])


    def test_cancel_after_completion_is_ignored(self):
        # 请求在 t=1 即完成，t=10 的取消事件必须被忽略，状态保持 COMPLETED。
        eng = SimulationEngine(capacity=2, max_padding=0)
        eng.deploy(v1_spec(window_size=2, stride=2), when=0.0)
        eng.submit(Request("r1", "c1", "v1", token_count=4,
                           submit_time=0.0))
        eng.cancel("r1", when=10.0)
        result = eng.run()
        self.assertEqual(result.states["r1"], RequestState.COMPLETED)
        self.assertEqual(len(result.emissions["r1"]), 4)
        self.assertEqual(result.events(Canceled), [])

    def test_failed_request_discards_all_late_sibling_results(self):
        # 容量 2、3 个窗口：w0 快速失败两次（0.1 + 0.1），第二次失败在
        # t=0.2 即把请求置为 FAILED；w2 首次尝试耗时 5.0，其结果在请求
        # 已 FAILED 后才到达，必须记为 stale，且请求零流出。
        def plan(window, attempt, now, reused):
            if window.window_id == "r1:w0":
                return AttemptOutcome(False, 0.1, "boom")
            if window.window_id == "r1:w2":
                return AttemptOutcome(True, 5.0)
            return AttemptOutcome(True, 0.1)

        eng = SimulationEngine(capacity=2, max_padding=0, attempt_plan=plan)
        eng.deploy(v1_spec(window_size=2, stride=2, max_attempts=2),
                   when=0.0)
        eng.submit(Request("r1", "c1", "v1", token_count=6))
        result = eng.run()

        self.assertEqual(result.states["r1"], RequestState.FAILED)
        self.assertEqual(result.emissions["r1"], [])
        stale_windows = {e.window_id for e in result.events(StaleResult)}
        self.assertIn("r1:w2", stale_windows)
        succeeded_windows = {
            e.window_id for e in result.events(AttemptSucceeded)
            if e.request_id == "r1"
        }
        # 迟到窗口不得出现成功事件；FAILED 前合法成功的窗口也无法流出分数。
        self.assertTrue(succeeded_windows.isdisjoint(stale_windows))
        # 迟到窗口的尝试账本被标记 stale，而非 success。
        self.assertTrue(
            all(a.outcome == "stale"
                for a in result.attempts_of("r1:w2"))
        )


class RollingUpdateTest(unittest.TestCase):
    def test_each_request_keeps_spec_captured_at_submission(self):
        # 旧规格允许 3 次尝试；t=10 滚动更新为只允许 1 次。
        eng = SimulationEngine(capacity=4, max_padding=1,
                               attempt_plan=lambda w, a, n, r:
                               AttemptOutcome(False, 0.5, "boom"))
        eng.deploy(v1_spec(max_attempts=3), when=0.0)
        eng.submit(Request("r1", "c1", "v1", token_count=4, submit_time=0.0))
        eng.deploy(v1_spec(max_attempts=1, window_size=2, stride=2),
                   when=10.0)
        result = eng.run()

        # r1 仍按提交时的规格重试 3 次。
        self.assertEqual(len(result.attempts_of("r1:w0")), 3)
        self.assertEqual(result.states["r1"], RequestState.FAILED)

    def test_new_request_uses_deployed_version_spec(self):
        eng = SimulationEngine(capacity=4, max_padding=1,
                               score_fn=version_score)
        eng.deploy(VersionSpec("v1", 4, 2, OverlapRule.MEAN), when=0.0)
        eng.deploy(VersionSpec("v2", 4, 2, OverlapRule.SUM,
                               valid_after=10.0), when=10.0)
        eng.submit(Request("old", "c1", "v1", token_count=6,
                           submit_time=0.0))
        eng.submit(Request("new", "c2", "v2", token_count=6,
                           submit_time=12.0))
        result = eng.run()

        new_windows = [w for w in eng._window_index.values()
                       if w.request_id == "new"]
        self.assertTrue(all(w.version_id == "v2" for w in new_windows))
        scores = dict(result.emissions["new"])
        # SUM 规则：重叠位置 2、3 收到两份 +10 偏移的分数。
        self.assertEqual(scores[2], 26.0)
        self.assertEqual(scores[3], 28.0)
        old_scores = dict(result.emissions["old"])
        self.assertEqual(old_scores[2], 3.0)

    def test_version_validity_windows(self):
        early = VersionSpec("v", 4, 2, OverlapRule.FIRST,
                            valid_after=0.0, valid_before=5.0)
        late = VersionSpec("v", 4, 2, OverlapRule.FIRST,
                           valid_after=5.0, valid_before=None)
        self.assertTrue(early.active_at(4.9))
        self.assertFalse(early.active_at(5.0))
        self.assertFalse(late.active_at(4.9))
        self.assertTrue(late.active_at(5.0))


class TrajectoryInvariantTest(unittest.TestCase):
    def test_trace_times_are_non_decreasing_and_bookkeeping_matches(self):
        rng_plan_holder = {}

        def make_plan():
            import random
            rng = random.Random(42)

            def plan(window, attempt, now, reused):
                if rng.random() < 0.4:
                    return AttemptOutcome(False, 0.5, "synthetic-failure")
                return AttemptOutcome(True, 0.5 + rng.random() * 0.5)

            return plan

        eng = SimulationEngine(capacity=3, max_padding=1,
                               attempt_plan=make_plan())
        eng.deploy(v1_spec(max_attempts=4), when=0.0)
        eng.submit(Request("r1", "c1", "v1", token_count=10))
        eng.submit(Request("r2", "c2", "v1", token_count=7))
        eng.submit(Request("r3", "c3", "v1", token_count=4))
        eng.cancel("r3", when=0.7)
        result = eng.run()

        # 轨迹时间单调不减。
        times = [getattr(e, "time") for e in result.trace]
        self.assertEqual(times, sorted(times))

        # 每个物理批次占位自洽：非尾批填充不超限，尾批可超限。
        for sealed in result.events(BatchSealed):
            batch = sealed.batch
            self.assertGreater(batch.used_slots, 0)
            self.assertLessEqual(batch.used_slots, batch.capacity)
            self.assertEqual(sealed.padding_slots, batch.padding_slots)
            if not batch.is_tail:
                self.assertLessEqual(batch.padding_slots, 1)

        # 完成请求的位置严格按序、连续无缺口。
        for rid, state in result.states.items():
            if state == RequestState.COMPLETED:
                positions = [p for p, _ in result.emissions[rid]]
                self.assertEqual(positions, list(range(len(positions))))
                emit_events = [e for e in result.events(Emitted)
                               if e.request_id == rid]
                self.assertEqual([e.position for e in emit_events], positions)

        # 取消请求零流出，且没有任何成功分数块挂在它名下。
        self.assertEqual(result.states["r3"], RequestState.CANCELED)
        self.assertEqual(result.emissions["r3"], [])
        self.assertFalse(
            any(e.request_id == "r3" for e in result.events(AttemptSucceeded))
        )

        # 重试（attempt >= 2）且摘要一致时必须命中前缀重用。
        for started in result.events(AttemptStarted):
            if started.attempt >= 2:
                self.assertTrue(
                    started.prefix_reused,
                    f"{started.window_id} 第 {started.attempt} 次尝试应重用前缀",
                )

        # 每次成功尝试都能在轨迹中找到对应的开始事件。
        started_keys = {
            (e.window_id, e.attempt) for e in result.events(AttemptStarted)
        }
        for ok in result.events(AttemptSucceeded):
            self.assertIn((ok.window_id, ok.attempt), started_keys)


if __name__ == "__main__":
    unittest.main()

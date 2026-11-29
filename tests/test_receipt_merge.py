"""ReceiptMerger 的单元测试。

使用本地合成数据覆盖：
- 正常成功 / 失败传播与逐跳分类翻译
- 局部重试授权（授权级发起、越级拒绝、预算耗尽）
- 备用上游成功保留诊断来源
- 重复终止回执去重
- 父代理超时后迟到成功
- 网关升级期间分类表快照语义
- 未映射类别透传、未知跳、输入校验、pending 状态
"""

import unittest

from receipt_merge import (
    CallChain,
    HopConfig,
    Receipt,
    ReceiptMerger,
    Status,
)


def make_chain() -> CallChain:
    """三跳链：gw（面向调用方） -> mid（可重试、有备用） -> leaf（源头）。"""
    return CallChain(
        hops=(
            HopConfig(
                name="gw",
                classification={
                    "RATE_LIMITED": "TOO_MANY_REQUESTS",
                    "UPSTREAM_UNAVAILABLE": "BAD_GATEWAY",
                    "DEADLINE": "GATEWAY_TIMEOUT",
                },
            ),
            HopConfig(
                name="mid",
                classification={"BUSY": "RATE_LIMITED", "E_CONN": "UPSTREAM_UNAVAILABLE"},
                max_retries=1,
                retryable=("RATE_LIMITED",),
                backup="mid_backup",
            ),
            HopConfig(
                name="leaf",
                classification={"SVC_BUSY": "BUSY", "SVC_DOWN": "E_CONN"},
            ),
        )
    )


def layer(result, hop):
    return next(l for l in result.layers if l.hop == hop)


class TestSuccessAndTranslation(unittest.TestCase):
    def test_success_propagates_and_appears_once(self):
        m = ReceiptMerger(make_chain())
        m.ingest(Receipt(hop="leaf", attempt=1, status=Status.SUCCESS, terminal=True))
        m.ingest(Receipt(hop="mid", attempt=1, status=Status.SUCCESS, terminal=True))
        m.ingest(Receipt(hop="gw", attempt=1, status=Status.SUCCESS, terminal=True))
        r = m.finalize()
        self.assertEqual(r.outcome, "success")
        self.assertIsNone(r.category)
        self.assertEqual([l.classification for l in r.layers], ["success"] * 3)
        self.assertEqual(r.anomalies, ())
        for l in r.layers:
            self.assertEqual(l.anomalies, ())

    def test_fault_translated_per_hop(self):
        m = ReceiptMerger(make_chain())
        m.ingest(Receipt(hop="leaf", attempt=1, status=Status.FAULT,
                         category="SVC_DOWN", terminal=True))
        m.ingest(Receipt(hop="mid", attempt=1, status=Status.FAULT,
                         category="E_CONN", terminal=True))
        m.ingest(Receipt(hop="gw", attempt=1, status=Status.FAULT,
                         category="UPSTREAM_UNAVAILABLE", terminal=True))
        r = m.finalize()
        # 末端唯一结果：调用方看到的是 gw 契约里的类别。
        self.assertEqual(r.outcome, "failure")
        self.assertEqual(r.category, "BAD_GATEWAY")
        # 各层实际分类。
        self.assertEqual(layer(r, "leaf").classification, "E_CONN")
        self.assertEqual(layer(r, "mid").classification, "UPSTREAM_UNAVAILABLE")
        self.assertEqual(layer(r, "gw").classification, "BAD_GATEWAY")

    def test_unmapped_category_passes_through(self):
        m = ReceiptMerger(make_chain())
        m.ingest(Receipt(hop="gw", attempt=1, status=Status.FAULT,
                         category="SOMETHING_NEW", terminal=True))
        r = m.finalize()
        self.assertEqual(r.outcome, "failure")
        self.assertEqual(r.category, "SOMETHING_NEW")
        self.assertEqual(layer(r, "gw").classification, "SOMETHING_NEW")

    def test_pending_when_no_outermost_terminal(self):
        m = ReceiptMerger(make_chain())
        m.ingest(Receipt(hop="leaf", attempt=1, status=Status.SUCCESS, terminal=True))
        r = m.finalize()
        self.assertEqual(r.outcome, "pending")
        self.assertIsNone(r.category)


class TestRetryAuthorization(unittest.TestCase):
    def test_authorized_retry_succeeds(self):
        m = ReceiptMerger(make_chain())
        # 尝试 1：leaf 忙，mid 翻译为 RATE_LIMITED（可重试），获得授权。
        m.ingest(Receipt(hop="leaf", attempt=1, status=Status.FAULT,
                         category="SVC_BUSY", terminal=True))
        m.ingest(Receipt(hop="mid", attempt=1, status=Status.FAULT,
                         category="BUSY", terminal=True))
        # 尝试 2：由 mid 发起（其下游 leaf 先开票也视为 mid 的重试）。
        m.ingest(Receipt(hop="leaf", attempt=2, status=Status.SUCCESS, terminal=True))
        m.ingest(Receipt(hop="mid", attempt=2, status=Status.SUCCESS, terminal=True))
        m.ingest(Receipt(hop="gw", attempt=2, status=Status.SUCCESS, terminal=True))
        r = m.finalize()
        self.assertEqual(r.outcome, "success")
        self.assertEqual(layer(r, "mid").retries_used, 1)
        self.assertEqual(layer(r, "leaf").retries_used, 0)
        self.assertEqual(layer(r, "mid").attempts, (1, 2))
        for l in r.layers:
            self.assertEqual(l.anomalies, ())

    def test_retry_without_authorization_rejected(self):
        m = ReceiptMerger(make_chain())
        # mid 把 E_CONN 翻译为 UPSTREAM_UNAVAILABLE，不在 retryable 中，无授权。
        m.ingest(Receipt(hop="leaf", attempt=1, status=Status.FAULT,
                         category="SVC_DOWN", terminal=True))
        m.ingest(Receipt(hop="mid", attempt=1, status=Status.FAULT,
                         category="E_CONN", terminal=True))
        # 未授权的下一尝试：丢弃并记异常。
        m.ingest(Receipt(hop="mid", attempt=2, status=Status.SUCCESS, terminal=True))
        m.ingest(Receipt(hop="gw", attempt=1, status=Status.FAULT,
                         category="UPSTREAM_UNAVAILABLE", terminal=True))
        r = m.finalize()
        self.assertEqual(r.outcome, "failure")
        self.assertEqual(r.category, "BAD_GATEWAY")
        self.assertEqual(layer(r, "mid").retries_used, 0)
        self.assertIn("unauthorized_retry:attempt=2", layer(r, "mid").anomalies)
        # 未授权回执被丢弃：mid 只观察到尝试 1。
        self.assertEqual(layer(r, "mid").attempts, (1,))

    def test_retry_from_wrong_level_rejected(self):
        m = ReceiptMerger(make_chain())
        # mid 获得授权，但下一尝试的首张开票跳是更外层的 gw。
        m.ingest(Receipt(hop="leaf", attempt=1, status=Status.FAULT,
                         category="SVC_BUSY", terminal=True))
        m.ingest(Receipt(hop="mid", attempt=1, status=Status.FAULT,
                         category="BUSY", terminal=True))
        m.ingest(Receipt(hop="gw", attempt=2, status=Status.FAULT,
                         category="RATE_LIMITED", terminal=True))
        r = m.finalize()
        self.assertIn("unauthorized_retry:attempt=2", layer(r, "gw").anomalies)
        self.assertEqual(layer(r, "mid").retries_used, 0)
        self.assertEqual(r.outcome, "pending")  # gw 的越级回执被丢弃，未终止

    def test_retry_budget_exhausted(self):
        m = ReceiptMerger(make_chain())
        for attempt in (1, 2):
            m.ingest(Receipt(hop="leaf", attempt=attempt, status=Status.FAULT,
                             category="SVC_BUSY", terminal=True))
            m.ingest(Receipt(hop="mid", attempt=attempt, status=Status.FAULT,
                             category="BUSY", terminal=True))
        # max_retries=1 已用尽，第 3 次尝试未授权。
        m.ingest(Receipt(hop="leaf", attempt=3, status=Status.SUCCESS, terminal=True))
        m.ingest(Receipt(hop="gw", attempt=2, status=Status.FAULT,
                         category="RATE_LIMITED", terminal=True))
        r = m.finalize()
        self.assertEqual(r.outcome, "failure")
        self.assertEqual(r.category, "TOO_MANY_REQUESTS")
        self.assertEqual(layer(r, "mid").retries_used, 1)
        self.assertIn("unauthorized_retry:attempt=3", layer(r, "leaf").anomalies)

    def test_skipped_attempt_flagged(self):
        m = ReceiptMerger(make_chain())
        m.ingest(Receipt(hop="leaf", attempt=3, status=Status.SUCCESS, terminal=True))
        r = m.finalize()
        self.assertIn("skipped_attempt:attempt=3", layer(r, "leaf").anomalies)
        self.assertEqual(r.outcome, "pending")


class TestBackupUpstream(unittest.TestCase):
    def test_backup_success_keeps_primary_error_as_diagnostic(self):
        m = ReceiptMerger(make_chain())
        # 主上游失败，转入备用上游后成功。
        m.ingest(Receipt(hop="mid", attempt=1, status=Status.FAULT,
                         category="E_CONN", terminal=False, via="primary"))
        m.ingest(Receipt(hop="mid", attempt=1, status=Status.SUCCESS,
                         terminal=True, via="backup"))
        m.ingest(Receipt(hop="gw", attempt=1, status=Status.SUCCESS, terminal=True))
        r = m.finalize()
        # 面向调用方的成功只出现一次。
        self.assertEqual(r.outcome, "success")
        # 先前错误保留为诊断来源（mid 契约中的翻译类别）。
        self.assertIn("mid:backup_success_after:UPSTREAM_UNAVAILABLE", r.diagnostics)
        self.assertIn("mid:backup_success_after:UPSTREAM_UNAVAILABLE",
                      layer(r, "mid").diagnostics)

    def test_backup_receipt_without_config_flagged(self):
        m = ReceiptMerger(make_chain())
        # leaf 未配置备用上游。
        m.ingest(Receipt(hop="leaf", attempt=1, status=Status.SUCCESS,
                         terminal=True, via="backup"))
        r = m.finalize()
        self.assertIn("unexpected_backup:attempt=1", layer(r, "leaf").anomalies)
        self.assertEqual(r.outcome, "pending")


class TestDuplicateAndLateReceipts(unittest.TestCase):
    def test_duplicate_terminal_receipt_deduped(self):
        m = ReceiptMerger(make_chain())
        dup = Receipt(hop="leaf", attempt=1, status=Status.SUCCESS, terminal=True)
        m.ingest(dup)
        m.ingest(dup)  # 调用阶段重复送达的终止回执
        m.ingest(Receipt(hop="mid", attempt=1, status=Status.SUCCESS, terminal=True))
        m.ingest(Receipt(hop="gw", attempt=1, status=Status.SUCCESS, terminal=True))
        r = m.finalize()
        self.assertEqual(r.outcome, "success")
        self.assertIn("duplicate_terminal:attempt=1", layer(r, "leaf").anomalies)
        # 重复回执不影响观察到的尝试记录。
        self.assertEqual(layer(r, "leaf").attempts, (1,))

    def test_late_success_after_parent_timeout(self):
        m = ReceiptMerger(make_chain())
        # 父代理 gw 先超时，末端结果已定。
        m.ingest(Receipt(hop="gw", attempt=1, status=Status.TIMEOUT,
                         category="DEADLINE", terminal=True))
        # 迟到的成功只记录，不改变结果。
        m.ingest(Receipt(hop="leaf", attempt=1, status=Status.SUCCESS, terminal=True))
        m.ingest(Receipt(hop="mid", attempt=1, status=Status.SUCCESS, terminal=True))
        r = m.finalize()
        self.assertEqual(r.outcome, "timeout")
        self.assertEqual(r.category, "GATEWAY_TIMEOUT")
        self.assertIn("late_success:attempt=1", layer(r, "leaf").anomalies)
        self.assertIn("late_success:attempt=1", layer(r, "mid").anomalies)

    def test_failure_after_terminal_flagged(self):
        m = ReceiptMerger(make_chain())
        m.ingest(Receipt(hop="gw", attempt=1, status=Status.SUCCESS, terminal=True))
        m.ingest(Receipt(hop="leaf", attempt=1, status=Status.FAULT,
                         category="SVC_DOWN", terminal=True))
        r = m.finalize()
        self.assertEqual(r.outcome, "success")  # 成功只出现一次，且不被推翻
        self.assertIn("receipt_after_terminal:attempt=1", layer(r, "leaf").anomalies)


class TestMappingSnapshot(unittest.TestCase):
    def test_inflight_call_uses_startup_mapping_after_upgrade(self):
        table = {"UPSTREAM_5XX": "BAD_GATEWAY"}
        chain = CallChain(hops=(HopConfig(name="gw", classification=table),))
        m = ReceiptMerger(chain)
        # 网关升级：映射表被替换为新契约。
        table["UPSTREAM_5XX"] = "INTERNAL"
        # 已发出的调用仍按启动时的映射解释。
        m.ingest(Receipt(hop="gw", attempt=1, status=Status.FAULT,
                         category="UPSTREAM_5XX", terminal=True))
        r = m.finalize()
        self.assertEqual(r.outcome, "failure")
        self.assertEqual(r.category, "BAD_GATEWAY")


class TestRobustness(unittest.TestCase):
    def test_unknown_hop_flagged(self):
        m = ReceiptMerger(make_chain())
        m.ingest(Receipt(hop="ghost", attempt=1, status=Status.SUCCESS, terminal=True))
        r = m.finalize()
        self.assertIn("unknown_hop:ghost", r.anomalies)
        self.assertEqual(r.outcome, "pending")

    def test_chain_validation(self):
        with self.assertRaises(ValueError):
            CallChain(hops=())
        with self.assertRaises(ValueError):
            CallChain(hops=(HopConfig(name="a"), HopConfig(name="a")))
        with self.assertRaises(ValueError):
            HopConfig(name="a", max_retries=-1)
        with self.assertRaises(ValueError):
            HopConfig(name="a", backup="a")

    def test_receipt_validation(self):
        with self.assertRaises(ValueError):
            Receipt(hop="a", attempt=0, status=Status.SUCCESS)
        with self.assertRaises(ValueError):
            Receipt(hop="a", attempt=1, status=Status.SUCCESS, category="X")
        with self.assertRaises(ValueError):
            Receipt(hop="a", attempt=1, status=Status.FAULT)
        with self.assertRaises(ValueError):
            Receipt(hop="a", attempt=1, status=Status.FAULT,
                    category="X", via="elsewhere")


if __name__ == "__main__":
    unittest.main()

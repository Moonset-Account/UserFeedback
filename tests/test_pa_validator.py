"""pa_validator 的单元测试：全部使用本地合成数据。"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pa_validator import (
    ALL_STATES,
    CallType,
    FindingKind,
    IntercomState,
    LineKind,
    MixerRoute,
    Network,
    Policy,
    REASON_UNAPPROVED_TALKBACK_SOURCE,
    REASON_UNAUTHORIZED_LISTENER,
    VoiceLine,
    validate,
)

HANDSET = IntercomState.HANDSET
HANDS_FREE = IntercomState.HANDS_FREE


def base_network():
    """中心经 M1 向 A/B/C 三区广播；各区留有回话话筒但尚未接线。"""
    net = Network()
    net.add_line(VoiceLine("center_mic", LineKind.MICROPHONE,
                           zone=None, call_type=CallType.BROADCAST))
    for z in ("A", "B", "C"):
        net.add_line(VoiceLine(f"spk_{z}", LineKind.SPEAKER, zone=z))
        net.add_line(VoiceLine(f"mic_{z}", LineKind.MICROPHONE,
                               zone=z, call_type=CallType.TALKBACK))
    net.add_line(VoiceLine("console_spk", LineKind.SPEAKER, zone=None))
    net.add_mixer("M1", inputs=["pgm", "tb"], outputs=["bus", "mon"])
    net.feed("center_mic", "M1", "pgm")
    net.add_route("M1", "pgm", "bus")
    for z in ("A", "B", "C"):
        net.tap("M1", "bus", f"spk_{z}")
    return net


def add_console_talkback(net, zones, states=ALL_STATES, permit_gated=True):
    """接入临时调度席：获批区域话筒经 M2 串接进 M1，送到调度席扬声器。"""
    net.add_mixer("M2", inputs=[f"in_{z}" for z in zones], outputs=["out"])
    for z in zones:
        net.feed(f"mic_{z}", "M2", f"in_{z}",
                 states=states, requires_permit=permit_gated)
        net.add_route("M2", f"in_{z}", "out",
                      states=states, requires_permit=permit_gated)
    net.cascade("M2", "out", "M1", "tb",
                states=states, requires_permit=permit_gated)
    net.add_route("M1", "tb", "mon",
                  states=states, requires_permit=permit_gated)
    net.tap("M1", "mon", "console_spk",
            states=states, requires_permit=permit_gated)


def standard_policy(**overrides):
    kwargs = dict(
        broadcast={"A", "B", "C"},
        talkback=(),  # 任何区域都不应听到回话，只有调度席可以
        talkback_sources={"A", "B"},
        expect_broadcast_to={"A", "B", "C"},
        expect_talkback_from={"A", "B"},
    )
    kwargs.update(overrides)
    return Policy.allow(**kwargs)


class TestBroadcastOnly(unittest.TestCase):
    def test_plain_broadcast_is_clean(self):
        net = base_network()
        # 尚未接入调度席：无回话批准、无回话覆盖要求
        report = validate(net, standard_policy(
            talkback_sources=(), expect_talkback_from=()))
        self.assertTrue(report.ok)
        self.assertEqual(report.findings, ())

    def test_missing_broadcast_coverage_is_reported_per_state(self):
        net = base_network()
        # 拆掉 C 区扬声器支线：C 听不到中心广播
        net2 = Network()
        net2.add_line(VoiceLine("center_mic", LineKind.MICROPHONE,
                                zone=None, call_type=CallType.BROADCAST))
        for z in ("A", "B"):
            net2.add_line(VoiceLine(f"spk_{z}", LineKind.SPEAKER, zone=z))
        net2.add_mixer("M1", inputs=["pgm"], outputs=["bus"])
        net2.feed("center_mic", "M1", "pgm")
        net2.add_route("M1", "pgm", "bus")
        for z in ("A", "B"):
            net2.tap("M1", "bus", f"spk_{z}")
        report = validate(net2, standard_policy(
            talkback_sources=(), expect_talkback_from=()))
        self.assertFalse(report.ok)
        missing = report.missing_coverage
        self.assertEqual(len(missing), len(ALL_STATES))
        for f in missing:
            self.assertEqual(f.kind, FindingKind.MISSING_COVERAGE)
            self.assertEqual(f.call_type, CallType.BROADCAST)
            self.assertEqual(f.sink_zone, "C")
        self.assertEqual(report.leaks, ())
        del net  # base 网络本身不受影响


class TestConsoleTalkback(unittest.TestCase):
    def test_approved_talkback_reaches_console_only(self):
        net = base_network()
        add_console_talkback(net, {"A", "B"})
        report = validate(net, standard_policy())
        self.assertTrue(report.ok)

    def test_crosspatched_talkback_leaks_to_unrelated_zones(self):
        net = base_network()
        add_console_talkback(net, {"A", "B"})
        # 配置失误：回话监听总线被并进了广播总线
        net.add_route("M1", "tb", "bus", requires_permit=True)
        report = validate(net, standard_policy())
        self.assertFalse(report.ok)
        leaks = report.leaks
        # A、B 两路回话 × 三个区域扬声器 × 两个状态
        self.assertEqual(len(leaks), 2 * 3 * 2)
        # 调度席自己听到回话不算越权
        self.assertNotIn("console_spk", {f.sink_line for f in leaks})
        # 归因：违规链上的混音配置项
        f = next(f for f in leaks
                 if f.source_line == "mic_A" and f.sink_line == "spk_C")
        self.assertEqual(f.source_zone, "A")
        self.assertEqual(f.sink_zone, "C")
        self.assertEqual(f.reasons, (REASON_UNAUTHORIZED_LISTENER,))
        self.assertEqual(
            set(f.routes),
            {MixerRoute("M2", "in_A", "out", ALL_STATES, True),
             MixerRoute("M1", "tb", "bus", ALL_STATES, True)})

    def test_unapproved_talkback_source_is_flagged(self):
        net = base_network()
        # C 区不在批准范围内，却被误接进了回话混音器
        add_console_talkback(net, {"A", "B", "C"})
        report = validate(net, standard_policy())
        leaks = [f for f in report.leaks if f.source_line == "mic_C"]
        self.assertTrue(leaks)
        for f in leaks:
            self.assertEqual(f.sink_line, "console_spk")
            self.assertEqual(f.reasons, (REASON_UNAPPROVED_TALKBACK_SOURCE,))
        # 获批的 A、B 不产生任何发现
        self.assertFalse([f for f in report.leaks
                          if f.source_line in ("mic_A", "mic_B")])

    def test_missing_talkback_coverage_is_reported(self):
        net = base_network()
        add_console_talkback(net, {"A"})  # B 获批但没接线
        report = validate(net, standard_policy())
        missing = [f for f in report.missing_coverage
                   if f.call_type is CallType.TALKBACK]
        self.assertEqual(len(missing), len(ALL_STATES))
        for f in missing:
            self.assertEqual(f.source_zone, "B")


class TestStateDependentRouting(unittest.TestCase):
    def test_branch_active_only_in_hands_free_leaks_only_there(self):
        net = base_network()
        add_console_talkback(net, {"A"})
        # 同一支线在免提状态下被并到 C 区扬声器（听筒状态不参与）
        net.tap("M1", "mon", "spk_C",
                states={HANDS_FREE}, requires_permit=True)
        report = validate(net, standard_policy(
            talkback_sources={"A"}, expect_talkback_from={"A"}))
        self.assertFalse(report.ok)
        self.assertEqual({f.state for f in report.leaks}, {HANDS_FREE})
        self.assertEqual({f.sink_line for f in report.leaks}, {"spk_C"})

    def test_half_duplex_complementary_branches(self):
        """半双工交错：B 区听筒状态回话、免提状态只听广播。"""
        net = base_network()
        net.add_mixer("M2", inputs=["in_B"], outputs=["out"])
        net.feed("mic_B", "M2", "in_B",
                 states={HANDSET}, requires_permit=True)
        net.add_route("M2", "in_B", "out",
                      states={HANDSET}, requires_permit=True)
        net.cascade("M2", "out", "M1", "tb",
                    states={HANDSET}, requires_permit=True)
        net.add_route("M1", "tb", "mon",
                      states={HANDSET}, requires_permit=True)
        net.tap("M1", "mon", "console_spk",
                states={HANDSET}, requires_permit=True)
        policy = Policy.allow(
            broadcast={"A", "B", "C"},
            talkback_sources={HANDSET: {"B"}},
            expect_broadcast_to={"A", "B", "C"},
            expect_talkback_from={HANDSET: {"B"}},
        )
        report = validate(net, policy)
        self.assertTrue(report.ok)
        # 交错失误：听筒状态下回话被并进广播总线 → 只在听筒状态泄漏
        net.add_route("M1", "tb", "bus",
                      states={HANDSET}, requires_permit=True)
        report = validate(net, policy)
        self.assertEqual({f.state for f in report.leaks}, {HANDSET})
        self.assertEqual({f.source_line for f in report.leaks}, {"mic_B"})
        f = next(f for f in report.leaks if f.sink_line == "spk_A")
        self.assertEqual(
            set(f.routes),
            {MixerRoute("M2", "in_B", "out", frozenset({HANDSET}), True),
             MixerRoute("M1", "tb", "bus", frozenset({HANDSET}), True)})


class TestCascadeChain(unittest.TestCase):
    def test_attribution_spans_all_mixers_in_chain(self):
        net = base_network()
        net.add_mixer("M2", inputs=["in_A"], outputs=["out"])
        net.add_mixer("M3", inputs=["x"], outputs=["y"])
        net.feed("mic_A", "M2", "in_A", requires_permit=True)
        net.add_route("M2", "in_A", "out", requires_permit=True)
        net.cascade("M2", "out", "M3", "x", requires_permit=True)
        net.add_route("M3", "x", "y", requires_permit=True)
        net.cascade("M3", "y", "M1", "tb", requires_permit=True)
        net.add_route("M1", "tb", "mon", requires_permit=True)
        net.tap("M1", "mon", "console_spk", requires_permit=True)
        # 失误：M3 的输出同时并进了广播输入
        net.cascade("M3", "y", "M1", "pgm", requires_permit=True)
        report = validate(net, standard_policy(
            talkback_sources={"A"}, expect_talkback_from={"A"}))
        f = next(f for f in report.leaks
                 if f.source_line == "mic_A" and f.sink_line == "spk_C")
        self.assertEqual(
            set(f.routes),
            {MixerRoute("M2", "in_A", "out", ALL_STATES, True),
             MixerRoute("M3", "x", "y", ALL_STATES, True),
             MixerRoute("M1", "pgm", "bus")})


class TestPermitExpiry(unittest.TestCase):
    def test_expiry_keeps_broadcast_drops_talkback(self):
        net = base_network()
        add_console_talkback(net, {"A", "B"})
        policy = standard_policy()
        active = validate(net, policy, permit_active=True)
        self.assertTrue(active.ok)
        expired = validate(net, policy, permit_active=False)
        self.assertTrue(expired.ok)  # 广播仍在，回话支路已失效
        self.assertEqual(expired.leaks, ())
        self.assertEqual(expired.missing_coverage, ())

    def test_expiry_flags_talkback_left_ungated(self):
        net = base_network()
        # 施工失误：回话支路没有标记 requires_permit
        add_console_talkback(net, {"A", "B"}, permit_gated=False)
        expired = validate(net, standard_policy(), permit_active=False)
        self.assertFalse(expired.ok)
        sinks = {f.sink_line for f in expired.leaks}
        self.assertEqual(sinks, {"console_spk"})
        for f in expired.leaks:
            self.assertEqual(f.call_type, CallType.TALKBACK)
            self.assertEqual(f.sink_zone, None)
            self.assertIn(REASON_UNAUTHORIZED_LISTENER, f.reasons)
            self.assertIn(REASON_UNAPPROVED_TALKBACK_SOURCE, f.reasons)
        # 广播覆盖在过期后依然完整
        self.assertEqual(expired.missing_coverage, ())


class TestConstructionErrors(unittest.TestCase):
    def test_invalid_topologies_are_rejected(self):
        net = base_network()
        with self.assertRaises(ValueError):
            net.feed("spk_A", "M1", "pgm")            # 扬声器不能作馈源
        with self.assertRaises(ValueError):
            net.tap("M1", "bus", "mic_A")             # 话筒不能作收听端
        with self.assertRaises(ValueError):
            net.feed("mic_A", "M1", "bus")            # 端口方向不符
        with self.assertRaises(ValueError):
            net.tap("M1", "pgm", "spk_A")             # 端口方向不符
        with self.assertRaises(ValueError):
            net.cascade("M1", "bus", "M9", "in")      # 未知混音器
        with self.assertRaises(ValueError):
            net.add_route("M1", "pgm", "nope")        # 未知输出端口
        with self.assertRaises(ValueError):
            net.feed("mic_A", "M1", "pgm", states=set())  # 空状态集
        with self.assertRaises(ValueError):
            net.add_line(VoiceLine("center_mic", LineKind.MICROPHONE,
                                   call_type=CallType.BROADCAST))  # 重名
        with self.assertRaises(ValueError):
            VoiceLine("bad", LineKind.MICROPHONE)     # 话筒缺通话类型
        with self.assertRaises(ValueError):
            VoiceLine("bad", LineKind.SPEAKER,
                      call_type=CallType.BROADCAST)   # 扬声器带通话类型


if __name__ == "__main__":
    unittest.main()

"""连续性引擎的单元测试：几何裁剪、遮挡、滚动重叠接续、会话隔离、边界。"""

import unittest

from signoff.engine import (
    build_atoms,
    build_episodes,
    complement_ranges,
    covers_interval,
    evaluate_clause,
    merged_ranges,
    subtract_rect,
    union_time_length,
)
from signoff.model import CharRange, Clause, Occlusion, Session, VisibilityReport

TEXT = "ABCDEFGHIJ" * 12  # 长度 120，便于按偏移构造窗口


def clause(start: int = 0, end: int = 100, required: float = 3.0, cid: str = "c1") -> Clause:
    return Clause(cid, "p1", "v1", start, end, required)


def report(oid: str, sid: str, t0: float, t1: float, ranges, note: str = "") -> VisibilityReport:
    return VisibilityReport(oid, sid, t0, t1, ranges, note=note)


def cr(s: int, e: int, pid: str = "p1", ver: str = "v1") -> CharRange:
    return CharRange(pid, ver, s, e)


class GeometryTests(unittest.TestCase):
    def test_merged_and_complement(self) -> None:
        self.assertEqual(merged_ranges([(0, 40), (30, 70), (80, 100)]), [[0, 70], [80, 100]])
        self.assertTrue(covers_interval([[0, 50], [50, 100]], 0, 100))
        self.assertFalse(covers_interval([[0, 49], [50, 100]], 0, 100))
        self.assertEqual(complement_ranges([[0, 70]], 0, 100), [[70, 100]])
        self.assertEqual(complement_ranges([], 10, 20), [[10, 20]])

    def test_union_time_length_dedups_overlap(self) -> None:
        self.assertAlmostEqual(union_time_length([(0, 3), (3, 7)]), 7.0)
        self.assertAlmostEqual(union_time_length([(0, 5), (4, 9)]), 9.0)
        self.assertAlmostEqual(union_time_length([(0, 10), (2, 4)]), 10.0)

    def test_subtract_global_occlusion_splits_time(self) -> None:
        pieces = subtract_rect((0.0, 10.0, 0, 100), (4.0, 6.0, None, None))
        times = sorted((t0, t1) for t0, t1, _w0, _w1 in pieces)
        self.assertEqual(times, [(0.0, 4.0), (6.0, 10.0)])

    def test_subtract_range_occlusion_splits_char(self) -> None:
        pieces = subtract_rect((0.0, 10.0, 0, 100), (None, None, 40, 60))
        chars = sorted((w0, w1) for _t0, _t1, w0, w1 in pieces)
        self.assertEqual(chars, [(0, 40), (60, 100)])

    def test_subtract_non_overlapping_cut_keeps_rect(self) -> None:
        pieces = subtract_rect((0.0, 10.0, 0, 100), (20.0, 30.0, None, None))
        self.assertEqual(pieces, [(0.0, 10.0, 0, 100)])


class QualificationTests(unittest.TestCase):
    def test_single_window_full_clause_qualifies(self) -> None:
        c = clause(required=3.0)
        sessions = {"s1": Session("s1", "phone")}
        obs = [report("o1", "s1", 0, 5, [cr(0, 100)])]
        ev = evaluate_clause(c, sessions, obs, [])
        self.assertTrue(ev.satisfied_by_engine)
        ep = ev.sessions[0].episodes[0]
        self.assertTrue(ep.qualifies)
        self.assertAlmostEqual(ep.dwell_seconds, 5.0)
        self.assertEqual(ep.observation_ids, ["o1"])

    def test_duration_boundary_is_inclusive(self) -> None:
        sessions = {"s1": Session("s1", "phone")}
        for duration, expected in ((3.0, True), (2.999, False), (2.0, False)):
            with self.subTest(duration=duration):
                c = clause(required=3.0)
                obs = [report("o1", "s1", 0, duration, [cr(0, 100)])]
                ev = evaluate_clause(c, sessions, obs, [])
                self.assertEqual(ev.satisfied_by_engine, expected)

    def test_scroll_overlap_continues_chain(self) -> None:
        c = clause(0, 100, required=4.0)
        sessions = {"s-phone": Session("s-phone", "phone-1")}
        obs = [
            report("o1", "s-phone", 0, 3, [cr(0, 60)]),
            report("o2", "s-phone", 3, 7, [cr(40, 100)]),  # 重叠 [40,60)，时间首尾相接
        ]
        ev = evaluate_clause(c, sessions, obs, [])
        self.assertTrue(ev.satisfied_by_engine)
        self.assertEqual(len(ev.sessions), 1)
        eps = ev.sessions[0].episodes
        self.assertEqual(len(eps), 1)  # 两个原子连通为一条轨道
        ep = eps[0]
        self.assertTrue(ep.covers_full_clause)
        self.assertAlmostEqual(ep.dwell_seconds, 7.0)
        self.assertEqual(ep.observation_ids, ["o1", "o2"])
        self.assertEqual(ep.link_count, 1)

    def test_overlapping_time_windows_union_does_not_double_count(self) -> None:
        c = clause(0, 100, required=4.0)
        sessions = {"s1": Session("s1", "phone")}
        obs = [
            report("o1", "s1", 0, 5, [cr(0, 60)]),
            report("o2", "s1", 4, 9, [cr(40, 100)]),
        ]
        ep = evaluate_clause(c, sessions, obs, []).sessions[0].episodes[0]
        self.assertAlmostEqual(ep.dwell_seconds, 9.0)  # 并集 [0,9)

    def test_char_adjacent_without_overlap_is_a_jump(self) -> None:
        # [0,50) 与 [50,100) 仅端点相接，没有正长度重叠 => 不允许接续
        c = clause(0, 100, required=1.0)
        sessions = {"s1": Session("s1", "phone")}
        obs = [
            report("o1", "s1", 0, 10, [cr(0, 50)]),
            report("o2", "s1", 10, 20, [cr(50, 100)]),
        ]
        ev = evaluate_clause(c, sessions, obs, [])
        self.assertFalse(ev.satisfied_by_engine)
        self.assertEqual(len(ev.sessions[0].episodes), 2)

    def test_time_gap_breaks_chain_but_tolerance_links(self) -> None:
        c = clause(0, 100, required=4.0)
        sessions = {"s1": Session("s1", "phone")}
        obs = [
            report("o1", "s1", 0, 2, [cr(0, 60)]),
            report("o2", "s1", 3, 6, [cr(40, 100)]),  # 1 秒空档
        ]
        ev_strict = evaluate_clause(c, sessions, obs, [], gap_tolerance=0.0)
        self.assertFalse(ev_strict.satisfied_by_engine)
        self.assertEqual(len(ev_strict.sessions[0].episodes), 2)

        ev_tol = evaluate_clause(c, sessions, obs, [], gap_tolerance=1.0)
        self.assertTrue(ev_tol.satisfied_by_engine)
        self.assertEqual(len(ev_tol.sessions[0].episodes), 1)

    def test_global_occlusion_splits_dwell_below_threshold(self) -> None:
        c = clause(0, 10, required=5.0)
        sessions = {"s1": Session("s1", "phone")}
        obs = [report("o1", "s1", 0, 10, [cr(0, 10)])]
        ocs = [Occlusion("oc1", 3.0, 7.0, reason="弹窗")]
        ev = evaluate_clause(c, sessions, obs, ocs)
        self.assertFalse(ev.satisfied_by_engine)
        eps = ev.sessions[0].episodes
        self.assertEqual(len(eps), 2)
        self.assertTrue(all(not e.qualifies for e in eps))
        self.assertEqual(sorted(e.dwell_seconds for e in eps), [3.0, 3.0])

    def test_range_occlusion_removes_chars(self) -> None:
        c = clause(0, 10, required=1.0)
        sessions = {"s1": Session("s1", "phone")}
        obs = [report("o1", "s1", 0, 10, [cr(0, 10)])]
        ocs = [Occlusion("oc1", 0.0, 10.0, ranges=[cr(2, 8)])]
        ev = evaluate_clause(c, sessions, obs, ocs)
        self.assertFalse(ev.satisfied_by_engine)
        covered = [r for e in ev.sessions[0].episodes for r in e.covered_ranges]
        self.assertEqual(merged_ranges(covered), [[0, 2], [8, 10]])

    def test_occlusion_scoped_to_other_session_ignored(self) -> None:
        c = clause(0, 10, required=3.0)
        sessions = {
            "phone": Session("phone", "phone-1"),
            "kiosk": Session("kiosk", "kiosk-1"),
        }
        obs = [report("o1", "phone", 0, 5, [cr(0, 10)])]
        ocs = [Occlusion("oc1", 0.0, 5.0, session_id="kiosk")]
        ev = evaluate_clause(c, sessions, obs, ocs)
        self.assertTrue(ev.satisfied_by_engine)

    def test_device_sessions_never_concatenate(self) -> None:
        c = clause(0, 100, required=10.0)
        sessions = {
            "phone": Session("phone", "phone-1"),
            "kiosk": Session("kiosk", "kiosk-1"),
        }
        obs = [
            report("p1", "phone", 0, 6, [cr(0, 100)]),
            report("k1", "kiosk", 100, 106, [cr(0, 100)]),
        ]
        ev = evaluate_clause(c, sessions, obs, [])
        self.assertFalse(ev.satisfied_by_engine)
        self.assertEqual({se.session_id for se in ev.sessions}, {"phone", "kiosk"})
        self.assertEqual(max(se.best_dwell_seconds for se in ev.sessions), 6.0)

    def test_interleaved_cross_device_overlap_does_not_chain(self) -> None:
        # 关键交错：两台设备的窗口在时间与字符上都重叠，全局拼接会“假达标”，
        # 但同一已认证会话内各自都未覆盖整条条款。
        c = clause(0, 100, required=2.0)
        sessions = {
            "phone": Session("phone", "phone-1"),
            "kiosk": Session("kiosk", "kiosk-1"),
        }
        obs = [
            report("p1", "phone", 0, 2, [cr(0, 60)]),
            report("k1", "kiosk", 1, 3, [cr(40, 100)]),
        ]
        ev = evaluate_clause(c, sessions, obs, [])
        self.assertFalse(ev.satisfied_by_engine)
        self.assertEqual(ev.never_visible_ranges, [])  # 跨设备并集覆盖全部字符
        phone = next(se for se in ev.sessions if se.session_id == "phone")
        kiosk = next(se for se in ev.sessions if se.session_id == "kiosk")
        self.assertFalse(phone.best_full_cover)
        self.assertFalse(kiosk.best_full_cover)

    def test_unauthenticated_session_excluded(self) -> None:
        c = clause(0, 10, required=1.0)
        sessions = {"bad": Session("bad", "device-x", authenticated=False)}
        obs = [report("o1", "bad", 0, 100, [cr(0, 10)])]
        ev = evaluate_clause(c, sessions, obs, [])
        self.assertFalse(ev.satisfied_by_engine)
        self.assertEqual(ev.sessions, [])
        self.assertEqual(ev.unauthenticated_observation_count, 1)

    def test_cutoff_clips_evidence(self) -> None:
        c = clause(0, 10, required=5.0)
        sessions = {"s1": Session("s1", "phone")}
        obs = [report("o1", "s1", 0, 10, [cr(0, 10)])]
        self.assertFalse(evaluate_clause(c, sessions, obs, [], cutoff=4.0).satisfied_by_engine)
        self.assertTrue(evaluate_clause(c, sessions, obs, [], cutoff=5.0).satisfied_by_engine)
        late = [report("o2", "s1", 10, 20, [cr(0, 10)])]
        ev = evaluate_clause(c, sessions, late, [], cutoff=5.0)
        self.assertEqual(ev.sessions, [])

    def test_other_version_ranges_ignored(self) -> None:
        c = clause(0, 10, required=1.0, cid="c1")
        sessions = {"s1": Session("s1", "phone")}
        obs = [report("o1", "s1", 0, 10, [cr(0, 10, ver="v2")])]
        atoms = build_atoms(c, sessions, obs, [])
        self.assertEqual(atoms, {})
        ev = evaluate_clause(c, sessions, obs, [])
        self.assertFalse(ev.satisfied_by_engine)

    def test_build_episodes_groups_atoms(self) -> None:
        c = clause(0, 100)
        atoms = build_atoms(
            c,
            {"s1": Session("s1", "d")},
            [report("o1", "s1", 0, 10, [cr(0, 100)])],
            [],
        )["s1"]
        eps = build_episodes(c, "s1", "d", atoms, 0.0)
        self.assertEqual(len(eps), 1)
        self.assertEqual(eps[0].atom_ids, atoms[0].atom_id and [a.atom_id for a in atoms])


if __name__ == "__main__":
    unittest.main()

"""优化正确性：暴力枚举（全排列 x 档位组合）作为参照，与 DP 规划对比。

暴力实现独立于规划器，直接重放每一种 (帧顺序, 档位分配) 的所有前缀，
按 (如期字节最大, 末尾占用时刻最小) 的字典序取最优。
另含 12 帧规模性能测试与回放负例。
"""

import itertools
import random
import time
import unittest
from dataclasses import replace

from onu_scheduler import Frame, Gear, Scenario, Terminal, plan, replay
from onu_scheduler.planner import _tx_slots


def brute_force_optimum(scenario: Scenario) -> tuple[int, int]:
    """返回 (最大如期字节, 该字节下最小 tail)。"""
    frames = scenario.frames
    n = len(frames)
    gear_choices = []
    for frame in frames:
        terminal = scenario.terminal(frame.terminal_id)
        gear_choices.append([g.gear_id for g in terminal.gears])

    best_bytes = 0
    best_tail = 0

    def consider(order, choices):
        nonlocal best_bytes, best_tail
        cursor = 0
        total_bytes = 0
        prev_tid = None
        prev_gear = None
        for pos, idx in enumerate(order):
            frame = frames[idx]
            terminal = scenario.terminal(frame.terminal_id)
            gear_id = choices[idx]
            gear = terminal.gear(gear_id)
            duration = _tx_slots(frame, gear.rate)
            if prev_tid is None:
                start = terminal.rtt + terminal.processing_time + scenario.preamble
            elif prev_tid == frame.terminal_id and prev_gear == gear_id:
                start = cursor
            else:
                gap = terminal.guard_between(prev_gear, gear_id)
                earliest_frame = (
                    terminal.rtt + terminal.processing_time + scenario.preamble
                )
                start = max(
                    cursor + gap + scenario.preamble, earliest_frame
                )
            end = start + duration
            if end > frame.deadline:
                return  # 该前缀之后的帧也无法在这条顺序上如期，剪枝
            if scenario.period is not None and end > scenario.period:
                return
            cursor = end
            total_bytes += frame.bytes_
            prev_tid = frame.terminal_id
            prev_gear = gear_id
            if (total_bytes > best_bytes
                    or (total_bytes == best_bytes and cursor < best_tail)
                    or (total_bytes > 0 and best_bytes == 0)):
                best_bytes = total_bytes
                best_tail = cursor

    for perm in itertools.permutations(range(n)):
        for choices in itertools.product(*gear_choices):
            consider(perm, choices)
    return best_bytes, best_tail


def random_scenario(rng: random.Random, n: int) -> Scenario:
    terminal_count = rng.randint(2, 3)
    terminals = []
    rates_pool = [(5,), (5, 20), (2, 8)]
    for t in range(terminal_count):
        rates = rng.choice(rates_pool)
        gears = tuple(Gear(f"g{r}", r) for r in rates)
        guard = {}
        for a in gears:
            for b in gears:
                if a.gear_id != b.gear_id:
                    guard[(a.gear_id, b.gear_id)] = rng.randint(0, 4)
        terminals.append(Terminal(
            f"T{t}", rng.randint(0, 5), rng.randint(0, 3), gears, guard
        ))
    preamble = rng.randint(0, 4)
    frames = []
    for i in range(n):
        terminal = rng.choice(terminals)
        frames.append(Frame(
            f"f{i}",
            terminal.terminal_id,
            rng.randint(1, 40),
            rng.choice([8, 12, 20, 40, 1000]),  # 含紧 deadline 与宽松 deadline
        ))
    period = rng.choice([None, None, rng.randint(15, 45)])
    return Scenario(tuple(terminals), tuple(frames), preamble, period)


class OptimalityTests(unittest.TestCase):
    def test_matches_brute_force_on_random_cases(self):
        rng = random.Random(20261130)
        for trial in range(40):
            n = rng.randint(1, 6)
            scenario = random_scenario(rng, n)
            schedule = plan(scenario)
            report = replay(scenario, schedule)
            self.assertTrue(report.ok, f"trial={trial} {report.violations}")

            expected_bytes, expected_tail = brute_force_optimum(scenario)
            self.assertEqual(
                schedule.on_time_bytes, expected_bytes,
                f"trial={trial} 字节目标不符",
            )
            self.assertEqual(
                schedule.tail_time, expected_tail,
                f"trial={trial} tail 目标不符（字节相同）",
            )

    def test_twelve_frames_scale_and_replay(self):
        rng = random.Random(42)
        scenario = random_scenario(rng, 12)
        start = time.perf_counter()
        schedule = plan(scenario)
        elapsed = time.perf_counter() - start
        self.assertLess(elapsed, 10.0, f"12 帧规划耗时 {elapsed:.2f}s 超出预算")
        report = replay(scenario, schedule)
        self.assertTrue(report.ok, report.violations)
        # 字节与帧集合自洽
        by_id = {f.frame_id: f for f in scenario.frames}
        self.assertEqual(
            schedule.on_time_bytes,
            sum(by_id[fid].bytes_ for fid in schedule.selected_frame_ids),
        )
        self.assertLessEqual(len(schedule.selected_frame_ids), 12)

    def test_lexicographic_tail_tie_break_handcrafted(self):
        # 两帧都能如期；同档位同终端只开一次光，tail 取最早布局右端点。
        terminal = Terminal("A", 1, 1, (Gear("g", 10),), {})
        frames = (Frame("f1", "A", 10, 100), Frame("f2", "A", 20, 100))
        scenario = Scenario((terminal,), frames, preamble=2)
        schedule = plan(scenario)
        # rtt2+proc1+pre2=5 开始；f1 占 1 时隙，f2 占 2 时隙 => tail=8
        self.assertEqual(schedule.on_time_bytes, 30)
        self.assertEqual(schedule.tail_time, 8)
        expected_bytes, expected_tail = brute_force_optimum(scenario)
        self.assertEqual((30, 8), (expected_bytes, expected_tail))

    def test_bytes_priority_over_tail(self):
        # f1 字节很大但 deadline 宽松；f2 字节为 1 且 deadline 极紧，
        # 任何可行方案都应优先保证总字节；暴力参照复核字典序。
        t_a = Terminal("A", 0, 0, (Gear("g", 4),), {})
        t_b = Terminal("B", 2, 0, (Gear("g", 4),), {})
        frames = (
            Frame("big", "A", 37, 50),
            Frame("small", "B", 1, 6),
            Frame("mid", "A", 13, 50),
        )
        scenario = Scenario((t_a, t_b), frames, preamble=1)
        schedule = plan(scenario)
        self.assertTrue(replay(scenario, schedule).ok)
        expected = brute_force_optimum(scenario)
        self.assertEqual((schedule.on_time_bytes, schedule.tail_time), expected)

    def test_replay_detects_overlap_tampering(self):
        terminal = Terminal("A", 1, 0, (Gear("g", 10),), {})
        frames = (Frame("f1", "A", 10, 100), Frame("f2", "A", 10, 100))
        scenario = Scenario((terminal,), frames, preamble=2)
        schedule = plan(scenario)
        self.assertTrue(replay(scenario, schedule).ok)

        # 篡改：把唯一突发的开始时刻前移，制造与授权链路矛盾且越过最早时刻。
        burst = schedule.center_timetable[0]
        tampered_burst = replace(burst, center_start=0, grant_send_time=-5)
        tampered = replace(schedule, center_timetable=(tampered_burst,))
        report = replay(scenario, tampered)
        self.assertFalse(report.ok)
        self.assertTrue(report.violations)

    def test_replay_detects_missed_deadline_tampering(self):
        terminal = Terminal("A", 1, 0, (Gear("g", 10),), {})
        frame = Frame("f1", "A", 10, 100)
        scenario = Scenario((terminal,), (frame,), preamble=2)
        schedule = plan(scenario)
        burst = schedule.center_timetable[0]
        bad_window = replace(burst.frames[0], end=999)
        tampered_burst = replace(burst, frames=(bad_window,), center_end=999)
        tampered = replace(
            schedule,
            center_timetable=(tampered_burst,),
            frame_center_windows={"f1": bad_window},
            tail_time=999,
        )
        report = replay(scenario, tampered)
        self.assertFalse(report.ok)
        self.assertTrue(any("最晚抵达" in msg or "周期" in msg for msg in report.violations))


if __name__ == "__main__":
    unittest.main()

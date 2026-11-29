"""端到端合成数据演示：三终端、多档位、保护间隔、紧 deadline 与交错重排。"""

from onu_scheduler import (
    Frame,
    Gear,
    Scenario,
    Terminal,
    plan,
    replay,
    render_schedule,
)


def main() -> None:
    t_a = Terminal(
        "A",
        one_way_delay=3,
        processing_time=2,
        gears=(Gear("slow", 4), Gear("fast", 16)),
        guard={("slow", "fast"): 2, ("fast", "slow"): 5},
    )
    t_b = Terminal(
        "B",
        one_way_delay=1,
        processing_time=1,
        gears=(Gear("fast", 8),),
        guard={},
    )
    t_c = Terminal(
        "C",
        one_way_delay=5,
        processing_time=0,
        gears=(Gear("mid", 6),),
        guard={("fast", "mid"): 3},
    )
    frames = (
        Frame("a1", "A", 30, 60),
        Frame("b1", "B", 12, 20),
        Frame("c1", "C", 18, 60),
        Frame("a2", "A", 8, 60),
        Frame("b2", "B", 24, 60),
        Frame("a3", "A", 40, 60),
    )
    scenario = Scenario((t_a, t_b, t_c), frames, preamble=2, period=60)
    schedule = plan(scenario)
    report = replay(scenario, schedule)
    print(render_schedule(scenario, schedule))
    print()
    print(f"回放通过: {report.ok}")
    if report.violations:
        print("违规:", report.violations)
    if report.warnings:
        print("提示:", report.warnings)


if __name__ == "__main__":
    main()

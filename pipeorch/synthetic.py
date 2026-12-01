"""Local synthetic instances used by the test suite and the demo script.

Nothing here touches the network or real pipelines; all numbers are made up
but chosen so that the information structure and the cold/hot accounting are
hand-checkable.
"""

from __future__ import annotations

from .model import (
    BuildConfig,
    FaultCondition,
    ForbiddenPattern,
    ImageStartTime,
    Instance,
)


def demo_instance() -> Instance:
    """Maximum-envelope instance: 6 configs, 4 conditions, 3 rounds, 2 slots.

    Switch space: ``os ∈ {linux, windows}``, ``cc ∈ {gcc, clang}``,
    ``opt ∈ {on, off}`` (the forbidden LTO combination adds the value
    ``lto`` that no allowed config uses).

    Failure vectors over ``c0..c5`` (1 = build fails under that scenario):

    * normal       : 000000
    * f_gcc_on     : 100100   (cc=gcc & opt=on -> c0, c3)
    * f_win        : 000110   (os=windows      -> c3, c4)
    * f_clang_off  : 000011   (cc=clang & opt=off -> c4, c5)
    * f_linux_clang: 001001   (os=linux & cc=clang -> c2, c5)

    All five vectors are distinct, so every scenario is separable in
    principle; the solver must additionally survive one erased result.
    """
    configs = [
        BuildConfig("c0", {"os": "linux", "cc": "gcc", "opt": "on"}, "img-gcc",
                    label="linux/gcc/opt=on"),
        BuildConfig("c1", {"os": "linux", "cc": "gcc", "opt": "off"}, "img-gcc",
                    label="linux/gcc/opt=off"),
        BuildConfig("c2", {"os": "linux", "cc": "clang", "opt": "on"}, "img-clang",
                    label="linux/clang/opt=on"),
        BuildConfig("c3", {"os": "windows", "cc": "gcc", "opt": "on"}, "img-win-gcc",
                    label="windows/gcc/opt=on"),
        BuildConfig("c4", {"os": "windows", "cc": "clang", "opt": "off"}, "img-win-clang",
                    label="windows/clang/opt=off"),
        BuildConfig("c5", {"os": "linux", "cc": "clang", "opt": "off"}, "img-clang",
                    label="linux/clang/opt=off"),
    ]
    conditions = [
        FaultCondition("f_gcc_on", {"cc": "gcc", "opt": "on"},
                      description="GCC with optimization enabled"),
        FaultCondition("f_win", {"os": "windows"},
                        description="Windows toolchain interaction"),
        FaultCondition("f_clang_off", {"cc": "clang", "opt": "off"},
                        description="Clang with optimization disabled"),
        FaultCondition("f_linux_clang", {"os": "linux", "cc": "clang"},
                        description="Linux + Clang interaction"),
    ]
    image_times = {
        "img-gcc": ImageStartTime(cold=100.0, hot=10.0),
        "img-clang": ImageStartTime(cold=80.0, hot=8.0),
        "img-win-gcc": ImageStartTime(cold=120.0, hot=12.0),
        "img-win-clang": ImageStartTime(cold=90.0, hot=9.0),
    }
    forbidden = [
        ForbiddenPattern({"os": "linux", "cc": "gcc", "opt": "lto"},
                         id="fb-linux-gcc-lto",
                         reason="LTO is not a supported linux/gcc combination"),
        ForbiddenPattern({"os": "windows", "cc": "clang", "opt": "on"},
                         id="fb-win-clang-on",
                         reason="windows/clang optimized builds are forbidden"),
    ]
    return Instance(
        configs=configs,
        conditions=conditions,
        image_times=image_times,
        forbidden=forbidden,
        max_rounds=3,
        slots=2,
        name="demo-6config-4cond-3round",
    )


def indistinguishable_instance() -> Instance:
    """Instance with a condition observable only through a forbidden combo.

    ``f_lto`` is the conjunction ``os=linux & cc=gcc & opt=lto``; that exact
    combination is forbidden and no allowed config carries ``opt=lto``, so
    its failure vector over the allowed configs is all-pass -- identical to
    the all-normal scenario.  The library must report the pair as
    inseparable rather than pretending to diagnose ``f_lto``.
    """
    configs = [
        BuildConfig("a", {"os": "linux", "cc": "gcc"}, "img-gcc",
                    label="linux/gcc"),
        BuildConfig("b", {"os": "linux", "cc": "clang"}, "img-clang",
                    label="linux/clang"),
        BuildConfig("c", {"os": "windows", "cc": "gcc"}, "img-win-gcc",
                    label="windows/gcc"),
    ]
    conditions = [
        FaultCondition("f_gcc", {"cc": "gcc"}, description="any GCC build fails"),
        FaultCondition("f_linux_clang", {"os": "linux", "cc": "clang"},
                       description="linux/clang interaction"),
        FaultCondition("f_lto", {"os": "linux", "cc": "gcc", "opt": "lto"},
                       description="LTO interaction (only exists as forbidden combo)"),
    ]
    image_times = {
        "img-gcc": ImageStartTime(cold=100.0, hot=10.0),
        "img-clang": ImageStartTime(cold=80.0, hot=8.0),
        "img-win-gcc": ImageStartTime(cold=120.0, hot=12.0),
    }
    forbidden = [
        ForbiddenPattern({"os": "linux", "cc": "gcc", "opt": "lto"},
                         id="fb-linux-gcc-lto",
                         reason="LTO combo forbidden by pipeline policy"),
    ]
    return Instance(
        configs=configs,
        conditions=conditions,
        image_times=image_times,
        forbidden=forbidden,
        max_rounds=3,
        slots=2,
        name="indistinguishable-forbidden-condition",
    )


def tiny_two_config_instance() -> Instance:
    """Minimal hand-checkable instance for oracle cross-checks.

    Two configs with distinct images and costs; one condition hitting only
    ``x0``.  Scenarios: normal (vectors ``00``) and ``f1`` (``10``).
    """
    configs = [
        BuildConfig("x0", {"sw": "a"}, "imgA"),
        BuildConfig("x1", {"sw": "b"}, "imgB"),
    ]
    conditions = [FaultCondition("f1", {"sw": "a"})]
    image_times = {
        "imgA": ImageStartTime(cold=10.0, hot=1.0),
        "imgB": ImageStartTime(cold=20.0, hot=2.0),
    }
    return Instance(
        configs=configs,
        conditions=conditions,
        image_times=image_times,
        max_rounds=2,
        slots=2,
        name="tiny-2config",
    )


def affinity_focus_instance() -> Instance:
    """Instance where same-image slot continuity can change round cost.

    Four configs across two images; conditions designed so an early round can
    separate scenarios and a loss path may revisit an image on the same slot.
    """
    configs = [
        BuildConfig("p0", {"k": "0", "g": "A"}, "imgA"),
        BuildConfig("p1", {"k": "1", "g": "A"}, "imgA"),
        BuildConfig("q0", {"k": "0", "g": "B"}, "imgB"),
        BuildConfig("q1", {"k": "1", "g": "B"}, "imgB"),
    ]
    conditions = [
        FaultCondition("f_k0", {"k": "0"}),
        FaultCondition("f_gA", {"g": "A"}),
    ]
    image_times = {
        "imgA": ImageStartTime(cold=50.0, hot=5.0),
        "imgB": ImageStartTime(cold=40.0, hot=4.0),
    }
    return Instance(
        configs=configs,
        conditions=conditions,
        image_times=image_times,
        max_rounds=3,
        slots=2,
        name="affinity-focus",
    )


def three_round_instance() -> Instance:
    """Instance whose optimal robust tree genuinely uses all three rounds.

    Four configs each uniquely pinned to one of four conditions via a distinct
    full switch assignment, with cheap hot starts (cold 10 / hot 1).  Under
    the one-loss guarantee the minimax tree spends the rounds adaptively:
    many replayed leaf paths have depth 3 and include a loss at round 1 or 2
    followed by truthful recovery/discrimination.  Hand-computed optimum is
    12s (a cold opening round 10s plus two hot rounds 1s each on the worst
    path).
    """
    configs = [
        BuildConfig("c0", {"a": "0", "b": "0"}, "img"),
        BuildConfig("c1", {"a": "0", "b": "1"}, "img"),
        BuildConfig("c2", {"a": "1", "b": "0"}, "img"),
        BuildConfig("c3", {"a": "1", "b": "1"}, "img"),
    ]
    conditions = [
        FaultCondition("f0", {"a": "0", "b": "0"}),
        FaultCondition("f1", {"a": "0", "b": "1"}),
        FaultCondition("f2", {"a": "1", "b": "0"}),
        FaultCondition("f3", {"a": "1", "b": "1"}),
    ]
    image_times = {"img": ImageStartTime(cold=10.0, hot=1.0)}
    return Instance(
        configs=configs,
        conditions=conditions,
        image_times=image_times,
        max_rounds=3,
        slots=2,
        name="three-round-depth",
    )


def no_condition_instance() -> Instance:
    """Boundary: zero candidate conditions -- only the all-normal situation."""
    return Instance(
        configs=[BuildConfig("c0", {"k": "v"}, "img")],
        conditions=[],
        image_times={"img": ImageStartTime(cold=5.0, hot=1.0)},
        max_rounds=3,
        slots=2,
        name="no-conditions",
    )


def underbudget_single_slot_instance() -> Instance:
    """Boundary: 1 slot x 3 rounds cannot robustly cover 4 unique scenarios.

    The solver must report infeasible and the auditor must report a clean
    failure instead of crashing.
    """
    configs = [
        BuildConfig("c0", {"x": "0"}, "img"),
        BuildConfig("c1", {"x": "1"}, "img"),
        BuildConfig("c2", {"x": "2"}, "img"),
    ]
    conditions = [
        FaultCondition("f0", {"x": "0"}),
        FaultCondition("f1", {"x": "1"}),
        FaultCondition("f2", {"x": "2"}),
    ]
    return Instance(
        configs=configs,
        conditions=conditions,
        image_times={"img": ImageStartTime(cold=10.0, hot=1.0)},
        max_rounds=3,
        slots=1,
        name="underbudget-one-slot",
    )

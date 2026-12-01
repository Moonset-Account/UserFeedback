#!/usr/bin/env python3
"""Local synthetic demonstration of the stripe receiver model.

Runs two of the task's mandatory verification cases:

1. marker-number wrap-around across two rounds (modulus 4: tag 3 -> 0);
2. one physical channel arriving one read tick late.

It also runs a marker-loss -> two-consecutive-common-rounds re-lock case and
a buffer-overflow case.  No network or third-party packages are used.

Run:  python3 demo.py
"""

from __future__ import annotations

from stripe_receiver import (
    Receiver,
    ReceiverConfig,
    Scenario,
    standard_stripe_scenario,
)


def show(title: str, result) -> None:
    print("=" * 72)
    print(title)
    print(f"  lock events : {[(e.kind, 'tick=' + str(e.tick), 'tag=' + str(e.round_tag), 'seq=' + str(e.round_seq)) for e in result.lock_events]}")
    print(f"  stripes     : {len(result.stripes)}")
    for s in result.stripes:
        print(f"    #{s.index} tag={s.round_tag} seq={s.round_seq} "
              f"interleaved={s.interleaved} spread={s.spread}")
    print(f"  first loss  : {result.first_loss.reason if result.first_loss else None}"
          f" {result.first_loss.channel if result.first_loss else ''}"
          f" @tick {result.first_loss.tick if result.first_loss else '-'}")
    for iv in result.invalid_intervals:
        print(f"  invalid     : {iv.reason} [{iv.start_tick} -> {iv.end_tick}] {iv.detail[:96]}")
    print(f"  compensation: {[(a.operation, a.channel, a.group, a.count) for a in result.compensation]}")
    print(f"  stats       : {result.stats}")


def case_wrap_and_late() -> None:
    channels = ("A", "B", "C", "D")
    cfg = ReceiverConfig(channels=channels, modulus=4, marker_period=8, buffer_depth=16)
    # Rounds 2,3,4,5,6: tags 2,3,0,1,2 exercise the 3 -> 0 wrap.
    # Channel D's whole stream is shifted one tick (one beat late).
    scenario = standard_stripe_scenario(
        channels,
        rounds=(2, 3, 4, 5, 6),
        modulus=4,
        period=8,
        skews={"A": 0, "B": 0, "C": 0, "D": 1},
        idle_len=3,
    )
    result = Receiver(cfg).run(scenario.channel_inputs())
    show("Case 1: wrap-around (mod 4) + channel D one beat late", result)


def case_marker_loss_relock() -> None:
    channels = ("A", "B", "C")
    cfg = ReceiverConfig(channels=channels, modulus=4, marker_period=8, buffer_depth=8)
    scenario = standard_stripe_scenario(
        channels,
        rounds=tuple(range(0, 8)),
        modulus=4,
        period=8,
        skews={"A": 0, "B": 1, "C": 2},
        dropped={"B": {3}},  # B loses the round-3 marker
        idle_len=3,
    )
    result = Receiver(cfg).run(scenario.channel_inputs())
    show("Case 2: B marker lost at round 3 -> two common rounds -> relock", result)


def case_overflow() -> None:
    channels = ("A", "B", "C")
    cfg = ReceiverConfig(channels=channels, modulus=4, marker_period=16, buffer_depth=4)
    scenario = Scenario(channels)
    # Good epoch rounds 0..2 with modest skew.
    for r in (0, 1, 2):
        for ci, ch in enumerate(channels):
            scenario.add_round(
                ch, r, modulus=4, marker_tick=r * 16 + ci,
                data_payloads=100 * r + ci, idle_len=3,
            )
    # Burst of 7 symbols on A at tick 45 while its FIFO depth is 4.
    from stripe_receiver import data as dsymbol
    scenario.burst("A", 45, [dsymbol(900 + k) for k in range(7)])
    # Recovery: two consecutive common rounds 4 (tag 0) and 5 (tag 1).
    for r in (4, 5):
        for ci, ch in enumerate(channels):
            scenario.add_round(
                ch, r, modulus=4, marker_tick=r * 16 + ci,
                data_payloads=100 * r + ci, idle_len=3,
            )
    result = Receiver(cfg).run(scenario.channel_inputs())
    show("Case 3: A buffer overflow at tick 45 -> relock after rounds 4,5", result)


def case_drift_compensation() -> None:
    channels = ("A", "B", "C")
    cfg = ReceiverConfig(
        channels=channels, modulus=8, marker_period=10, buffer_depth=16,
        symbol_tick=2, max_compensation=2,
        compensable_groups=frozenset({0}),
    )
    scenario = Scenario(channels)
    # A nominal period 10; B fast (8 -> drift -2 -> delete 1 idle);
    # C slow (12 -> drift +2 -> add 1 idle).  Group 1 idles are never touched.
    periods = {"A": 10, "B": 8, "C": 12}
    skews = {"A": 0, "B": 1, "C": 2}
    for r in (0, 1, 2):
        for ci, ch in enumerate(channels):
            scenario.add_round(
                ch, r, modulus=8,
                marker_tick=r * periods[ch] + skews[ch],
                data_payloads=100 * r + ci,
                idle_len=3, idle_group=0,
                extra_idle_groups={1: 2},
            )
    result = Receiver(cfg).run(scenario.channel_inputs())
    show("Case 4: drift compensation only inside designated idle group 0", result)


if __name__ == "__main__":
    case_wrap_and_late()
    case_marker_loss_relock()
    case_overflow()
    case_drift_compensation()

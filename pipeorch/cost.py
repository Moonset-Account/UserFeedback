"""Timing model: cold/hot image starts, slot affinity, parallel rounds.

A round opens ``instance.slots`` slots simultaneously; each occupied slot runs
one build.  The round's elapsed time is the *maximum* of the slot durations
(the slots run in parallel).

A slot pays the hot-start profile when the image of the current build equals
the image of the most recent build that ran on that same slot; otherwise it
pays the cold-start profile.  An idle slot (``None`` batch entry) changes
neither its recorded last image nor the round cost.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from .model import BuildConfig, Instance


@dataclass(frozen=True)
class SlotTiming:
    slot: int
    config_id: str | None
    image: str | None
    cold: bool | None  # True=cold start, False=hot start, None=idle
    start_cost: float
    build_time: float
    duration: float


@dataclass(frozen=True)
class RoundTiming:
    round_index: int
    slots: tuple[SlotTiming, ...]
    duration: float
    #: Last image per slot after this round (for the next round's affinity).
    last_images: tuple[str | None, ...]

    @property
    def total_slot_work(self) -> float:
        return sum(s.duration for s in self.slots)


def slot_duration(
    config: BuildConfig,
    last_image_on_slot: str | None,
    instance: Instance,
) -> tuple[float, bool]:
    """Return ``(duration, is_cold)`` for one build on one slot."""
    profile = instance.image_times[config.image]
    is_cold = last_image_on_slot != config.image
    start_cost = profile.cold if is_cold else profile.hot
    return start_cost + config.build_time, is_cold


def time_round(
    instance: Instance,
    batch: Sequence[str | None],
    last_images: Sequence[str | None],
    round_index: int = 0,
) -> RoundTiming:
    """Cost a single round.

    Parameters
    ----------
    batch:
        Config id per slot, or ``None`` for an idle slot.  Length must equal
        ``instance.slots``.
    last_images:
        Most recent image used on each slot before this round.
    """
    if len(batch) != instance.slots:
        raise ValueError(
            f"batch has {len(batch)} entries but instance has {instance.slots} slots"
        )
    if len(last_images) != instance.slots:
        raise ValueError("last_images must have one entry per slot")

    instance.assert_batch_allowed(batch)

    slot_timings: list[SlotTiming] = []
    new_last = list(last_images)
    durations: list[float] = []
    for j, cid in enumerate(batch):
        if cid is None:
            slot_timings.append(
                SlotTiming(
                    slot=j,
                    config_id=None,
                    image=None,
                    cold=None,
                    start_cost=0.0,
                    build_time=0.0,
                    duration=0.0,
                )
            )
            continue
        cfg = instance.config(cid)
        duration, is_cold = slot_duration(cfg, last_images[j], instance)
        profile = instance.image_times[cfg.image]
        start_cost = profile.cold if is_cold else profile.hot
        slot_timings.append(
            SlotTiming(
                slot=j,
                config_id=cid,
                image=cfg.image,
                cold=is_cold,
                start_cost=start_cost,
                build_time=cfg.build_time,
                duration=duration,
            )
        )
        durations.append(duration)
        new_last[j] = cfg.image

    return RoundTiming(
        round_index=round_index,
        slots=tuple(slot_timings),
        duration=max(durations) if durations else 0.0,
        last_images=tuple(new_last),
    )


def all_batches(instance: Instance, *, allow_duplicate_configs: bool = True) -> tuple[tuple[str | None, ...], ...]:
    """Enumerate every legal batch for one round.

    Each slot independently picks ``None`` (idle) or one allowed config.  By
    default the same config may occupy both slots (useful as loss redundancy);
    set ``allow_duplicate_configs=False`` to restrict a round to distinct
    configs.  The all-idle batch is excluded.  Batches are returned in a
    deterministic canonical order.
    """
    ids = tuple(sorted(instance.config_ids))
    choices: list[tuple[str | None, ...]] = []
    per_slot = (None,) + ids
    if allow_duplicate_configs:
        def rec(pos: int, cur: list[str | None]) -> None:
            if pos == instance.slots:
                if any(c is not None for c in cur):
                    choices.append(tuple(cur))
                return
            for cid in per_slot:
                cur.append(cid)
                rec(pos + 1, cur)
                cur.pop()
        rec(0, [])
    else:
        # Distinct non-None configs across slots; idle slots allowed.
        def rec(pos: int, cur: list[str | None], used: set[str]) -> None:
            if pos == instance.slots:
                if any(c is not None for c in cur):
                    choices.append(tuple(cur))
                return
            # Leave this slot idle (recorded as None so batch length stays
            # equal to the slot count).
            cur.append(None)
            rec(pos + 1, cur, used)
            cur.pop()
            for cid in ids:
                if cid in used:
                    continue
                cur.append(cid)
                used.add(cid)
                rec(pos + 1, cur, used)
                used.remove(cid)
                cur.pop()
        rec(0, [], set())
    return tuple(choices)

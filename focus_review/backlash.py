"""Integer-step backlash (mechanical gap) trajectory reconstruction.

Mechanical model
----------------

The motor screw and the lens carriage are separated by a backlash gap of
``width`` integer motor steps.  We track a single persistent gap phase
``g in [0, width]``:

* ``g == 0`` means the train is in contact on the backward-driving flank;
* ``g == width`` means it is in contact on the forward-driving flank;
* ``0 < g < width`` means the screw is somewhere inside the clearance.

For every signed motor pulse ``s in {+1, -1}``:

* forward pulse (``s = +1``):
  - if ``g == width`` the forward flank is already engaged, so the lens moves
    one step forward (``x += 1``) and ``g`` stays at ``width``;
  - otherwise the pulse is absorbed by the gap: ``x`` is unchanged and
    ``g = min(width, g + 1)``;
* backward pulse (``s = -1``):
  - if ``g == 0`` the backward flank is engaged, so ``x -= 1`` and ``g``
    stays ``0``;
  - otherwise the pulse closes part of the *already opened* clearance:
    ``x`` is unchanged and ``g = max(0, g - 1)``.

The phase ``g`` is never reset at a direction change.  Consequently two
consecutive short reversals can partially open and then partially close the
same gap: the steps of the second reversal first consume the partial gap left
by the first one instead of paying a fresh full ``width`` dead stroke.  This
is the behaviour the review module must preserve; a per-reversal reset would
mis-reconstruct exactly this case.

The update is equivalent to the invariant
``x - x0 = m - (g - g0)`` where ``m`` is the cumulative signed motor count and
``(x0, g0)`` the initial lens position and gap phase.
"""

from __future__ import annotations

from typing import Iterable, Sequence

from .model import (
    LensTrajectory,
    ShutterRecord,
    ShutterState,
    StepRecord,
    TrajectoryPoint,
)

__all__ = [
    "BacklashSimulator",
    "recompute_lens_trajectory",
    "replay_timeline",
    "hand_check",
]

PHASE_START = "start"
PHASE_FORWARD_TAKEUP = "forward_takeup"
PHASE_FORWARD_DRIVE = "forward_drive"
PHASE_BACKWARD_TAKEUP = "backward_takeup"
PHASE_BACKWARD_DRIVE = "backward_drive"


class BacklashSimulator:
    """Stateful per-pulse backlash integrator."""

    def __init__(self, width: int, start_position: int, initial_gap: int = 0):
        if isinstance(width, bool) or not isinstance(width, int) or width < 0:
            raise ValueError(f"width must be a non-negative int, got {width!r}")
        if isinstance(initial_gap, bool) or not isinstance(initial_gap, int):
            raise ValueError(f"initial_gap must be an int, got {initial_gap!r}")
        if not 0 <= initial_gap <= width:
            raise ValueError(
                f"initial_gap={initial_gap} outside [0, {width}]"
            )
        self.width = width
        self.start_position = start_position
        self.gap = initial_gap
        self.lens_position = start_position
        self.motor_position = 0
        self.seq = 0

    def apply_pulse(self, signed_step: int) -> TrajectoryPoint:
        """Apply one signed pulse and return the resulting snapshot."""
        if signed_step not in (1, -1):
            raise ValueError(f"signed_step must be +1 or -1, got {signed_step!r}")
        old_gap = self.gap
        lens_moved = False
        if signed_step == 1:
            if old_gap == self.width:
                self.lens_position += 1
                lens_moved = True
                phase = PHASE_FORWARD_DRIVE
            else:
                phase = PHASE_FORWARD_TAKEUP
            self.gap = min(self.width, old_gap + 1)
        else:
            if old_gap == 0:
                self.lens_position -= 1
                lens_moved = True
                phase = PHASE_BACKWARD_DRIVE
            else:
                phase = PHASE_BACKWARD_TAKEUP
            self.gap = max(0, old_gap - 1)
        self.motor_position += signed_step
        self.seq += 1
        return TrajectoryPoint(
            seq=self.seq,
            time=0.0,
            event_index=-1,
            pulse=0,
            direction=signed_step,
            signed_step=signed_step,
            motor_position=self.motor_position,
            lens_position=self.lens_position,
            gap_phase=self.gap,
            lens_moved=lens_moved,
            phase=phase,
        )


def _timeline_nodes(
    steps: Sequence[StepRecord], shutters: Sequence[ShutterRecord]
) -> list[tuple[float, int, int, int, object]]:
    """Merge step runs and shutter records into one deterministic timeline.

    Sort key is ``(time, order, kind_rank, index)`` with step nodes
    (kind_rank 0) preceding shutter nodes (kind_rank 1) at equal
    ``(time, order)``.
    """
    nodes: list[tuple[float, int, int, int, object]] = []
    for index, rec in enumerate(steps):
        nodes.append((float(rec.time), int(rec.order), 0, index, rec))
    for index, rec in enumerate(shutters):
        nodes.append((float(rec.time), int(rec.order), 1, index, rec))
    nodes.sort(key=lambda n: (n[0], n[1], n[2], n[3]))
    return nodes


def replay_timeline(
    steps: Sequence[StepRecord],
    width: int,
    start_position: int,
    initial_gap: int = 0,
    shutters: Sequence[ShutterRecord] = (),
) -> LensTrajectory:
    """Replay all step runs and snapshot lens state at every shutter."""
    sim = BacklashSimulator(width, start_position, initial_gap)
    nodes = _timeline_nodes(tuple(steps), tuple(shutters))
    first_time = nodes[0][0] if nodes else 0.0

    points: list[TrajectoryPoint] = [
        TrajectoryPoint(
            seq=0,
            time=first_time,
            event_index=-1,
            pulse=0,
            direction=0,
            signed_step=0,
            motor_position=0,
            lens_position=start_position,
            gap_phase=initial_gap,
            lens_moved=False,
            phase=PHASE_START,
        )
    ]
    shutter_states: list[ShutterState] = []

    for time, _order, kind_rank, index, node in nodes:
        if kind_rank == 1:
            shutter = node  # type: ignore[assignment]
            assert isinstance(shutter, ShutterRecord)
            shutter_states.append(
                ShutterState(
                    shutter_id=shutter.shutter_id,
                    time=shutter.time,
                    order=shutter.order,
                    motor_position=sim.motor_position,
                    lens_position=sim.lens_position,
                    gap_phase=sim.gap,
                )
            )
            continue

        record = node  # type: ignore[assignment]
        assert isinstance(record, StepRecord)
        for pulse in range(1, record.steps + 1):
            point = sim.apply_pulse(record.direction)
            # Attach the originating record coordinates.
            points.append(
                TrajectoryPoint(
                    seq=point.seq,
                    time=float(record.time),
                    event_index=index,
                    pulse=pulse,
                    direction=record.direction,
                    signed_step=record.direction,
                    motor_position=point.motor_position,
                    lens_position=point.lens_position,
                    gap_phase=point.gap_phase,
                    lens_moved=point.lens_moved,
                    phase=point.phase,
                )
            )

    return LensTrajectory(
        width=width,
        start_position=start_position,
        initial_gap=initial_gap,
        points=tuple(points),
        shutter_states=tuple(shutter_states),
    )


def recompute_lens_trajectory(
    steps: Iterable[StepRecord],
    width: int,
    start_position: int,
    initial_gap: int = 0,
    shutters: Sequence[ShutterRecord] = (),
) -> LensTrajectory:
    """Recompute a trajectory from its stored parameters.

    This is the public, reproducible entry point used to audit a trajectory
    attached to a unique attribution: calling it with the trajectory's
    ``width``/``start_position``/``initial_gap`` must reproduce ``points``
    and ``shutter_states`` exactly.
    """
    return replay_timeline(
        tuple(steps), width, start_position, initial_gap, tuple(shutters)
    )


def hand_check(
    pulses: Sequence[int], width: int, start_position: int, initial_gap: int = 0
) -> list[tuple[int, int, int]]:
    """Small helper returning ``(motor_position, lens_position, gap_phase)``.

    Convenient for tests and for reviewers checking the integrator by hand.
    """
    sim = BacklashSimulator(width, start_position, initial_gap)
    trace = [(sim.motor_position, sim.lens_position, sim.gap)]
    for pulse in pulses:
        sim.apply_pulse(pulse)
        trace.append((sim.motor_position, sim.lens_position, sim.gap))
    return trace

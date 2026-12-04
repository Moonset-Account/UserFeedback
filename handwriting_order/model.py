"""Data model for stroke-order analysis of a paper authorisation document.

The document carries two people's writing.  A *stroke* is one pen-down to
pen-up interval and belongs to exactly one writer.  Strokes of two different
writers may be nested inside one another; strokes of the same writer may
never overlap.  Crossings between two strokes carry a microscopically
observed ink-layer claim (which stroke lies on top) together with the cost
of setting that claim aside (``defer_cost``).

Only the relative time order of the *events* is modelled:

* ``("down", stroke_id)``  -- the pen of that stroke touches the paper,
* ``("pass", stroke_id, crossing_id)`` -- that stroke's pen passes through
  the crossing point,
* ``("up", stroke_id)`` -- that stroke's pen leaves the paper.

Every feasible explanation is a strict partial order over those events, so
it can always be realised by real-valued times.
"""

from __future__ import annotations

from dataclasses import dataclass

EVENT_KINDS = ("down", "up")
MARK_KINDS = ("down", "up", "pass")


def _check_nonempty_str(value: object, what: str) -> None:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{what} must be a non-empty string, got {value!r}")


@dataclass(frozen=True)
class Stroke:
    """One pen-down .. pen-up interval.

    ``crossings`` lists the ids of the crossing points that lie on this
    stroke, **in the order encountered when the stroke is traversed from
    its canonical start to its canonical end**.  The two possible pen
    directions are therefore:

    * direction ``0`` -- traverse ``crossings`` in the listed order,
    * direction ``1`` -- traverse ``crossings`` in reverse.

    A stroke with no crossings makes direction choice immaterial.
    """

    id: str
    writer: str
    crossings: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _check_nonempty_str(self.id, "stroke id")
        _check_nonempty_str(self.writer, "writer")
        object.__setattr__(self, "crossings", tuple(self.crossings))
        for cid in self.crossings:
            _check_nonempty_str(cid, "crossing id on stroke")
        if len(set(self.crossings)) != len(self.crossings):
            raise ValueError(f"stroke {self.id!r} lists a crossing more than once")


@dataclass(frozen=True)
class Crossing:
    """A crossing point between exactly two strokes plus the layer claim.

    ``observed_upper`` is the id of the stroke observed to lie on top of the
    other stroke at this point.  ``defer_cost`` is the non-negative integer
    cost paid when this observation is set aside (暂缓采信) instead of being
    trusted.
    """

    id: str
    stroke_a: str
    stroke_b: str
    observed_upper: str
    defer_cost: int = 0

    def __post_init__(self) -> None:
        _check_nonempty_str(self.id, "crossing id")
        _check_nonempty_str(self.stroke_a, "stroke_a")
        _check_nonempty_str(self.stroke_b, "stroke_b")
        _check_nonempty_str(self.observed_upper, "observed_upper")
        if self.stroke_a == self.stroke_b:
            raise ValueError(
                f"crossing {self.id!r} must join two different strokes"
            )
        if self.observed_upper not in (self.stroke_a, self.stroke_b):
            raise ValueError(
                f"crossing {self.id!r}: observed_upper {self.observed_upper!r} "
                f"is not one of its two strokes"
            )
        if not isinstance(self.defer_cost, int) or isinstance(self.defer_cost, bool):
            raise ValueError(
                f"crossing {self.id!r}: defer_cost must be an int, "
                f"got {self.defer_cost!r}"
            )
        if self.defer_cost < 0:
            raise ValueError(
                f"crossing {self.id!r}: defer_cost must be >= 0, "
                f"got {self.defer_cost}"
            )


@dataclass(frozen=True)
class EventOrder:
    """A known pen-up / pen-down precedence between two stroke events.

    ``before_stroke``'s ``before_event`` happens strictly before
    ``after_stroke``'s ``after_event``.  Both event kinds are ``"down"`` or
    ``"up"`` (the caller may of course state combinations such as
    ``up``-before-``down``).
    """

    before_stroke: str
    before_event: str
    after_stroke: str
    after_event: str

    def __post_init__(self) -> None:
        _check_nonempty_str(self.before_stroke, "before_stroke")
        _check_nonempty_str(self.after_stroke, "after_stroke")
        if self.before_event not in EVENT_KINDS:
            raise ValueError(
                f"before_event must be one of {EVENT_KINDS}, "
                f"got {self.before_event!r}"
            )
        if self.after_event not in EVENT_KINDS:
            raise ValueError(
                f"after_event must be one of {EVENT_KINDS}, "
                f"got {self.after_event!r}"
            )


@dataclass(frozen=True)
class Mark:
    """A single temporally observable mark used for the precedence query.

    A mark is one event: a stroke's pen-down (``kind="down"``), a stroke's
    pen-up (``kind="up"``), or a stroke's passage through a named crossing
    point (``kind="pass"``).  The pass mark is the unit that can be re-checked
    crossing point by crossing point.
    """

    kind: str
    stroke: str
    crossing: str | None = None

    def __post_init__(self) -> None:
        _check_nonempty_str(self.stroke, "mark stroke")
        if self.kind not in MARK_KINDS:
            raise ValueError(
                f"mark kind must be one of {MARK_KINDS}, got {self.kind!r}"
            )
        if self.kind == "pass":
            if self.crossing is None:
                raise ValueError("a pass mark requires a crossing id")
            _check_nonempty_str(self.crossing, "mark crossing")
        elif self.crossing is not None:
            raise ValueError(
                "only pass marks carry a crossing id, got "
                f"{self.crossing!r} for a {self.kind!r} mark"
            )

    @classmethod
    def down(cls, stroke: str) -> "Mark":
        return cls("down", stroke)

    @classmethod
    def up(cls, stroke: str) -> "Mark":
        return cls("up", stroke)

    @classmethod
    def passage(cls, stroke: str, crossing: str) -> "Mark":
        return cls("pass", stroke, crossing)

    def event(self) -> tuple:
        if self.kind == "pass":
            return ("pass", self.stroke, self.crossing)
        return (self.kind, self.stroke)


class Problem:
    """A full instance: strokes, crossings and known pen-up/down orders.

    The constructor stores copies; call :meth:`validate` (also done by
    :func:`handwriting_order.analyze`) to check referential integrity.
    """

    def __init__(
        self,
        strokes: tuple[Stroke, ...] | list[Stroke],
        crossings: tuple[Crossing, ...] | list[Crossing],
        known_orders: tuple[EventOrder, ...] | list[EventOrder] = (),
    ) -> None:
        self.strokes = tuple(strokes)
        self.crossings = tuple(crossings)
        self.known_orders = tuple(known_orders)

    def validate(self) -> None:
        if not self.strokes:
            raise ValueError("problem needs at least one stroke")

        stroke_ids = [s.id for s in self.strokes]
        if len(set(stroke_ids)) != len(stroke_ids):
            raise ValueError("duplicate stroke id")

        by_id = {s.id: s for s in self.strokes}

        crossing_ids = [c.id for c in self.crossings]
        if len(set(crossing_ids)) != len(crossing_ids):
            raise ValueError("duplicate crossing id")

        # Each crossing must be listed by exactly its two strokes, once each.
        listed_by: dict[str, list[str]] = {}
        for stroke in self.strokes:
            for cid in stroke.crossings:
                listed_by.setdefault(cid, []).append(stroke.id)

        for crossing in self.crossings:
            for sid in (crossing.stroke_a, crossing.stroke_b):
                if sid not in by_id:
                    raise ValueError(
                        f"crossing {crossing.id!r} refers to unknown stroke {sid!r}"
                    )
            lister = listed_by.get(crossing.id, [])
            expected = sorted([crossing.stroke_a, crossing.stroke_b])
            if sorted(lister) != expected:
                raise ValueError(
                    f"crossing {crossing.id!r} must be listed exactly once by "
                    f"strokes {expected}, but is listed by {lister}"
                )

        known_crossing_ids = {c.id for c in self.crossings}
        for cid, listers in listed_by.items():
            if cid not in known_crossing_ids:
                raise ValueError(
                    f"stroke {listers[0]!r} lists unknown crossing {cid!r}"
                )

        for order in self.known_orders:
            for sid in (order.before_stroke, order.after_stroke):
                if sid not in by_id:
                    raise ValueError(
                        f"known order refers to unknown stroke {sid!r}"
                    )

    def stroke_index(self) -> dict[str, Stroke]:
        return {s.id: s for s in self.strokes}

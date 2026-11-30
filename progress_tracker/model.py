"""Core data model for the progress tracker.

Time is a two-dimensional *product order* clock.  The engine names time by a
``Time(batch, iteration)`` pair; ``t1`` happens strictly before ``t2`` only when
*both* coordinates of ``t1`` are ``<=`` the corresponding coordinates of ``t2``
and the pairs differ.  Incomparable times (e.g. ``(0, 5)`` and ``(4, 0)``) are
said to be *inconsistent* with one another.

Every public value object here is frozen and hashable.  The tracker keeps its
own mutable state; the projections it produces are immutable snapshots that are
safe to store, sort and compare.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import FrozenSet, Iterable, Iterator, Optional, Tuple

__all__ = [
    "FUTURE",
    "EDGE_DELTAS",
    "Time",
    "TimeBounds",
    "Antichain",
    "Edge",
    "Message",
    "Capability",
    "CapabilityStatus",
    "ProductOrder",
]

# The canonical per-edge time transforms: advance the batch, advance the
# iteration, or keep the original time.  An edge never advances both coordinates
# at once.  Larger single-axis strides (e.g. ``(2, 0)``) are also accepted; the
# invariant is "at most one coordinate advances".
EDGE_DELTAS: Tuple[Tuple[int, int], ...] = ((0, 0), (1, 0), (0, 1))


@dataclass(frozen=True, order=True)
class Time:
    """A batch/iteration pair ordered by the product order.

    ``order=True`` provides a deterministic lexicographic ordering for display
    and iteration only; it is deliberately *not* the happen-before relation.
    Use :meth:`leq` / :meth:`lt` for that.
    """

    batch: int
    iteration: int

    def __post_init__(self) -> None:
        for name in ("batch", "iteration"):
            value = getattr(self, name)
            if not isinstance(value, int) or isinstance(value, bool):
                raise TypeError(f"{name} must be an int, got {type(value).__name__}")
            if value < 0:
                raise ValueError(f"{name} must be >= 0, got {value}")

    def leq(self, other: "Time") -> bool:
        """True when ``self`` happens at or before ``other``."""
        return self.batch <= other.batch and self.iteration <= other.iteration

    def lt(self, other: "Time") -> bool:
        """True when ``self`` happens strictly before ``other``."""
        return self.leq(other) and self != other

    def coincides(self, other: "Time") -> bool:
        """True when the two times are identical."""
        return self == other

    def inconsistent(self, other: "Time") -> bool:
        """True when neither time happens before the other."""
        return self != other and not self.leq(other) and not other.leq(self)

    def join(self, other: "Time") -> "Time":
        return Time(max(self.batch, other.batch), max(self.iteration, other.iteration))

    def meet(self, other: "Time") -> "Time":
        return Time(min(self.batch, other.batch), min(self.iteration, other.iteration))

    def step(self, db: int = 0, di: int = 0) -> "Time":
        return Time(self.batch + db, self.iteration + di)


# The unique time that is ``<=`` every time: the bottom of the 2-D lattice.
FUTURE: Time = Time(0, 0)


@dataclass(frozen=True, order=True)
class TimeBounds:
    """An inclusive box ``lower <= t <= upper`` in the product order."""

    lower: Time
    upper: Time

    def __post_init__(self) -> None:
        if not self.lower.leq(self.upper):
            raise ValueError(
                f"lower bound {self.lower} is not <= upper bound {self.upper}"
            )

    @property
    def batch_span(self) -> int:
        return self.upper.batch - self.lower.batch

    @property
    def iteration_span(self) -> int:
        return self.upper.iteration - self.lower.iteration

    def contains(self, t: "Time") -> bool:
        return self.lower.leq(t) and t.leq(self.upper)

    def clamps(self, t: "Time") -> bool:
        """True when ``t`` is inside the finite two-dimensional upper bound."""
        return t.leq(self.upper)


@dataclass(frozen=True, order=True)
class Edge:
    """An operator-graph edge with its per-edge time transform.

    The transform advances at most one coordinate - ``(1, 0)`` for the next
    batch, ``(0, 1)`` for the next iteration - or keeps the time unchanged
    (``(0, 0)``).  A larger single-axis stride such as ``(2, 0)`` is allowed;
    advancing both coordinates at once is not.  ``feedback`` marks an edge that
    closes a cycle; a self-loop is meaningful only as a feedback edge.
    """

    source: str
    target: str
    delta: Tuple[int, int] = (0, 0)
    feedback: bool = False

    def __post_init__(self) -> None:
        if not self.source or not self.target:
            raise ValueError("edge endpoints must be non-empty operator names")
        if self.source == self.target and not self.feedback:
            raise ValueError(
                "a self-loop must be marked feedback=True; use a normal edge "
                "between distinct operators otherwise"
            )
        delta = tuple(self.delta)
        if len(delta) != 2:
            raise ValueError(f"edge delta must be a pair, got {self.delta!r}")
        for name, value in zip(("batch", "iteration"), delta):
            if not isinstance(value, int) or isinstance(value, bool):
                raise TypeError(
                    f"delta {name} must be an int, got {type(value).__name__}"
                )
            if value < 0:
                raise ValueError(f"delta {name} must be >= 0, got {value}")
        if delta[0] > 0 and delta[1] > 0:
            raise ValueError(
                f"edge delta {delta} advances both coordinates at once; an edge "
                "may increment one coordinate or keep the time"
            )

    def transform(self, t: Time) -> Time:
        return Time(t.batch + self.delta[0], t.iteration + self.delta[1])

    @property
    def increments_any(self) -> bool:
        return self.delta != (0, 0)

    @property
    def endpoint(self) -> Tuple[str, str]:
        return (self.source, self.target)


@dataclass(frozen=True, order=True)
class Message:
    """An unprocessed in-flight message travelling to ``target`` at ``time``."""

    source: str
    target: str
    time: Time

    def __post_init__(self) -> None:
        if not self.source or not self.target:
            raise ValueError("message endpoints must be non-empty operator names")

    @property
    def location(self) -> str:
        return self.target


class CapabilityStatus(str):
    """How a capability came to be restricted."""

    ACTIVE = "active"
    DEGRADED = "degraded"
    SPLIT = "split"
    RELEASED = "released"


@dataclass(frozen=True, order=True)
class Capability:
    """A sending capability held by an operator for an interval of times.

    The token entitles its operator to generate messages whose time ``t`` lies
    in the closed interval ``[time, clamp]``.  ``clamp`` is always a concrete
    time; the tracker separately discards times beyond the engine's finite
    two-dimensional upper bound, so the effective right is the intersection of
    the token interval and the tracked bound.

    Rights can only ever be *narrowed*:

    * :meth:`degrade` replaces the interval by a sub-interval (raising ``time``
      and/or lowering ``clamp``), losing times outside it;
    * :meth:`split` hands out children that each carry the parent's interval,
      never a wider one;
    * :meth:`release` leaves an inert token that may send nothing.

    A released token and a narrowed token therefore still "can only send times
    it is entitled to generate": :meth:`permits` is the single gate.
    """

    operator: str
    time: Time
    clamp: Time
    status: str = CapabilityStatus.ACTIVE
    parent: Optional["Capability"] = field(default=None, compare=False, repr=False)

    def __post_init__(self) -> None:
        if not self.operator:
            raise ValueError("capability operator must be non-empty")
        if self.status not in (
            CapabilityStatus.ACTIVE,
            CapabilityStatus.DEGRADED,
            CapabilityStatus.SPLIT,
            CapabilityStatus.RELEASED,
        ):
            raise ValueError(f"unknown capability status {self.status!r}")
        if not self.time.leq(self.clamp):
            raise ValueError(
                f"capability clamp {self.clamp} precedes its own time {self.time}"
            )
        if self.parent is not None:
            if not self.parent.time.leq(self.time):
                raise ValueError("a derived capability may not predate its parent")
            if not self.clamp.leq(self.parent.clamp):
                raise ValueError(
                    "a derived capability may not widen its parent's clamp: "
                    f"{self.clamp} is not <= {self.parent.clamp}"
                )

    @property
    def released(self) -> bool:
        return self.status == CapabilityStatus.RELEASED

    def permits(self, t: "Time") -> bool:
        """True when this token may legally generate a message at ``t``."""
        return not self.released and self.time.leq(t) and t.leq(self.clamp)

    def degrade(
        self,
        *,
        time: Optional["Time"] = None,
        clamp: Optional["Time"] = None,
    ) -> "Capability":
        """Narrow the interval; raising ``time`` and/or lowering ``clamp``."""
        new_time = self.time if time is None else time
        new_clamp = self.clamp if clamp is None else clamp
        if not self.time.leq(new_time):
            raise ValueError(
                f"degradation may not move time backwards ({self.time} -> {new_time})"
            )
        if not new_clamp.leq(self.clamp):
            raise ValueError(
                f"degradation may not widen clamp ({self.clamp} -> {new_clamp})"
            )
        if not new_time.leq(new_clamp):
            raise ValueError(
                f"degraded interval [{new_time}, {new_clamp}] is empty"
            )
        return Capability(
            operator=self.operator,
            time=new_time,
            clamp=new_clamp,
            status=CapabilityStatus.DEGRADED,
            parent=self,
        )

    def split(self, pieces: int = 2) -> Tuple["Capability", ...]:
        """Derive ``pieces`` children that each keep this token's interval.

        The parent is consumed.  No child's interval is wider than the
        parent's, so splitting cannot grant new sending rights; it models
        dividing the operator's output among parallel successors.
        """
        if not isinstance(pieces, int) or isinstance(pieces, bool) or pieces < 1:
            raise ValueError("a capability may only split into >= 1 token")
        return tuple(
            Capability(
                operator=self.operator,
                time=self.time,
                clamp=self.clamp,
                status=CapabilityStatus.SPLIT,
                parent=self,
            )
            for _ in range(pieces)
        )

    def release(self) -> "Capability":
        """Return the token to the runtime; it can send nothing afterwards."""
        return Capability(
            operator=self.operator,
            time=self.time,
            clamp=self.clamp,
            status=CapabilityStatus.RELEASED,
            parent=self,
        )


def _normalise(times: FrozenSet[Time]) -> Tuple[Time, ...]:
    kept = tuple(sorted(t for t in times if not any(u != t and u.leq(t) for u in times)))
    for a in kept:
        for b in kept:
            if a != b and a.leq(b):
                raise AssertionError("minimal frontier must be an antichain")
    return kept


class Antichain:
    """An immutable *minimal* antichain of times that may still arrive.

    The set is normalised on construction: a time is kept only when no other
    stored time happens at or before it.  For every inserted time ``t`` some
    frontier element ``m`` therefore satisfies ``m <= t``, so the frontier is
    the "minimal time still in the future" of the stream.

    :meth:`drop` withdraws one frontier point.  A *derived* chain behind that
    point is not recomputed or revived: the withdrawn arrival is simply no
    longer expected, which is exactly the progress question a caller asks when
    it deletes one lingering point.  With several incomparable frontier points,
    deleting one leaves the others and therefore releases only part of the
    results.
    """

    __slots__ = ("_times",)

    def __init__(self, times: Iterable[Time] = ()) -> None:
        stored: FrozenSet[Time] = frozenset()
        for t in times:
            if not isinstance(t, Time):
                raise TypeError(f"antichain entries must be Time, got {t!r}")
            stored |= {t}
        object.__setattr__(self, "_times", _normalise(stored))

    # -- construction ---------------------------------------------------
    def add(self, t: Time) -> "Antichain":
        if not isinstance(t, Time):
            raise TypeError(f"expected a Time, got {t!r}")
        if any(m.leq(t) for m in self._times):
            return self  # already covered; nothing new is in the future
        kept = [m for m in self._times if not t.leq(m)]
        kept.append(t)
        return Antichain(kept)

    def add_all(self, times: Iterable[Time]) -> "Antichain":
        result = self
        for t in times:
            result = result.add(t)
        return result

    def union(self, other: "Antichain") -> "Antichain":
        if not isinstance(other, Antichain):
            raise TypeError("can only union with another Antichain")
        return self.add_all(other.times)

    def drop(self, t: Time) -> "Antichain":
        """Withdraw the frontier point ``t``.

        Only a frontier point can be withdrawn; an interior, dominated time is
        not part of the minimal frontier.
        """
        if t not in self._times:
            raise KeyError(f"{t} is not a frontier time of this antichain")
        return Antichain(m for m in self._times if m != t)

    # -- accessors ------------------------------------------------------
    @property
    def times(self) -> Tuple[Time, ...]:
        return self._times

    def __iter__(self) -> Iterator[Time]:
        return iter(self._times)

    def __len__(self) -> int:
        return len(self._times)

    def __bool__(self) -> bool:
        return bool(self._times)

    def __contains__(self, t: object) -> bool:
        return t in self._times

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Antichain):
            return NotImplemented
        return self._times == other._times

    def __hash__(self) -> int:
        return hash(self._times)

    def __repr__(self) -> str:
        return f"Antichain(times={list(self._times)!r})"

    # -- queries --------------------------------------------------------
    def covers(self, t: Time) -> bool:
        """True when some frontier time happens at or before ``t``.

        A result at ``t`` is complete exactly when this is false.
        """
        return any(m.leq(t) for m in self._times)

    def is_consistent(self, t: Time) -> bool:
        """True when ``t`` is comparable with every frontier time."""
        return not any(t.inconsistent(m) for m in self._times)

    def elements_below(self, t: Time) -> Tuple[Time, ...]:
        """Frontier times that happen at or before ``t`` (the blockers of ``t``)."""
        return tuple(m for m in self._times if m.leq(t))

    def greatest(self) -> Optional[Time]:
        """The greatest frontier time, if the frontier is a chain."""
        if len(self._times) == 1:
            return self._times[0]
        return None


class ProductOrder:
    """Mutable incremental 2-D product-order helper.

    The frontier only ever gains times or drops an explicitly reported point; a
    time is never relabelled.  That is the structural reason a partially sealed
    stream cannot be retroactively completed.
    """

    __slots__ = ("_frontier",)

    def __init__(self, times: Iterable[Time] = ()) -> None:
        self._frontier = Antichain(times)

    @property
    def frontier(self) -> Antichain:
        return self._frontier

    def advance_to(self, t: Time) -> Tuple[Time, ...]:
        """Move the frontier forward to ``t`` and return the points it replaces.

        A frontier point ``m`` with ``m <= t`` is superseded by ``t``: the work
        it represented has been advanced past it.  Incomparable points are
        untouched.  This models "the operator ran and moved its clock to
        ``t``", which is stricter than merely *adding* a future arrival.
        """
        superseded = tuple(m for m in self._frontier.times if m.leq(t) and m != t)
        remaining = [m for m in self._frontier.times if not (m.leq(t) and m != t)]
        self._frontier = Antichain(remaining + [t])
        return superseded

    def __repr__(self) -> str:
        return f"ProductOrder({self._frontier!r})"

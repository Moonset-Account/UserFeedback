"""Local synthetic samples used by the test suite and the demo script.

Every sample uses only integer coordinates and at most 16 vertices on the
ring being simplified (the headline ring has 12).  They encode the two-notch
passage interaction from the task statement:

* :func:`headline_two_notch_sample` -- a 12-vertex ring with two concave
  notches, one inner hole containing a public observation point, and a
  U-shaped public corridor that threads both notch pockets.  Under a
  10-vertex budget the exhaustive search finds exactly one legal version.
* :func:`symmetric_tie_sample` -- mirror-symmetric two-notch ring where
  straightening either notch adds the same area; the vertex-index rule picks
  the unique version.
* :func:`sixteen_vertex_sample` -- a 16-vertex ring for the enumeration
  bound requested by the task.
"""

from __future__ import annotations

from dataclasses import dataclass

from .model import Passage, Point, Ring


@dataclass(frozen=True)
class SampleBundle:
    name: str
    outer: Ring
    holes: tuple[Ring, ...]
    passages: tuple[Passage, ...]
    observations: tuple[Point, ...]
    max_vertices: int
    description: str


def headline_two_notch_sample() -> SampleBundle:
    """The canonical <=16-vertex verification sample.

    Outer ring (12 vertices, CCW) is a 12x10 rectangle with two top notches:

    * left notch  A: mouth x in [1,4], bottom y=6 (width 3, depth 4);
    * right notch B: mouth x in [8,11], bottom y=7 (width 3, depth 3).

    A triangular forbidden-zone hole sits in the main body with an
    authorised observation point strictly inside it.  The U-shaped passage
    runs from the B-notch pocket (9,8) up over the top (y=12) and down into
    the A-notch pocket (2,8); it is entirely public in the original ring.
    """
    outer: Ring = (
        (0, 0), (12, 0), (12, 10),
        (11, 10), (11, 7), (8, 7), (8, 10),
        (4, 10), (4, 6), (1, 6), (1, 10), (0, 10),
    )
    holes: tuple[Ring, ...] = (
        ((4, 1), (9, 1), (6, 5)),
    )
    passages = (
        Passage(((9, 8), (9, 12), (2, 12), (2, 8)), name="two-notch-u-corridor"),
    )
    observations: tuple[Point, ...] = ((6, 2),)
    return SampleBundle(
        name="headline-two-notch",
        outer=outer,
        holes=holes,
        passages=passages,
        observations=observations,
        max_vertices=10,
        description=(
            "12-vertex two-notch ring, one hole with observation, U-shaped "
            "passage threading both notch pockets, budget 10"
        ),
    )


def symmetric_tie_sample() -> SampleBundle:
    """Mirror-symmetric two-notch ring; equal-area choices resolved by index."""
    outer: Ring = (
        (0, 0), (12, 0), (12, 10),
        (11, 10), (11, 6), (8, 6), (8, 10),
        (4, 10), (4, 6), (1, 6), (1, 10), (0, 10),
    )
    return SampleBundle(
        name="symmetric-tie",
        outer=outer,
        holes=(),
        passages=(),
        observations=(),
        max_vertices=10,
        description="mirror-symmetric notches of equal area, budget 10",
    )


def sixteen_vertex_sample() -> SampleBundle:
    """A genuine 16-vertex ring with two stepped notches (enumeration bound)."""
    outer: Ring = (
        (0, 0), (14, 0), (14, 12),
        (13, 12), (13, 9), (11, 9), (11, 6), (9, 6), (9, 12),
        (6, 12),
        (5, 12), (5, 8), (3, 8), (3, 5), (1, 5), (1, 12),
    )
    return SampleBundle(
        name="sixteen-vertex",
        outer=outer,
        holes=(((4, 2), (10, 2), (7, 6)),),
        passages=(Passage(((7, 13), (7, 15), (12, 15), (12, 13)), name="top-passage"),),
        observations=((7, 3),),
        max_vertices=12,
        description="16-vertex ring with two stepped notches, hole, passage, budget 12",
    )

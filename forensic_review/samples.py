"""Local synthetic forensic samples.

The canonical coplanar fixture is a six-landmark coordinate-plane configuration.
A mirror and a chirality-preserving signed map produce exactly the same images
of those planar points because flipping the sign of the constant normal axis does
not change a point whose normal coordinate is zero.

Adding a seventh landmark with a nonzero normal coordinate breaks that
equivalence.  Two augmented fixtures are provided: one exported by a mirror
map and one by a chirality-preserving map.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from typing import Mapping

from .geometry import AxisMap, Point, Transform
from .review import ReviewReport, review_point_sets


SAMPLE_SCALES: tuple[Fraction, ...] = (
    Fraction(1, 2),
    Fraction(1),
    Fraction(3, 2),
    Fraction(2),
)
SAMPLE_TOLERANCES: tuple[Fraction, Fraction, Fraction] = (
    Fraction(1),
    Fraction(1),
    Fraction(1),
)

# Six labelled landmarks in the z=0 plane.  Coordinates are chosen so that the
# rational scale 3/2 maps every coordinate to an integer scanner reading.
PLANAR_POINTS_A: tuple[Point, ...] = (
    Point("P1", 0, 0, 0),
    Point("P2", 4, 0, 0),
    Point("P3", 0, 6, 0),
    Point("P4", 4, 6, 0),
    Point("P5", 2, 2, 0),
    Point("P6", 6, 4, 0),
)

OFFPLANE_POINT_A = Point("P7", 2, 4, 2)

# Reflection in the yz-plane: x' = -x, y' = y, z' = z.  determinant = -1.
MIRROR_AXIS_MAP = AxisMap(perm=(0, 1, 2), signs=(-1, 1, 1))
MIRROR_TRANSLATION = (Fraction(10), Fraction(20), Fraction(7))
MIRROR_TRANSFORM = Transform(
    axis_map=MIRROR_AXIS_MAP,
    scale=Fraction(3, 2),
    translation=MIRROR_TRANSLATION,
)

# The same in-plane map with the normal-axis sign reversed.  determinant = +1.
# It is indistinguishable from MIRROR_TRANSFORM on z=0 landmarks.
PLANAR_PRESERVED_EQUIVALENT = Transform(
    axis_map=AxisMap(perm=(0, 1, 2), signs=(-1, 1, -1)),
    scale=Fraction(3, 2),
    translation=MIRROR_TRANSLATION,
)

# A genuinely three-dimensional chirality-preserving export: the normal sign is
# negative and the determinant is +1.
PRESERVED_OFFPLANE_TRANSFORM = PLANAR_PRESERVED_EQUIVALENT


@dataclass(frozen=True)
class ForensicSample:
    key: str
    title: str
    description: str
    points_a: tuple[Point, ...]
    points_b: tuple[Point, ...]
    scales: tuple[Fraction, ...]
    tolerances: tuple[Fraction, Fraction, Fraction]
    required_matches: int
    expected_direction: str
    reference_transforms: Mapping[str, Transform] = field(default_factory=dict)

    def review(self) -> ReviewReport:
        return review_point_sets(
            self.points_a,
            self.points_b,
            scales=self.scales,
            tolerances=self.tolerances,
            required_matches=self.required_matches,
        )


def _integer_scan(points: tuple[Point, ...], transform: Transform) -> tuple[Point, ...]:
    converted: list[Point] = []
    for point in points:
        values = transform.apply(point)
        if any(value.denominator != 1 for value in values):
            raise ValueError(f"sample transform produced non-integer reading for {point.label}: {values}")
        converted.append(Point(point.label, int(values[0]), int(values[1]), int(values[2])))
    return tuple(converted)


def coplanar_sample() -> ForensicSample:
    """Six planar landmarks; both chirality classes cover all six."""
    points_b = _integer_scan(PLANAR_POINTS_A, MIRROR_TRANSFORM)
    return ForensicSample(
        key="coplanar-ambiguous",
        title="Only coplanar fiducials: handedness is undetermined",
        description=(
            "All A landmarks have z=0 and all B landmarks have z=7.  Flipping the "
            "source-normal sign changes determinant but leaves every planar image "
            "unchanged, so preserved and mirrored results both reach six pairs."
        ),
        points_a=PLANAR_POINTS_A,
        points_b=points_b,
        scales=SAMPLE_SCALES,
        tolerances=SAMPLE_TOLERANCES,
        required_matches=len(PLANAR_POINTS_A),
        expected_direction="undetermined",
        reference_transforms={
            "mirrored": MIRROR_TRANSFORM,
            "preserved": PLANAR_PRESERVED_EQUIVALENT,
        },
    )


def offplane_mirror_sample() -> ForensicSample:
    """Six planar landmarks plus one off-plane marker exported as a mirror."""
    points_a = PLANAR_POINTS_A + (OFFPLANE_POINT_A,)
    points_b = _integer_scan(points_a, MIRROR_TRANSFORM)
    return ForensicSample(
        key="offplane-mirror",
        title="Added off-plane marker: mirrored direction is distinguished",
        description=(
            "P7 has z=2 in A and is exported to z=10 by the determinant -1 map. "
            "The determinant +1 planar equivalent predicts z=4 and misses by 6, "
            "beyond the one-unit per-axis tolerance.  The mirror class reaches "
            "all seven pairs; the preserved class can explain only the six planar ones."
        ),
        points_a=points_a,
        points_b=points_b,
        scales=SAMPLE_SCALES,
        tolerances=SAMPLE_TOLERANCES,
        required_matches=len(points_a),
        expected_direction="mirrored",
        reference_transforms={"mirrored": MIRROR_TRANSFORM},
    )


def offplane_preserved_sample() -> ForensicSample:
    """Symmetric augmented fixture exported by a determinant +1 map."""
    points_a = PLANAR_POINTS_A + (OFFPLANE_POINT_A,)
    points_b = _integer_scan(points_a, PRESERVED_OFFPLANE_TRANSFORM)
    return ForensicSample(
        key="offplane-preserved",
        title="Added off-plane marker: preserved direction is distinguished",
        description=(
            "The same planar configuration is supplemented by P7 at z=2.  The "
            "determinant +1 map sends it to z=4; the mirror extension of the planar "
            "mapping would send it to z=10 and is outside tolerance."
        ),
        points_a=points_a,
        points_b=points_b,
        scales=SAMPLE_SCALES,
        tolerances=SAMPLE_TOLERANCES,
        required_matches=len(points_a),
        expected_direction="preserved",
        reference_transforms={"preserved": PRESERVED_OFFPLANE_TRANSFORM},
    )


def all_samples() -> tuple[ForensicSample, ...]:
    return (coplanar_sample(), offplane_mirror_sample(), offplane_preserved_sample())

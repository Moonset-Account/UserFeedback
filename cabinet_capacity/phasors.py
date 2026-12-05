"""Phasor parsing and input-given rotation matrix helpers.

The capacity model represents every harmonic order as a complex current
phasor ``re + j*im``.  Rotation matrices are *supplied by the input document*
(per phase, and optionally per harmonic order); this module only parses and
applies them - it does not invent phase conventions beyond the standard
rotation formula used when an angle shorthand is requested.
"""

from __future__ import annotations

import cmath
import math
from typing import Any, Iterable

Number = int | float


class PhasorError(ValueError):
    """Raised when a phasor or rotation matrix cannot be parsed."""


def _finite_number(value: Any, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise PhasorError(f"{what} must be a finite number, got {type(value).__name__}")
    result = float(value)
    if not math.isfinite(result):
        raise PhasorError(f"{what} must be finite, got {value!r}")
    return result


def parse_phasor(value: Any) -> complex:
    """Parse a phasor from the supported JSON shapes.

    Supported shapes:

    * ``12.5`` (real scalar, angle 0)
    * ``[re, im]``
    * ``{"re": 1.0, "im": -2.0}``
    * ``{"mag": 10.0, "deg": 120.0}`` (keys ``magnitude``/``angle_deg``/
      ``phase_deg`` and ``rad``/``angle_rad`` are also accepted)
    """
    if isinstance(value, complex):
        if not (math.isfinite(value.real) and math.isfinite(value.imag)):
            raise PhasorError("phasor must be finite")
        return value

    if isinstance(value, bool):
        raise PhasorError("phasor must not be a boolean")

    if isinstance(value, (int, float)):
        return complex(_finite_number(value, "phasor scalar"), 0.0)

    if isinstance(value, (list, tuple)):
        if len(value) != 2:
            raise PhasorError(f"phasor pair must have exactly 2 components, got {len(value)}")
        return complex(_finite_number(value[0], "phasor.re"),
                      _finite_number(value[1], "phasor.im"))

    if isinstance(value, dict):
        if "re" in value or "im" in value:
            return complex(
                _finite_number(value.get("re", 0.0), "phasor.re"),
                _finite_number(value.get("im", 0.0), "phasor.im"),
            )

        mag_key = next((k for k in ("mag", "magnitude", "amplitude", "amp") if k in value), None)
        if mag_key is None:
            raise PhasorError(
                "phasor object needs re/im or mag (+ angle), got keys "
                + ", ".join(sorted(value.keys()))
            )
        magnitude = _finite_number(value[mag_key], "phasor.mag")
        if magnitude < 0:
            raise PhasorError("phasor magnitude must be non-negative")

        deg_key = next((k for k in ("deg", "degrees", "angle_deg", "phase_deg") if k in value), None)
        rad_key = next((k for k in ("rad", "radians", "angle_rad", "phase_rad") if k in value), None)
        if deg_key is not None:
            angle = math.radians(_finite_number(value[deg_key], "phasor.angle_deg"))
        elif rad_key is not None:
            angle = _finite_number(value[rad_key], "phasor.angle_rad")
        else:
            angle = 0.0
        return cmath.rect(magnitude, angle)

    raise PhasorError(f"unsupported phasor representation: {type(value).__name__}")


def parse_matrix(spec: Any) -> tuple[tuple[float, float], tuple[float, float]]:
    """Parse a 2x2 real rotation matrix given as ``[[a,b],[c,d]]``."""
    if not isinstance(spec, (list, tuple)) or len(spec) != 2:
        raise PhasorError("rotation matrix must be a 2x2 list")
    rows: list[tuple[float, float]] = []
    for row in spec:
        if not isinstance(row, (list, tuple)) or len(row) != 2:
            raise PhasorError("rotation matrix rows must each contain 2 numbers")
        rows.append((_finite_number(row[0], "matrix entry"),
                      _finite_number(row[1], "matrix entry")))
    return (rows[0], rows[1])


def rotation_matrix(angle_rad: float) -> tuple[tuple[float, float], tuple[float, float]]:
    """Standard counter-clockwise 2D rotation matrix ``R(theta)``."""
    c = math.cos(angle_rad)
    s = math.sin(angle_rad)
    return ((c, -s), (s, c))


def apply_matrix(matrix: tuple[tuple[float, float], tuple[float, float]],
                 phasor: complex) -> complex:
    """Apply a 2x2 matrix to the column vector ``(re, im)``."""
    (a, b), (c, d) = matrix
    return complex(
        a * phasor.real + b * phasor.imag,
        c * phasor.real + d * phasor.imag,
    )


def standard_order_matrices(
    phase_angles_deg: dict[str, float],
    orders: Iterable[int],
    *,
    multiply_by_order: bool = True,
) -> dict[str, dict[int, tuple[tuple[float, float], tuple[float, float]]]]:
    """Build the physically standard per-order rotation tables.

    For phase ``p`` with reference angle ``theta_p`` (e.g. A=0, B=-120,
    C=+120) and harmonic order ``h`` the matrix is ``R(h*theta_p)`` when
    ``multiply_by_order`` is true (the usual phase-sequence rule: triplen
    orders land at 0 degrees).  This is only a convenience for generating
    synthetic inputs; production inputs should carry explicit matrices.
    """
    tables: dict[str, dict[int, tuple[tuple[float, float], tuple[float, float]]]] = {}
    for phase, angle_deg in phase_angles_deg.items():
        tables[phase] = {}
        for order in orders:
            factor = order if multiply_by_order else 1
            tables[phase][int(order)] = rotation_matrix(math.radians(angle_deg * factor))
    return tables


class RotationTable:
    """Resolves the input-given rotation matrix for ``(phase, order)``.

    Accepted JSON shapes for ``rotation_matrices``::

        {"A": [[1,0],[0,1]], "B": [[...]]}                 # same matrix all orders
        {"A": {"1": [[...]], "3": [[...]]}, "B": {...}}    # per order
    """

    def __init__(self, raw: Any, phases: Iterable[str]):
        self.phases = tuple(phases)
        self._flat: dict[str, tuple[tuple[float, float], tuple[float, float]]] = {}
        self._by_order: dict[tuple[str, int], tuple[tuple[float, float], tuple[float, float]]] = {}
        if raw is None:
            return
        if not isinstance(raw, dict):
            raise PhasorError("rotation_matrices must be an object keyed by phase")

        order_keys = {"1", "2", "3", "4", "5", "6", "7", "8", "9"}
        for phase, spec in raw.items():
            if isinstance(spec, dict) and spec and all(str(k) in order_keys or _is_int_key(k)
                                                       for k in spec):
                for order_key, matrix_spec in spec.items():
                    order = _parse_order_key(order_key)
                    self._by_order[(phase, order)] = parse_matrix(matrix_spec)
            else:
                self._flat[phase] = parse_matrix(spec)

    def matrix_for(self, phase: str, order: int):
        specific = self._by_order.get((phase, int(order)))
        if specific is not None:
            return specific
        flat = self._flat.get(phase)
        if flat is not None:
            return flat
        raise PhasorError(
            f"no rotation matrix supplied for phase {phase!r} at harmonic order {order}; "
            "provide a per-phase matrix or a per-order entry"
        )

    def coverage_orders(self) -> set[int]:
        return {h for (_, h) in self._by_order}


def _is_int_key(key: Any) -> bool:
    try:
        int(str(key))
        return True
    except (TypeError, ValueError):
        return False


def _parse_order_key(key: Any) -> int:
    try:
        order = int(str(key))
    except (TypeError, ValueError) as exc:
        raise PhasorError(f"harmonic order key must be an integer, got {key!r}") from exc
    if order < 1:
        raise PhasorError(f"harmonic order must be >= 1, got {order}")
    return order


def sum_squared_magnitude(order_phasors: dict[int, complex]) -> float:
    """Sum of ``|I_h|^2`` over harmonic orders - the squared RMS quantity."""
    return sum(abs(z) ** 2 for z in order_phasors.values())


def rms_from_orders(order_phasors: dict[int, complex]) -> float:
    """True RMS over the harmonic spectrum: ``sqrt(sum_h |I_h|^2)``."""
    return math.sqrt(sum_squared_magnitude(order_phasors))


def phasor_to_dict(z: complex) -> dict[str, float]:
    return {"re": z.real, "im": z.imag}

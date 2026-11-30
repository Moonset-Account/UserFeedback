"""Data model and input validation for the evidence locator.

Physical model (all times are integers in the same unit):

* A *position* is a registered place, optionally with plane coordinates.
* A *sensor* is a synchronised pickup.  Its *fixed acquisition offset* is an
  unknown integer lying in a supplied inclusive range ``[offset_lo, offset_hi]``.
  One single offset per sensor is used for BOTH pulses (this is the
  "same fixed acquisition offset between the two sounds" rule).  A sensor with
  ``offset_lo == offset_hi`` has a known offset.
* A pulse emitted at position ``P`` at instant ``e`` is heard by sensor ``K``
  along path ``q`` (usually ``direct`` or ``reflection``) at
  ``e + duration[P][q][K] + offset[K]``.
* All channels of one pulse share a single emission instant ``e``.
* One pulse may drop at most one channel; that sensor then contributes no
  arrival window for the pulse (its offset is still shared with the other
  pulse).

The offsets are the only unknown shared between the two pulses.  Known
offsets are the special case ``offset_lo == offset_hi``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, Mapping, Optional, Sequence, Tuple, Union

Window = Tuple[int, int]

#: Preferred order for the two documented arrival paths.
PATH_ORDER: Tuple[str, ...] = ("direct", "reflection")
DIRECT = "direct"
REFLECTION = "reflection"


class InputError(ValueError):
    """Raised when the supplied evidence record is malformed."""


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


@dataclass(frozen=True)
class Position:
    """A candidate location on the plane.

    ``x``/``y`` are optional metadata (they are not used by the solver because
    propagation times are supplied directly).  ``region`` is an optional
    human-facing grouping, e.g. ``"阅览室东区"``; two positions share a region
    when the labels are equal.  Same-origin verdicts are always decided on
    position identity, never on region.
    """

    name: str
    x: Optional[float] = None
    y: Optional[float] = None
    region: Optional[str] = None

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise InputError("position name must be a non-empty string")
        for axis, value in (("x", self.x), ("y", self.y)):
            if value is not None and not isinstance(value, (int, float)):
                raise InputError(f"position {self.name!r}: {axis} must be numeric")
        if self.region is not None and (
            not isinstance(self.region, str) or not self.region
        ):
            raise InputError(f"position {self.name!r}: region must be a string")


@dataclass(frozen=True)
class Sensor:
    """A synchronised pickup with an unknown-but-bounded fixed offset.

    ``offset_lo``/``offset_hi`` bound the sensor's fixed acquisition offset;
    either may be ``None`` for "unbounded on that side".  The default is fully
    unbounded, i.e. the offset is unknown and only the *equality between the
    two sounds* is enforced.  Use :meth:`known` for a sensor whose offset is
    exactly known, or pass explicit integers to bound it.

    Exactly one integer offset per sensor is used for BOTH pulses.
    """

    name: str
    offset_lo: Optional[int] = None
    offset_hi: Optional[int] = None

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise InputError("sensor name must be a non-empty string")
        for axis, value in (("offset_lo", self.offset_lo),
                            ("offset_hi", self.offset_hi)):
            if value is not None and not _is_int(value):
                raise InputError(f"sensor {self.name!r}: {axis} must be an int or None")
        if (
            self.offset_lo is not None
            and self.offset_hi is not None
            and self.offset_lo > self.offset_hi
        ):
            raise InputError(f"sensor {self.name!r}: offset_lo must be <= offset_hi")

    @classmethod
    def known(cls, name: str, offset: int) -> "Sensor":
        """A sensor whose offset is known exactly."""
        return cls(name, offset, offset)

    @property
    def offset_range(self) -> Tuple[Optional[int], Optional[int]]:
        return (self.offset_lo, self.offset_hi)

    def admits(self, offset: object) -> bool:
        if not _is_int(offset):
            return False
        if self.offset_lo is not None and offset < self.offset_lo:  # type: ignore[operator]
            return False
        if self.offset_hi is not None and offset > self.offset_hi:  # type: ignore[operator]
            return False
        return True


@dataclass(frozen=True)
class Pulse:
    """Integer arrival windows for one pulse.

    ``windows`` maps sensor name to inclusive ``(earliest, latest)`` bounds.
    ``missing_sensor`` names the single channel that was not recorded; that
    sensor has no window.  When omitted, a single absent sensor is inferred.
    """

    windows: Mapping[str, Window]
    missing_sensor: Optional[str] = None
    label: str = "pulse"


@dataclass(frozen=True)
class Problem:
    """A validated evidence record ready for the solver.

    ``pulses`` always has exactly two entries (``pulse_a``, ``pulse_b``).
    """

    sensors: Tuple[Sensor, ...]
    positions: Tuple[Position, ...]
    durations: Mapping[str, Mapping[str, Mapping[str, int]]]
    pulses: Tuple[Pulse, Pulse]

    @property
    def sensor_names(self) -> Tuple[str, ...]:
        return tuple(s.name for s in self.sensors)

    @property
    def position_names(self) -> Tuple[str, ...]:
        return tuple(p.name for p in self.positions)

    @property
    def sensors_by_name(self) -> Dict[str, Sensor]:
        return {s.name: s for s in self.sensors}

    def paths_for(self, position: str) -> Tuple[str, ...]:
        table = self.durations[position]
        known = [p for p in PATH_ORDER if p in table]
        extra = sorted(set(table) - set(known))
        return tuple(known + extra)


# ---------------------------------------------------------------------------
# Input coercion
# ---------------------------------------------------------------------------

PositionLike = Union[str, Position, Sequence[object]]
SensorLike = Union[Sensor, Mapping[str, object], Sequence[object]]


def build_problem(
    sensors: Iterable[SensorLike],
    positions: Iterable[PositionLike],
    durations: Mapping[str, Mapping[str, Mapping[str, int]]],
    pulses: Iterable[Union[Pulse, Mapping[str, object]]],
) -> Problem:
    """Normalise loosely typed input into a validated :class:`Problem`.

    ``sensors`` items may be :class:`Sensor`, ``{"name":..., "offset_lo":...,
    "offset_hi":...}``, ``{"name":..., "offset":...}`` (known), ``(name, lo,
    hi)`` or ``(name, offset)``.

    ``durations[position]`` is either ``{sensor: time}`` (a single path, taken
    as ``direct``) or ``{path_name: {sensor: time}}``.

    ``pulses`` items may be :class:`Pulse` or ``{"windows": {...},
    "missing_sensor": ..., "label": ...}``.
    """
    sensor_objs = tuple(_coerce_sensor(s) for s in sensors)
    if not sensor_objs:
        raise InputError("at least one sensor is required")
    names = [s.name for s in sensor_objs]
    if len(set(names)) != len(names):
        raise InputError("sensor names must be unique")

    position_objs = tuple(_coerce_position(p) for p in positions)
    if not position_objs:
        raise InputError("at least one candidate position is required")
    pnames = [p.name for p in position_objs]
    if len(set(pnames)) != len(pnames):
        raise InputError("position names must be unique")

    duration_map = _coerce_durations(durations, pnames, names)
    pulse_objs = tuple(_coerce_pulse(p, names) for p in pulses)
    if len(pulse_objs) != 2:
        raise InputError(
            "exactly two pulses are required (the two device tones); "
            f"got {len(pulse_objs)}"
        )

    return Problem(
        sensors=sensor_objs,
        positions=position_objs,
        durations=duration_map,
        pulses=(pulse_objs[0], pulse_objs[1]),
    )


def _coerce_position(value: object) -> Position:
    if isinstance(value, Position):
        return value
    if isinstance(value, str):
        return Position(value)
    if isinstance(value, Mapping):
        if "name" not in value:
            raise InputError(f"position mapping needs 'name': {value!r}")
        return Position(
            str(value["name"]),
            value.get("x"),  # type: ignore[arg-type]
            value.get("y"),  # type: ignore[arg-type]
            value.get("region"),  # type: ignore[arg-type]
        )
    if isinstance(value, (tuple, list)) and len(value) in (3, 4):
        region = value[3] if len(value) == 4 else None
        return Position(str(value[0]), value[1], value[2], region)  # type: ignore[arg-type]
    raise InputError(f"cannot interpret position {value!r}")


def _coerce_sensor(value: object) -> Sensor:
    if isinstance(value, Sensor):
        return value
    if isinstance(value, Mapping):
        if "name" not in value:
            raise InputError(f"sensor mapping needs 'name': {value!r}")
        name = str(value["name"])
        if "offset_lo" in value or "offset_hi" in value:
            return Sensor(name, value.get("offset_lo", 0), value.get("offset_hi", 0))  # type: ignore[arg-type]
        if "offset" in value:
            return Sensor.known(name, value["offset"])  # type: ignore[arg-type]
        return Sensor(name)
    if isinstance(value, (tuple, list)):
        if len(value) == 1:
            return Sensor(str(value[0]))
        if len(value) == 2:
            return Sensor.known(str(value[0]), value[1])  # type: ignore[arg-type]
        if len(value) == 3:
            return Sensor(str(value[0]), value[1], value[2])  # type: ignore[arg-type]
    raise InputError(f"cannot interpret sensor {value!r}")


def _coerce_durations(
    durations: Mapping[str, Mapping[str, Mapping[str, int]]],
    positions: Sequence[str],
    sensor_names: Sequence[str],
) -> Dict[str, Dict[str, Dict[str, int]]]:
    if not isinstance(durations, Mapping):
        raise InputError("durations must map position -> propagation times")
    missing = [p for p in positions if p not in durations]
    if missing:
        raise InputError(f"missing propagation times for positions: {missing}")
    sensor_set = set(sensor_names)

    result: Dict[str, Dict[str, Dict[str, int]]] = {}
    for pos in positions:
        raw = durations[pos]
        if not isinstance(raw, Mapping) or not raw:
            raise InputError(f"durations[{pos!r}] must be a non-empty mapping")

        if set(raw) <= sensor_set:
            paths: Dict[str, Mapping[str, object]] = {DIRECT: raw}
        else:
            paths = {}
            for path_name, table in raw.items():
                if not isinstance(path_name, str) or not path_name:
                    raise InputError(
                        f"durations[{pos!r}]: path names must be non-empty strings"
                    )
                if not isinstance(table, Mapping):
                    raise InputError(
                        f"durations[{pos!r}][{path_name!r}] must be a mapping"
                    )
                paths[path_name] = table

        per_path: Dict[str, Dict[str, int]] = {}
        for path_name, table in paths.items():
            if set(table) != sensor_set:
                absent = sorted(sensor_set - set(table))
                extra = sorted(set(table) - sensor_set)
                raise InputError(
                    f"durations[{pos!r}][{path_name!r}] must cover exactly the "
                    f"sensors {list(sensor_names)}; missing {absent}, "
                    f"unexpected {extra}"
                )
            checked: Dict[str, int] = {}
            for sensor in sensor_names:
                value = table[sensor]
                if not _is_int(value):
                    raise InputError(
                        f"duration {pos!r}/{path_name}/{sensor} must be an int"
                    )
                if value < 0:
                    raise InputError(
                        f"duration {pos!r}/{path_name}/{sensor} must be >= 0"
                    )
                checked[sensor] = int(value)
            per_path[path_name] = checked
        result[pos] = per_path
    return result


def _coerce_pulse(value: object, sensor_names: Sequence[str]) -> Pulse:
    if isinstance(value, Pulse):
        pulse = value
    elif isinstance(value, Mapping):
        if "windows" not in value:
            raise InputError(f"pulse mapping needs 'windows': {value!r}")
        pulse = Pulse(
            windows=value["windows"],  # type: ignore[arg-type]
            missing_sensor=value.get("missing_sensor"),  # type: ignore[arg-type]
            label=str(value.get("label", "pulse")),
        )
    else:
        raise InputError(f"cannot interpret pulse {value!r}")

    if not isinstance(pulse.windows, Mapping):
        raise InputError(f"{pulse.label}: windows must be a mapping")
    sensor_set = set(sensor_names)

    seen: Dict[str, Window] = {}
    for sensor, window in pulse.windows.items():
        if sensor not in sensor_set:
            raise InputError(f"{pulse.label}: unknown sensor {sensor!r}")
        if (
            not isinstance(window, (tuple, list))
            or len(window) != 2
            or not all(_is_int(x) for x in window)
            or window[0] > window[1]
        ):
            raise InputError(
                f"{pulse.label}/{sensor}: window must be an int pair (lo, hi) "
                "with lo <= hi"
            )
        seen[sensor] = (int(window[0]), int(window[1]))

    missing = pulse.missing_sensor
    if missing is None:
        absent = [s for s in sensor_names if s not in seen]
        if len(absent) > 1:
            raise InputError(
                f"{pulse.label}: windows absent for several sensors {absent}; "
                "at most one channel may be dropped"
            )
        missing = absent[0] if absent else None
    else:
        if missing not in sensor_set:
            raise InputError(
                f"{pulse.label}: missing_sensor {missing!r} is not a known sensor"
            )
        if missing in seen:
            raise InputError(
                f"{pulse.label}: missing_sensor {missing!r} also has a window"
            )

    expected = sensor_set - ({missing} if missing else set())
    if set(seen) != expected:
        absent = sorted(expected - set(seen))
        raise InputError(
            f"{pulse.label}: missing windows for {absent}"
        )
    return Pulse(windows=dict(seen), missing_sensor=missing, label=pulse.label)

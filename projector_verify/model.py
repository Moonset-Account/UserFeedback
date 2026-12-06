"""数据模型与输入归一化。

本模块只使用 Python 标准库。题面约定（见 README）：

* 采样时刻 ``t`` 与候选周期 ``P`` 都是整数微秒（µs）；
* 每个段（两段屏摄 + 标定片）拥有独立的未知起相；
* 设备在一个周期内只亮一段连续的 ``k`` 个整数拍（亮拍数），
  该亮区允许跨过周期零点；
* 被标作遮挡的行不参与任何判定，但仍可生成逐行预测供复核参考。

相位约定（全项目统一）：

    对周期 P，相位 ``s`` 是亮区在余数坐标 ``r = t mod P`` 上的起点，
    即亮区为循环窗口 ``W(s, k) = {s, s+1, ..., s+k-1} mod P``，
    逐行预测为 ``(t mod P - s) mod P < k``。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

__all__ = [
    "Row",
    "Segment",
    "Case",
    "PeriodRange",
    "BeatBounds",
    "CaseFormatError",
    "as_int_us",
    "normalize_label",
    "normalize_occluded",
    "load_case",
    "case_from_dict",
]


class CaseFormatError(ValueError):
    """输入案件数据不符合约定格式。"""


# ---------------------------------------------------------------------------
# 标量归一化
# ---------------------------------------------------------------------------

_BRIGHT_TOKENS = {
    "bright", "b", "1", "true", "t", "yes", "y", "on", "high",
    "亮", "明", "白", "高", "亮条纹",
}
_DARK_TOKENS = {
    "dark", "d", "0", "false", "f", "no", "n", "off", "low",
    "暗", "黑", "低", "暗条纹",
}
_OCCLUDED_TOKENS = {
    "1", "true", "t", "yes", "y", "occluded", "blocked", "masked",
    "hidden", "mask", "occlusion", "遮挡", "被遮挡", "是",
}


def as_int_us(value: Any, field_name: str = "time") -> int:
    """把时刻/周期/拍数归一化为整数微秒（拒绝非整数浮点）。"""
    if isinstance(value, bool):
        raise CaseFormatError(f"{field_name} 必须是整数微秒，收到布尔值 {value!r}")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not value.is_integer():
            raise CaseFormatError(
                f"{field_name} 必须是整数微秒，收到非整数浮点 {value!r}"
            )
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        try:
            return int(text)
        except ValueError as exc:
            raise CaseFormatError(
                f"{field_name} 必须是整数微秒，收到字符串 {value!r}"
            ) from exc
    raise CaseFormatError(f"{field_name} 必须是整数微秒，收到 {type(value)!r}")


def normalize_label(value: Any) -> bool:
    """把多种明暗观测写法归一化为 ``True=亮 / False=暗``。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        if value == 1:
            return True
        if value == 0:
            return False
        raise CaseFormatError(f"明暗观测只接受 0/1 或布尔值，收到 {value!r}")
    if isinstance(value, float):
        if value == 1:
            return True
        if value == 0:
            return False
        raise CaseFormatError(f"明暗观测只接受 0/1，收到 {value!r}")
    if isinstance(value, str):
        token = value.strip().lower()
        if token in _BRIGHT_TOKENS:
            return True
        if token in _DARK_TOKENS:
            return False
        # 兼容 "亮:xxx" 之类
        if any(tok in value for tok in ("亮", "明")):
            return True
        if any(tok in value for tok in ("暗", "黑")):
            return False
        raise CaseFormatError(f"无法识别的明暗观测 {value!r}")
    raise CaseFormatError(f"无法识别的明暗观测 {value!r}")


def normalize_occluded(value: Any) -> bool:
    """归一化遮挡标记；缺省/None/0/False 视为未遮挡。"""
    if value is None:
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return int(value) != 0
    if isinstance(value, str):
        return value.strip().lower() in _OCCLUDED_TOKENS
    return bool(value)


# ---------------------------------------------------------------------------
# 领域对象
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Row:
    """单行采样观测。

    ``time_us`` 为该行逐行采样时刻（整数 µs）；``bright`` 为条纹明暗；
    ``occluded=True`` 的行被标作遮挡，不参与判定。
    """

    time_us: int
    bright: bool
    occluded: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "time_us", as_int_us(self.time_us, "row.time_us"))
        if not isinstance(self.bright, bool):
            object.__setattr__(self, "bright", normalize_label(self.bright))
        object.__setattr__(self, "occluded", normalize_occluded(self.occluded))

    def to_dict(self) -> dict[str, Any]:
        return {
            "time_us": self.time_us,
            "bright": self.bright,
            "occluded": self.occluded,
        }


@dataclass
class Segment:
    """一段屏摄或标定片的逐行观测集合；每段拥有独立起相。"""

    name: str
    rows: list[Row] = field(default_factory=list)
    role: str = "segment"  # "segment"（两段屏摄）或 "calibration"（标定片）

    def __post_init__(self) -> None:
        if not self.name or not isinstance(self.name, str):
            raise CaseFormatError("每个段必须有非空 name")
        normalized: list[Row] = []
        for row in self.rows:
            if isinstance(row, Row):
                normalized.append(row)
            elif isinstance(row, dict):
                normalized.append(row_from_dict(row))
            else:
                raise CaseFormatError(
                    f"段 {self.name!r} 的行必须是 Row 或 dict，收到 {type(row)!r}"
                )
        self.rows = normalized
        if self.role not in ("segment", "calibration"):
            raise CaseFormatError(
                f"段 {self.name!r} 的 role 只能是 'segment'/'calibration'，收到 {self.role!r}"
            )

    @classmethod
    def from_arrays(
        cls,
        name: str,
        times: Sequence[int],
        labels: Sequence[Any],
        occluded: Sequence[Any] | None = None,
        *,
        role: str = "segment",
    ) -> "Segment":
        """从平行数组构造段，便于合成数据与测试使用。"""
        if len(times) != len(labels):
            raise CaseFormatError(
                f"段 {name!r}: times 与 labels 长度不一致 "
                f"({len(times)} vs {len(labels)})"
            )
        if occluded is not None and len(occluded) != len(times):
            raise CaseFormatError(
                f"段 {name!r}: occluded 与 times 长度不一致"
            )
        rows = [
            Row(
                time_us=times[i],
                bright=labels[i],
                occluded=(occluded[i] if occluded is not None else False),
            )
            for i in range(len(times))
        ]
        return cls(name=name, rows=rows, role=role)

    def judged_rows(self) -> list[Row]:
        """未被遮挡、参与判定的行（保持原顺序）。"""
        return [row for row in self.rows if not row.occluded]

    def count_judged(self) -> int:
        return sum(1 for row in self.rows if not row.occluded)

    def count_occluded(self) -> int:
        return sum(1 for row in self.rows if row.occluded)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "role": self.role,
            "rows": [row.to_dict() for row in self.rows],
        }


@dataclass(frozen=True)
class PeriodRange:
    """候选周期闭区间 [lo, hi]，单位整数微秒。"""

    lo: int
    hi: int

    def __post_init__(self) -> None:
        lo = as_int_us(self.lo, "period_range.lo")
        hi = as_int_us(self.hi, "period_range.hi")
        if lo < 1:
            raise CaseFormatError(f"候选周期下界必须 ≥ 1 µs，收到 {lo}")
        if hi < lo:
            raise CaseFormatError(f"候选周期区间为空：lo={lo} > hi={hi}")
        object.__setattr__(self, "lo", lo)
        object.__setattr__(self, "hi", hi)

    def periods(self) -> Iterable[int]:
        return range(self.lo, self.hi + 1)

    def contains(self, period: int) -> bool:
        return self.lo <= period <= self.hi


@dataclass(frozen=True)
class BeatBounds:
    """亮拍数 k 的可选绝对上下界（闭区间）。

    默认 ``lo=1, hi=None`` 表示每个周期枚举 ``1..P`` 拍。
    ``hi`` 若给出则按 ``min(hi, P)`` 截断。
    """

    lo: int = 1
    hi: int | None = None

    def __post_init__(self) -> None:
        lo = as_int_us(self.lo, "beat_range.lo")
        if lo < 1:
            raise CaseFormatError(f"亮拍数下界必须 ≥ 1，收到 {lo}")
        if self.hi is not None:
            hi = as_int_us(self.hi, "beat_range.hi")
            if hi < lo:
                raise CaseFormatError(f"亮拍数区间为空：lo={lo} > hi={hi}")
            object.__setattr__(self, "hi", hi)
        object.__setattr__(self, "lo", lo)

    def clamp(self, period: int) -> tuple[int, int]:
        """返回给定周期 P 下实际使用的 [k_min, k_max]。"""
        k_min = max(1, self.lo)
        k_max = period if self.hi is None else min(period, self.hi)
        return k_min, k_max


@dataclass
class Case:
    """一次鉴定案件：两段屏摄 + 标定片 + 候选周期范围。"""

    period_range: PeriodRange
    segments: list[Segment] = field(default_factory=list)
    calibration: Segment | None = None
    beat_bounds: BeatBounds = field(default_factory=BeatBounds)
    name: str = "case"

    def __post_init__(self) -> None:
        if not isinstance(self.period_range, PeriodRange):
            raise CaseFormatError("period_range 必须是 PeriodRange")
        normalized_segments: list[Segment] = []
        for seg in self.segments:
            if isinstance(seg, Segment):
                normalized_segments.append(seg)
            elif isinstance(seg, dict):
                normalized_segments.append(segment_from_dict(seg, default_role="segment"))
            else:
                raise CaseFormatError(
                    f"segments 必须是 Segment/dict 列表，收到 {type(seg)!r}"
                )
        self.segments = normalized_segments
        if self.calibration is not None and not isinstance(self.calibration, Segment):
            if isinstance(self.calibration, dict):
                self.calibration = segment_from_dict(
                    self.calibration, default_role="calibration"
                )
            else:
                raise CaseFormatError("calibration 必须是 Segment 或 dict")
        names = [seg.name for seg in self.datasets()]
        if len(set(names)) != len(names):
            raise CaseFormatError(f"各段名称必须唯一，收到 {names}")
        if not self.datasets():
            raise CaseFormatError("案件至少需要一个段（两段屏摄或标定片）")

    def datasets(self) -> list[Segment]:
        """参与联合判定的全部数据集：两段屏摄 + 标定片（标定片在最后）。"""
        result = list(self.segments)
        if self.calibration is not None:
            result.append(self.calibration)
        return result

    def primary_segments(self) -> list[Segment]:
        return list(self.segments)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "period_range": [self.period_range.lo, self.period_range.hi],
            "beat_range": [
                self.beat_bounds.lo,
                None if self.beat_bounds.hi is None else self.beat_bounds.hi,
            ],
            "segments": [seg.to_dict() for seg in self.segments],
            "calibration": (
                None if self.calibration is None else self.calibration.to_dict()
            ),
        }


# ---------------------------------------------------------------------------
# dict / JSON 载入
# ---------------------------------------------------------------------------

_TIME_KEYS = ("time_us", "timestamp_us", "timestamp", "time", "t", "ts")
_LABEL_KEYS = ("bright", "is_bright", "label", "y", "observation", "value", "stripe")
_OCCLUDDED_KEYS = (
    "occluded", "is_occluded", "blocked", "masked", "hidden", "mask",
    "occlusion", "遮挡",
)
_NAME_KEYS = ("name", "id", "label_name")


def _first_key(mapping: dict[str, Any], keys: Sequence[str]) -> Any:
    for key in keys:
        if key in mapping:
            return mapping[key]
    return None


def row_from_dict(data: dict[str, Any]) -> Row:
    if not isinstance(data, dict):
        raise CaseFormatError(f"行必须是对象，收到 {type(data)!r}")
    time_value = _first_key(data, _TIME_KEYS)
    if time_value is None:
        raise CaseFormatError(f"行缺少采样时刻字段（接受 {_TIME_KEYS}）: {data!r}")
    label_value = _first_key(data, _LABEL_KEYS)
    if label_value is None:
        raise CaseFormatError(f"行缺少明暗观测字段（接受 {_LABEL_KEYS}）: {data!r}")
    occ_value = _first_key(data, _OCCLUDDED_KEYS)
    return Row(
        time_us=time_value,
        bright=label_value,
        occluded=(False if occ_value is None else occ_value),
    )


def segment_from_dict(data: dict[str, Any], *, default_role: str = "segment") -> Segment:
    if not isinstance(data, dict):
        raise CaseFormatError(f"段必须是对象，收到 {type(data)!r}")
    name = _first_key(data, _NAME_KEYS)
    if name is None:
        name = default_role
    rows_data = data.get("rows") or data.get("observations") or data.get("samples")
    if rows_data is None:
        # 兼容平行数组写法 {"times": [...], "labels": [...]}
        times = data.get("times") or data.get("time_us") or data.get("t")
        labels = data.get("labels") or data.get("y") or data.get("bright")
        occ = data.get("occluded") or data.get("masked")
        if times is None or labels is None:
            raise CaseFormatError(
                f"段 {name!r} 缺少 rows/observations 或平行数组 times+labels"
            )
        return Segment.from_arrays(
            str(name), times, labels, occ,
            role=str(data.get("role", default_role)),
        )
    rows = [row_from_dict(row) for row in rows_data]
    role = str(data.get("role", default_role))
    return Segment(name=str(name), rows=rows, role=role)


def _parse_range(value: Any, *, field: str) -> tuple[int, int]:
    if isinstance(value, PeriodRange):
        return value.lo, value.hi
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return as_int_us(value[0], f"{field}[0]"), as_int_us(value[1], f"{field}[1]")
    raise CaseFormatError(f"{field} 必须是 [lo, hi] 二元组，收到 {value!r}")


def _parse_beat_range(value: Any) -> BeatBounds:
    """解析拍数范围；上界允许 null/None，表示按周期 P 截断。"""
    if isinstance(value, BeatBounds):
        return value
    if isinstance(value, (list, tuple)) and len(value) == 2:
        lo = as_int_us(value[0], "beat_range[0]")
        hi = None if value[1] is None else as_int_us(value[1], "beat_range[1]")
        return BeatBounds(lo, hi)
    raise CaseFormatError(f"beat_range 必须是 [lo, hi] 二元组（hi 可 null），收到 {value!r}")


def case_from_dict(data: dict[str, Any]) -> Case:
    """从普通 dict 构造 Case，接受多种常见键名与中英文标签。"""
    if not isinstance(data, dict):
        raise CaseFormatError(f"案件必须是 JSON 对象，收到 {type(data)!r}")

    period_value = data.get("period_range") or data.get("periods") or data.get(
        "candidate_period_range"
    )
    if period_value is None:
        raise CaseFormatError("案件缺少 period_range（候选周期范围 [lo, hi]）")
    p_lo, p_hi = _parse_range(period_value, field="period_range")
    period_range = PeriodRange(p_lo, p_hi)

    beat_value = data.get("beat_range") or data.get("beats_range") or data.get(
        "bright_beat_range"
    )
    beat_bounds = BeatBounds()
    if beat_value is not None:
        beat_bounds = _parse_beat_range(beat_value)

    segments_data = data.get("segments")
    if segments_data is None:
        segments_data = [data.get("segment_a"), data.get("segment_b")]
        segments_data = [s for s in segments_data if s is not None]
    segments = [segment_from_dict(item, default_role="segment") for item in segments_data]

    calibration_data = data.get("calibration") or data.get("calibration_clip") or data.get(
        "标定片"
    )
    calibration = (
        segment_from_dict(calibration_data, default_role="calibration")
        if calibration_data is not None
        else None
    )

    # 也接受统一的 datasets 列表，用 role 区分标定片。
    datasets_data = data.get("datasets")
    if datasets_data:
        for item in datasets_data:
            seg = segment_from_dict(item, default_role="segment")
            if seg.role == "calibration" and calibration is None:
                calibration = seg
            else:
                segments.append(seg)

    name = str(data.get("name") or data.get("case_name") or "case")
    return Case(
        name=name,
        period_range=period_range,
        segments=segments,
        calibration=calibration,
        beat_bounds=beat_bounds,
    )


def load_case(path: str | Path) -> Case:
    """从 JSON 文件载入案件（使用 UTF-8）。"""
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CaseFormatError(f"无法读取案件文件 {path}: {exc}") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise CaseFormatError(f"案件文件不是合法 JSON: {exc}") from exc
    return case_from_dict(data)


def dump_case(case: Case, path: str | Path) -> None:
    """把 Case 写成 JSON（主要用于生成示例数据）。"""
    Path(path).write_text(
        json.dumps(case.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

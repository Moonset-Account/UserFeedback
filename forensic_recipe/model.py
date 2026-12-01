"""取证配方模型：数据类型、正演合成与读数相容性判定。

模型（与题面逐项对应）
----------------------
* 每份墨由至多 ``max_colorants`` 种候选色料组成，每种色料取**正整数份额**
  （``share_min .. share_max``），配方是规范化的
  ``(色料id, 整数份额)`` 元组集合。
* 每个候选色料在输入中给出各波段的**线性响应**向量 ``v_c[b]``；
  纸张底响应 ``P[p][b]`` 按纸张编号 ``paper_id`` 共用。
* 线性合成读数（仪器线性域）::

      L[b] = P[paper_id][b] + sum_{(c, s) in recipe} s * v_c[b]

* 仪器读数 = 线性合成 × 扫描增益 + 暗电流（一次扫描共用同一组
  候选 ``(gain, dark)``）::

      y_pred[b] = gain * L[b] + dark

* 超出量程的波段只记录饱和端（高限 ``range_max``）并带
  ``saturated_bands`` 标记；该波段按**删失不等式**
  ``y_pred[b] >= range_max - tol`` 判定，绝不把饱和端当作精确值。
* 非饱和波段按带容差的等式判定
  ``|y_pred[b] - y_obs[b]| <= tol + rel_tol * |y_obs[b]|``。

本模块只做“给定参数 -> 预测读数 / 相容性”的纯计算，枚举与联合判定在
:mod:`forensic_recipe.enumeration` 中。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

# ---- 结论状态常量（四分类） -------------------------------------------------

STATUS_NECESSARILY_SAME = "necessarily_same"
STATUS_POSSIBLY_SAME = "possibly_same"
STATUS_NECESSARILY_DIFFERENT = "necessarily_different"
STATUS_CONTRADICTION = "measurement_contradiction"

STATUS_ZH: Dict[str, str] = {
    STATUS_NECESSARILY_SAME: "必然同配方",
    STATUS_POSSIBLY_SAME: "可能同配方",
    STATUS_NECESSARILY_DIFFERENT: "必然不同",
    STATUS_CONTRADICTION: "整次测量矛盾",
}

ROLE_UNKNOWN_INK = "unknown_ink"
ROLE_CALIBRATION_CARD = "calibration_card"


# ---- 基本值对象 -------------------------------------------------------------

@dataclass(frozen=True, order=True)
class Recipe:
    """规范化配方：按色料 id 排序的 ``(colorant_id, integer_share)`` 元组。

    份额必须是正整数；同一色料在一个配方中至多出现一次。
    作为 frozen dataclass，它可直接放入 set / dict 作为“配方身份”。
    """

    items: Tuple[Tuple[str, int], ...]

    def __post_init__(self) -> None:
        ids = [cid for cid, _ in self.items]
        if ids != sorted(ids):
            raise ValueError(f"Recipe items must be sorted by colorant id: {self.items!r}")
        if len(set(ids)) != len(ids):
            raise ValueError(f"Duplicate colorant in recipe: {self.items!r}")
        for cid, share in self.items:
            if isinstance(share, bool) or not isinstance(share, int) or share < 1:
                raise ValueError(f"Share for {cid!r} must be a positive integer, got {share!r}")

    @property
    def colorant_ids(self) -> Tuple[str, ...]:
        return tuple(cid for cid, _ in self.items)

    def share_of(self, colorant_id: str) -> Optional[int]:
        for cid, share in self.items:
            if cid == colorant_id:
                return share
        return None

    def signature(self) -> Tuple[Tuple[str, int], ...]:
        """配方的规范身份（与 :attr:`items` 相同，便于阅读）。"""
        return self.items

    def to_dict(self) -> Dict[str, Any]:
        return {
            "colorants": [
                {"id": cid, "share": int(share)} for cid, share in self.items
            ]
        }

    @classmethod
    def from_dict(cls, data: MappingLike) -> "Recipe":
        """从 ``{"colorants": [{"id": ..., "share": ...}, ...]}`` 构造。

        输入顺序无关，内部按色料 id 排序。
        """
        entries = data["colorants"]
        pairs = [(str(e["id"]), int(e["share"])) for e in entries]
        pairs.sort(key=lambda p: p[0])
        return cls(tuple(pairs))

    def __str__(self) -> str:
        return "+".join(f"{cid}×{share}" for cid, share in self.items) or "<空配方>"


# 类型别名（避免在运行时依赖 typing.Mapping 的泛型细节）
MappingLike = Any


@dataclass(frozen=True)
class Calibration:
    """一次扫描共用的一组候选校准参数：标量增益 + 暗电流。"""

    gain: float
    dark: float

    def __post_init__(self) -> None:
        if not isinstance(self.gain, (int, float)) or not isinstance(self.dark, (int, float)):
            raise ValueError("gain/dark must be numeric")
        if self.gain <= 0:
            raise ValueError(f"gain must be positive, got {self.gain}")

    def key(self) -> Tuple[float, float]:
        return (float(self.gain), float(self.dark))

    def to_dict(self) -> Dict[str, float]:
        return {"gain": float(self.gain), "dark": float(self.dark)}

    @classmethod
    def from_dict(cls, data: MappingLike) -> "Calibration":
        return cls(gain=float(data["gain"]), dark=float(data["dark"]))

    def __str__(self) -> str:
        return f"gain={self.gain:g}, dark={self.dark:g}"


@dataclass(frozen=True)
class Colorant:
    id: str
    response: Tuple[float, ...]  # 各波段线性响应


@dataclass(frozen=True)
class Paper:
    id: str
    response: Tuple[float, ...]  # 纸底各波段响应，按纸张编号共用


@dataclass(frozen=True)
class Record:
    """一条被测记录：未知墨迹或已知配方的校色卡。"""

    id: str
    role: str
    scan_id: str
    paper_id: str
    reading: Tuple[float, ...]
    saturated_bands: Tuple[int, ...] = ()
    recipe: Optional[Recipe] = None  # 仅校色卡（已知配方）
    label: str = ""

    def __post_init__(self) -> None:
        if self.role not in (ROLE_UNKNOWN_INK, ROLE_CALIBRATION_CARD):
            raise ValueError(f"Unknown record role: {self.role!r}")
        if self.role == ROLE_CALIBRATION_CARD and self.recipe is None:
            raise ValueError(f"Calibration card {self.id!r} must carry a known recipe")
        if self.role == ROLE_UNKNOWN_INK and self.recipe is not None:
            raise ValueError(f"Unknown ink {self.id!r} must not carry a known recipe")
        for b in self.saturated_bands:
            if not isinstance(b, int) or isinstance(b, bool) or b < 0:
                raise ValueError(f"Bad saturated band index {b!r}")


@dataclass(frozen=True)
class CaseConfig:
    bands: Tuple[str, ...]
    tolerance: float = 1e-9          # 非饱和波段绝对容差（读数单位）
    relative_tolerance: float = 0.0    # 相对容差系数
    range_max: float = 1.0           # 仪器量程高限（饱和端）
    share_min: int = 1
    share_max: int = 5
    max_colorants: int = 3
    min_colorants: int = 1

    def __post_init__(self) -> None:
        if len(self.bands) == 0:
            raise ValueError("bands must not be empty")
        if self.tolerance < 0 or self.relative_tolerance < 0:
            raise ValueError("tolerances must be non-negative")
        if self.range_max <= 0:
            raise ValueError("range_max must be positive")
        if self.share_min < 1 or self.share_max < self.share_min:
            raise ValueError("Invalid share range")
        if self.min_colorants < 1 or self.max_colorants < self.min_colorants:
            raise ValueError("Invalid colorant count range")


@dataclass
class CaseData:
    """一个完整取证案件：波段、候选色料、纸张、候选校准、记录与查询对。"""

    config: CaseConfig
    colorants: Dict[str, Colorant]
    papers: Dict[str, Paper]
    gain_candidates: Tuple[float, ...]
    dark_candidates: Tuple[float, ...]
    records: List[Record] = field(default_factory=list)
    query_ink_ids: Optional[Tuple[str, str]] = None
    source_path: Optional[str] = None

    def band_count(self) -> int:
        return len(self.config.bands)

    def record_by_id(self, record_id: str) -> Record:
        for rec in self.records:
            if rec.id == record_id:
                return rec
        raise KeyError(f"Unknown record id: {record_id!r}")

    def query_records(self) -> Tuple[Record, Record]:
        if self.query_ink_ids is None:
            inks = [r for r in self.records if r.role == ROLE_UNKNOWN_INK]
            if len(inks) != 2:
                raise ValueError(
                    f"Case has {len(inks)} unknown-ink records; query.ink_ids must name exactly two"
                )
            return inks[0], inks[1]
        a, b = self.query_ink_ids
        ra, rb = self.record_by_id(a), self.record_by_id(b)
        if ra.role != ROLE_UNKNOWN_INK or rb.role != ROLE_UNKNOWN_INK:
            raise ValueError("query.ink_ids must reference two unknown_ink records")
        return ra, rb

    def cards_in_scan(self, scan_id: str) -> List[Record]:
        return [
            r for r in self.records
            if r.role == ROLE_CALIBRATION_CARD and r.scan_id == scan_id
        ]

    def validate(self) -> None:
        """交叉校验输入完整性（构造后由 io 层调用，也可直接调用）。"""
        n = self.band_count()
        if len(self.colorants) == 0:
            raise ValueError("At least one candidate colorant is required")
        for cid, c in self.colorants.items():
            if c.id != cid:
                raise ValueError(f"Colorant key {cid!r} != id {c.id!r}")
            if len(c.response) != n:
                raise ValueError(f"Colorant {cid!r} response length != band count {n}")
        for pid, p in self.papers.items():
            if p.id != pid:
                raise ValueError(f"Paper key {pid!r} != id {p.id!r}")
            if len(p.response) != n:
                raise ValueError(f"Paper {pid!r} response length != band count {n}")
        if not self.gain_candidates or any(g <= 0 for g in self.gain_candidates):
            raise ValueError("gain_candidates must be a non-empty list of positive numbers")
        if not self.dark_candidates or any(d < 0 for d in self.dark_candidates):
            raise ValueError("dark_candidates must be a non-empty list of non-negative numbers")
        seen = set()
        for rec in self.records:
            if rec.id in seen:
                raise ValueError(f"Duplicate record id {rec.id!r}")
            seen.add(rec.id)
            if rec.paper_id not in self.papers:
                raise ValueError(f"Record {rec.id!r} references unknown paper {rec.paper_id!r}")
            if len(rec.reading) != n:
                raise ValueError(f"Record {rec.id!r} reading length != band count {n}")
            for b in rec.saturated_bands:
                if b >= n:
                    raise ValueError(f"Record {rec.id!r} saturated band index {b} out of range")
            if rec.recipe is not None:
                for cid, _ in rec.recipe.items:
                    if cid not in self.colorants:
                        raise ValueError(
                            f"Record {rec.id!r} recipe references unknown colorant {cid!r}"
                        )
        qa, qb = self.query_records()
        if qa.scan_id != qb.scan_id:
            raise ValueError(
                f"Query inks {qa.id!r} and {qb.id!r} are in different scans "
                f"({qa.scan_id!r} vs {qb.scan_id!r}); one comparison must be within one scan"
            )
        cards = self.cards_in_scan(qa.scan_id)
        if not cards:
            raise ValueError(
                f"Scan {qa.scan_id!r} has no calibration cards; cannot constrain shared calibration"
            )


# ---- 正演 -------------------------------------------------------------------

def mixture_vector(
    recipe: Recipe, colorants: Dict[str, Colorant], n_bands: int
) -> Tuple[float, ...]:
    """配方中各候选色料按整数份额加权的线性响应之和。"""
    vec = [0.0] * n_bands
    for cid, share in recipe.items:
        response = colorants[cid].response
        for b in range(n_bands):
            vec[b] += float(share) * float(response[b])
    return tuple(vec)


def linear_sample_vector(
    case: CaseData, paper_id: str, recipe: Recipe
) -> Tuple[float, ...]:
    """纸底响应 + 色料混合线性响应（仪器线性域合成读数）。"""
    paper = case.papers[paper_id].response
    mix = mixture_vector(recipe, case.colorants, case.band_count())
    return tuple(float(paper[b]) + mix[b] for b in range(case.band_count()))


def forward_reading(
    case: CaseData, paper_id: str, recipe: Recipe, cal: Calibration
) -> Tuple[float, ...]:
    """完整正演：线性合成 -> 乘增益 -> 加暗电流。"""
    linear = linear_sample_vector(case, paper_id, recipe)
    return tuple(cal.gain * lin + cal.dark for lin in linear)


def predict_from_linear(
    paper_response: Sequence[float],
    mixture: Sequence[float],
    cal: Calibration,
) -> Tuple[float, ...]:
    """枚举热路径使用的正演：纸底与配方线性向量已预计算。"""
    return tuple(
        cal.gain * (float(paper_response[b]) + float(mixture[b])) + cal.dark
        for b in range(len(paper_response))
    )


# ---- 相容性判定 -------------------------------------------------------------

@dataclass(frozen=True)
class BandEvidence:
    band_index: int
    band: str
    observed: float
    predicted: float
    residual: float          # 非饱和带 = pred-obs；饱和带 = pred-range_max
    saturated: bool
    compatible: bool
    rule: str


@dataclass(frozen=True)
class RecordEvidence:
    record_id: str
    role: str
    paper_id: str
    scan_id: str
    recipe: Optional[Recipe]
    calibration: Calibration
    bands: Tuple[BandEvidence, ...]

    @property
    def compatible(self) -> bool:
        return all(b.compatible for b in self.bands)

    @property
    def max_exact_abs_residual(self) -> float:
        """非饱和波段上的最大 |pred-obs|（饱和带不参与精确残差）。"""
        vals = [abs(b.residual) for b in self.bands if not b.saturated]
        return max(vals) if vals else 0.0

    @property
    def saturated_bands(self) -> Tuple[int, ...]:
        return tuple(b.band_index for b in self.bands if b.saturated)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "record_id": self.record_id,
            "role": self.role,
            "paper_id": self.paper_id,
            "scan_id": self.scan_id,
            "recipe": self.recipe.to_dict() if self.recipe else None,
            "calibration": self.calibration.to_dict(),
            "compatible": self.compatible,
            "max_exact_abs_residual": self.max_exact_abs_residual,
            "bands": [
                {
                    "band_index": b.band_index,
                    "band": b.band,
                    "observed": b.observed,
                    "predicted": b.predicted,
                    "residual": b.residual,
                    "saturated": b.saturated,
                    "compatible": b.compatible,
                    "rule": b.rule,
                }
                for b in self.bands
            ],
        }


def evaluate_bands(
    case: CaseData, record: Record, predicted: Sequence[float]
) -> Tuple[BandEvidence, ...]:
    """逐波段判定；饱和带使用删失不等式而非精确等式。"""
    cfg = case.config
    sat = set(record.saturated_bands)
    out: List[BandEvidence] = []
    for b, band_name in enumerate(cfg.bands):
        obs = float(record.reading[b])
        pred = float(predicted[b])
        if b in sat:
            # 只记录了饱和端：真实值应至少达到量程高限（容差内）。
            ok = pred + cfg.tolerance >= cfg.range_max
            out.append(
                BandEvidence(
                    band_index=b,
                    band=band_name,
                    observed=obs,
                    predicted=pred,
                    residual=pred - cfg.range_max,
                    saturated=True,
                    compatible=ok,
                    rule="censored_high: pred + tol >= range_max",
                )
            )
        else:
            bound = cfg.tolerance + cfg.relative_tolerance * abs(obs)
            residual = pred - obs
            ok = abs(residual) <= bound
            out.append(
                BandEvidence(
                    band_index=b,
                    band=band_name,
                    observed=obs,
                    predicted=pred,
                    residual=residual,
                    saturated=False,
                    compatible=ok,
                    rule=f"exact: |pred-obs| <= {bound:g}",
                )
            )
    return tuple(out)


def evaluate_record(
    case: CaseData, record: Record, recipe: Recipe, cal: Calibration
) -> RecordEvidence:
    """计算某记录在给定配方/校准下的逐波段证据。"""
    predicted = forward_reading(case, record.paper_id, recipe, cal)
    bands = evaluate_bands(case, record, predicted)
    return RecordEvidence(
        record_id=record.id,
        role=record.role,
        paper_id=record.paper_id,
        scan_id=record.scan_id,
        recipe=recipe,
        calibration=cal,
        bands=bands,
    )


def record_compatible(
    case: CaseData, record: Record, recipe: Recipe, cal: Calibration
) -> bool:
    return evaluate_record(case, record, recipe, cal).compatible

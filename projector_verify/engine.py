"""核心校验引擎：精确枚举所有能同时解释各段与标定片的 (周期 P, 亮拍数 k)。

算法（全部整数运算，无浮点、无随机、无外部依赖）：

对单个段 D 与候选周期 P：

1. 每行（遮挡行除外）映射到环上余数 ``r = t mod P``。
   若同一余数上出现互相矛盾的明暗观测，则 P 对该段不可能
   （周期波形在同一相位上的取值唯一）。
2. 每个余数标记为 亮 B / 暗 D / 未观测 U。
3. 相位用亮区循环窗口起点 ``s`` 表示：
   预测亮  iff  ``(r - s) mod P < k``。
4. 固定起点 s：
   - 覆盖全部亮余数所需最小拍数
     ``k_lo(s) = 1 + max_{b∈B} (b - s) mod P``（无亮观测时为 1）；
   - 不纳入任何暗余数的最大拍数
     ``k_hi(s) = min_{d∈D} (d - s) mod P``（无暗观测时为 P）。
   因此该起点可行的 k 恰为区间 ``[k_lo(s), k_hi(s)]``（再与拍数
   配置范围取交）。
5. 对所有 s 的区间做差分数组并集，得到该段在 P 下全部可行 k；
   对指定 k，可行相位就是满足 ``k_lo(s) ≤ k ≤ k_hi(s)`` 的全部 s。

跨段联合：``(P,k)`` 是全局候选  iff  它在每一个数据集（两段屏摄 +
标定片）中都可行；各段相位互相独立。默认 ``verify_case`` 只枚举
(P,k)；复核员点开候选时由 :func:`inspect_candidate` 按需计算并缓存
各段全部可行相位与逐行预测（``with_phases=True`` 可在枚举时一次性
带出相位）。

别名：所有被枚举到的候选在全部已判定行上都精确复现观测，因此它们
在“现有观测”层面两两不可区分；引擎按逐行观测指纹把候选分为等价组，
并在判定中明确报告歧义，绝不按最小残差挑选唯一设备。
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Sequence

from .model import BeatBounds, Case, PeriodRange, Segment

__all__ = [
    "Candidate",
    "PeriodAnalysis",
    "EquivalenceGroup",
    "Verdict",
    "VerificationReport",
    "RowPrediction",
    "SegmentView",
    "CandidateView",
    "predict_label",
    "row_predictions",
    "phase_mismatches",
    "best_phases",
    "analyze_period",
    "feasible_phases",
    "phase_runs",
    "bundle_observation_fingerprint",
    "verify_case",
    "observation_signature",
    "inspect_candidate",
    "CandidateLimitError",
]


class CandidateLimitError(RuntimeError):
    """候选数量超过调用方设置的安全上限。"""


# ---------------------------------------------------------------------------
# 纯函数预测
# ---------------------------------------------------------------------------


def predict_label(time_us: int, period: int, beats: int, phase: int) -> bool:
    """给定 (P, k, 亮区起点 phase=s) 预测某时刻是否为亮。"""
    if period < 1:
        raise ValueError(f"period 必须 ≥ 1，收到 {period}")
    if not (1 <= beats <= period):
        raise ValueError(f"beats 必须在 [1, period={period}] 内，收到 {beats}")
    phase = phase % period
    return (time_us % period - phase) % period < beats


@dataclass(frozen=True)
class RowPrediction:
    row_index: int
    time_us: int
    residue: int
    observed: bool
    predicted: bool
    occluded: bool
    match: bool | None  # 遮挡行不参与判定，故为 None

    def to_dict(self) -> dict[str, Any]:
        return {
            "row_index": self.row_index,
            "time_us": self.time_us,
            "residue": self.residue,
            "observed": "bright" if self.observed else "dark",
            "predicted": "bright" if self.predicted else "dark",
            "occluded": self.occluded,
            "match": self.match,
        }


def row_predictions(
    segment: Segment,
    period: int,
    beats: int,
    phase: int,
) -> list[RowPrediction]:
    """生成一个段在指定相位下的逐行预测（遮挡行也给出预测但 match=None）。"""
    result: list[RowPrediction] = []
    for index, row in enumerate(segment.rows):
        residue = row.time_us % period
        predicted = predict_label(row.time_us, period, beats, phase)
        if row.occluded:
            match: bool | None = None
        else:
            match = predicted == row.bright
        result.append(
            RowPrediction(
                row_index=index,
                time_us=row.time_us,
                residue=residue,
                observed=row.bright,
                predicted=predicted,
                occluded=row.occluded,
                match=match,
            )
        )
    return result


def phase_mismatches(
    segment: Segment, period: int, beats: int, phase: int
) -> int:
    """统计某相位下未遮挡行的预测不一致数（残差）。"""
    return sum(
        1
        for pred in row_predictions(segment, period, beats, phase)
        if pred.match is False
    )


def best_phases(
    segment: Segment, period: int, beats: int
) -> tuple[int, list[int]]:
    """枚举全部 P 个起点相位，返回 (最小残差, 取得最小残差的全部相位)。

    对精确可行的 (P,k)，最小残差为 0 且返回的相位恰为全部可行相位。
    """
    best: int | None = None
    winners: list[int] = []
    for phase in range(period):
        score = phase_mismatches(segment, period, beats, phase)
        if best is None or score < best:
            best = score
            winners = [phase]
        elif score == best:
            winners.append(phase)
    assert best is not None
    return best, winners


# ---------------------------------------------------------------------------
# 单段单周期分析
# ---------------------------------------------------------------------------


@dataclass
class PeriodAnalysis:
    """一个段在某个候选周期 P 下的完整相位-拍数结构。"""

    dataset: str
    period: int
    conflict_residues: tuple[int, ...] = ()
    bright_positions: tuple[int, ...] = ()
    dark_positions: tuple[int, ...] = ()
    # k_lo[s] / k_hi[s]：起点 s 的原始可行拍数区间端点（未套 beat 范围）
    k_lo: Sequence[int] = ()
    k_hi: Sequence[int] = ()
    feasible_ks: tuple[int, ...] = ()
    judged_rows: int = 0
    occluded_rows: int = 0

    @property
    def feasible(self) -> bool:
        return not self.conflict_residues and bool(self.feasible_ks)

    def to_dict(self) -> dict[str, Any]:
        return {
            "dataset": self.dataset,
            "period": self.period,
            "conflict_residues": list(self.conflict_residues),
            "bright_positions": list(self.bright_positions),
            "dark_positions": list(self.dark_positions),
            "feasible_ks": list(self.feasible_ks),
            "judged_rows": self.judged_rows,
            "occluded_rows": self.occluded_rows,
        }


def analyze_period(
    segment: Segment,
    period: int,
    beat_bounds: BeatBounds | None = None,
) -> PeriodAnalysis:
    """精确分析单个段在周期 ``period`` 下的全部可行 (k, 相位) 结构。"""
    if beat_bounds is None:
        beat_bounds = BeatBounds()
    if period < 1:
        raise ValueError(f"period 必须 ≥ 1，收到 {period}")

    p = period
    k_min, k_max = beat_bounds.clamp(p)

    # status[r]: 0=未观测, 1=亮, 2=暗
    status = bytearray(p)
    bright_pos: list[int] = []
    dark_pos: list[int] = []
    conflicts: list[int] = []
    judged = 0
    occluded = 0

    for row in segment.rows:
        if row.occluded:
            occluded += 1
            continue
        judged += 1
        residue = row.time_us % p
        if row.bright:
            if status[residue] == 2:
                if residue not in conflicts:
                    conflicts.append(residue)
            elif status[residue] == 0:
                status[residue] = 1
                bright_pos.append(residue)
        else:
            if status[residue] == 1:
                if residue not in conflicts:
                    conflicts.append(residue)
            elif status[residue] == 0:
                status[residue] = 2
                dark_pos.append(residue)

    if conflicts:
        return PeriodAnalysis(
            dataset=segment.name,
            period=p,
            conflict_residues=tuple(sorted(conflicts)),
            bright_positions=tuple(sorted(bright_pos)),
            dark_positions=tuple(sorted(dark_pos)),
            judged_rows=judged,
            occluded_rows=occluded,
        )

    bright_sorted = sorted(bright_pos)
    dark_sorted = sorted(dark_pos)
    n_b = len(bright_sorted)
    n_d = len(dark_sorted)

    # k_lo[s]：覆盖全部亮余数所需的最短窗口长度。
    # 最远的前向亮余数，等价于环上紧邻 s 左侧的那个亮余数（含回绕）。
    if n_b == 0:
        k_lo = [1] * p
    else:
        k_lo = [0] * p
        last_bright_overall = bright_sorted[-1]
        prev_strict: int | None = None  # 严格位于 s 之前的最近亮余数
        for s in range(p):
            pred = prev_strict if prev_strict is not None else last_bright_overall
            k_lo[s] = (pred - s) % p + 1
            if status[s] == 1:
                prev_strict = s

    # k_hi[s]：窗口向前遇到的第一个暗余数的距离（窗口长度不得超过它）。
    if n_d == 0:
        k_hi = [p] * p
    else:
        k_hi = [0] * p
        first_dark = dark_sorted[0]
        suffix_dist: int | None = None  # s 后缀 [s, P-1] 内最近暗余数距离
        for s in range(p - 1, -1, -1):
            if status[s] == 2:
                suffix_dist = 0
            elif suffix_dist is not None:
                suffix_dist += 1
            if suffix_dist is not None:
                k_hi[s] = suffix_dist
            else:
                # 后缀无暗余数：回绕到最小暗位置
                k_hi[s] = first_dark + p - s

    # 差分数组求所有起点区间的并集 => 该 P 下可行的 k 集合
    diff = [0] * (p + 2)
    for s in range(p):
        left = max(k_min, k_lo[s])
        right = min(k_max, k_hi[s])
        if left <= right:
            diff[left] += 1
            diff[right + 1] -= 1

    feasible_ks: list[int] = []
    coverage = 0
    for k in range(1, p + 1):
        coverage += diff[k]
        if coverage > 0 and k_min <= k <= k_max:
            feasible_ks.append(k)

    return PeriodAnalysis(
        dataset=segment.name,
        period=p,
        bright_positions=tuple(bright_sorted),
        dark_positions=tuple(dark_sorted),
        k_lo=k_lo,
        k_hi=k_hi,
        feasible_ks=tuple(feasible_ks),
        judged_rows=judged,
        occluded_rows=occluded,
    )


def feasible_phases(analysis: PeriodAnalysis, beats: int) -> list[int]:
    """给定分析结果与 k，返回该段全部可行亮区起点相位 s（升序）。"""
    if analysis.conflict_residues:
        return []
    p = analysis.period
    if not (1 <= beats <= p):
        raise ValueError(f"beats 必须在 [1, {p}] 内，收到 {beats}")
    return [
        s
        for s in range(p)
        if analysis.k_lo[s] <= beats <= analysis.k_hi[s]  # type: ignore[index]
    ]


def phase_runs(phases: Sequence[int]) -> list[list[int]]:
    """把升序相位列表压缩为连续区间 ``[[a,b], ...]``（单元素为 [x,x]）。"""
    runs: list[list[int]] = []
    for value in phases:
        if runs and value == runs[-1][1] + 1:
            runs[-1][1] = value
        else:
            runs.append([value, value])
    return runs


# ---------------------------------------------------------------------------
# 候选、等价组、报告
# ---------------------------------------------------------------------------


@dataclass
class Candidate:
    """一个能同时解释全部数据集的 (周期 P, 亮拍数 k) 候选。"""

    period: int
    beats: int
    residual: int = 0
    # 仅当 verify_case(with_phases=True) 时填充：数据集名 -> 全部可行相位
    phases: dict[str, list[int]] | None = None

    @property
    def candidate_id(self) -> str:
        return f"P{self.period}-K{self.beats}"

    def phase_count(self, dataset: str) -> int | None:
        if self.phases is None:
            return None
        return len(self.phases.get(dataset, ()))

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "candidate_id": self.candidate_id,
            "period_us": self.period,
            "bright_beats": self.beats,
            "residual": self.residual,
            "phase_convention": (
                "phase=s 为亮区在 r=t mod P 余数环上的起点；"
                "预测亮 iff (r-s) mod P < k；亮区可跨 0"
            ),
            "phase_inspection": (
                "调用 inspect_candidate(report, candidate_id) 或 CLI "
                "`inspect --candidate <id>` 查看各段全部可行相位与逐行预测"
            ),
        }
        if self.phases is not None:
            data["phases"] = {
                name: {
                    "feasible_phases": phases,
                    "phase_runs": phase_runs(phases),
                    "phase_count": len(phases),
                }
                for name, phases in self.phases.items()
            }
        return data


@dataclass
class EquivalenceGroup:
    """在全部现有已判定观测上预测完全相同的候选集合（别名类）。"""

    group_id: str
    candidate_ids: list[str]
    periods: list[int]
    beats: list[int]
    signature_hash: str
    note: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "group_id": self.group_id,
            "candidate_ids": self.candidate_ids,
            "periods_us": self.periods,
            "bright_beats": self.beats,
            "signature_sha256": self.signature_hash,
            "note": self.note,
        }


def _compact_int_list(values: Sequence[int], *, limit: int = 8) -> str:
    """把整数列表压缩成 ``a..b（共 n 个）`` 或前若干个枚举的短文本。"""
    values = sorted(set(values))
    if not values:
        return "[]"
    if len(values) <= limit:
        return "[" + ", ".join(str(v) for v in values) + "]"
    if values[-1] - values[0] + 1 == len(values):
        return f"{values[0]}..{values[-1]}（连续 {len(values)} 个）"
    head = ", ".join(str(v) for v in values[:limit])
    return f"[{head}, ... 共 {len(values)} 个]"


@dataclass
class Verdict:
    status: str  # explained_unique / explained_ambiguous / no_explanation
    same_device_possible: bool
    unique_period: int | None
    unique_beats: int | None
    alias_periods: list[int]
    group_ids: list[str]
    message: str
    policy: str = (
        "枚举全部零残差精确候选并按现有观测指纹分组；"
        "不以最小残差单独挑选周期或判定设备一致"
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "same_device_possible": self.same_device_possible,
            "unique_period_us": self.unique_period,
            "unique_bright_beats": self.unique_beats,
            "observationally_equivalent_periods_us": self.alias_periods,
            "equivalence_group_ids": self.group_ids,
            "message": self.message,
            "policy": self.policy,
        }


@dataclass
class VerificationReport:
    case_name: str
    period_range: PeriodRange
    beat_bounds: BeatBounds
    dataset_names: list[str]
    candidates: list[Candidate]
    equivalence_groups: list[EquivalenceGroup]
    verdict: Verdict
    periods_scanned: int
    periods_with_conflict: int
    periods_without_common_beats: int
    case: Case | None = None
    # 按需分析缓存：(数据集名, 周期) -> PeriodAnalysis（不参与序列化）
    analysis_cache: dict[tuple[str, int], PeriodAnalysis] = field(
        default_factory=dict, repr=False, compare=False
    )

    def candidate_by_id(self, candidate_id: str) -> Candidate:
        for cand in self.candidates:
            if cand.candidate_id == candidate_id:
                return cand
        known = ", ".join(c.candidate_id for c in self.candidates) or "(无候选)"
        raise KeyError(f"未知候选 {candidate_id!r}；现有候选: {known}")

    def analysis_for(self, segment: Segment, period: int) -> PeriodAnalysis:
        """获取（并缓存）某段在某周期下的分析结果，供复核视图复用。"""
        key = (segment.name, period)
        analysis = self.analysis_cache.get(key)
        if analysis is None:
            analysis = analyze_period(segment, period, self.beat_bounds)
            self.analysis_cache[key] = analysis
        return analysis

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": "projector-verify/1",
            "case_name": self.case_name,
            "period_range": [self.period_range.lo, self.period_range.hi],
            "beat_range": [
                self.beat_bounds.lo,
                None if self.beat_bounds.hi is None else self.beat_bounds.hi,
            ],
            "datasets": self.dataset_names,
            "periods_scanned": self.periods_scanned,
            "periods_with_conflict": self.periods_with_conflict,
            "periods_without_common_beats": self.periods_without_common_beats,
            "candidate_count": len(self.candidates),
            "candidates": [c.to_dict() for c in self.candidates],
            "equivalence_groups": [g.to_dict() for g in self.equivalence_groups],
            "verdict": self.verdict.to_dict(),
        }

    def to_json(self, *, indent: int | None = 2, ensure_ascii: bool = False) -> str:
        import json

        return json.dumps(
            self.to_dict(), ensure_ascii=ensure_ascii, indent=indent,
        )


def bundle_observation_fingerprint(case: Case) -> tuple[Any, ...]:
    """整个案件在全部未遮挡行上的 (段名, 行号, 观测明暗) 指纹。

    任何精确可行候选的逐行预测都必须等于该指纹，因此它是
    “不同周期在全部现有观测上相同”的判定基准。
    """
    fingerprint: list[Any] = []
    for segment in case.datasets():
        for index, row in enumerate(segment.rows):
            if row.occluded:
                continue
            fingerprint.append((segment.name, index, int(row.bright)))
    return tuple(fingerprint)


def _hash_signature(signature: Sequence[Any]) -> str:
    import json

    blob = json.dumps(list(signature), ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


def observation_signature(case: Case, candidate: Candidate) -> tuple[Any, ...]:
    """单个候选在规范可行相位（各段取最小可行起点）下的逐行预测指纹。

    供复核/测试直接比较两个候选在现有观测上的预测是否相同；
    候选必须是已验证可行的候选，否则抛 ``ValueError``。
    """
    parts: list[Any] = []
    for segment in case.datasets():
        analysis = analyze_period(segment, candidate.period, case.beat_bounds)
        phases = feasible_phases(analysis, candidate.beats)
        if not phases:
            raise ValueError(
                f"候选 {candidate.candidate_id} 对段 {segment.name!r} 不可行"
            )
        canonical_phase = min(phases)
        for pred in row_predictions(
            segment, candidate.period, candidate.beats, canonical_phase
        ):
            if pred.occluded:
                continue
            parts.append((segment.name, pred.row_index, int(pred.predicted)))
    return tuple(parts)


def verify_case(
    case: Case,
    *,
    max_candidates: int | None = None,
    with_phases: bool = False,
) -> VerificationReport:
    """枚举候选周期范围内全部能同时解释所有数据集的 (P, k)。

    参数
    ----
    case:
        案件（两段屏摄 + 标定片、周期范围、拍数范围）。
    max_candidates:
        可选的候选总数安全上限；超过则抛 ``CandidateLimitError``。
        默认 None 表示返回题面要求的“所有”候选。
    with_phases:
        若为 True，枚举时即为每个候选填充各段全部可行相位
        （候选极多时代价较大）；默认 False，相位由
        :func:`inspect_candidate` 在复核点开候选时按需计算。
    """
    datasets = case.datasets()
    dataset_names = [seg.name for seg in datasets]

    fingerprint = bundle_observation_fingerprint(case)
    if not fingerprint:
        raise ValueError(
            "案件没有任何未遮挡观测行，无法进行周期校验；"
            "请至少提供一条参与判定的行（遮挡行不计）"
        )
    fingerprint_hash = _hash_signature(fingerprint)

    candidates: list[Candidate] = []
    periods_scanned = 0
    periods_with_conflict = 0
    periods_without_common = 0

    for period in case.period_range.periods():
        periods_scanned += 1
        analyses = {
            seg.name: analyze_period(seg, period, case.beat_bounds)
            for seg in datasets
        }

        if any(a.conflict_residues for a in analyses.values()):
            periods_with_conflict += 1
            continue

        common_ks: set[int] | None = None
        for analysis in analyses.values():
            ks = set(analysis.feasible_ks)
            common_ks = ks if common_ks is None else common_ks & ks

        if not common_ks:
            periods_without_common += 1
            continue

        for beats in sorted(common_ks):
            phases: dict[str, list[int]] | None = None
            if with_phases:
                phases = {}
                for seg in datasets:
                    seg_phases = feasible_phases(analyses[seg.name], beats)
                    if not seg_phases:
                        phases = None
                        break
                    phases[seg.name] = seg_phases
                if phases is None:
                    continue
            candidates.append(
                Candidate(period=period, beats=beats, residual=0, phases=phases)
            )
            if max_candidates is not None and len(candidates) > max_candidates:
                raise CandidateLimitError(
                    f"候选数超过上限 {max_candidates}；请收窄周期/拍数范围，"
                    "或显式提高 max_candidates"
                )

    # ---- 等价分组：所有精确候选在现有已判定行上的指纹都等于观测指纹 ----
    groups_map: dict[str, list[Candidate]] = {fingerprint_hash: candidates}
    equivalence_groups: list[EquivalenceGroup] = []
    if candidates:
        members = candidates
        periods = sorted({c.period for c in members})
        beats = sorted({c.beats for c in members})
        if len(periods) > 1:
            note = (
                "组内包含多个不同周期，现有逐行观测无法区分这些周期（周期别名）；"
                "各候选残差均为 0，最小残差不能用于单选"
            )
        elif len(beats) > 1:
            note = "周期唯一，但不同亮拍数候选在现有观测上预测相同（拍数欠定）"
        else:
            note = "组内候选在全部现有观测上的逐行预测完全一致"
        equivalence_groups.append(
            EquivalenceGroup(
                group_id="G1",
                candidate_ids=[c.candidate_id for c in members],
                periods=periods,
                beats=beats,
                signature_hash=fingerprint_hash,
                note=note,
            )
        )

    # ---- 判定结论 ----
    all_periods = sorted({c.period for c in candidates})
    all_beats = sorted({c.beats for c in candidates})
    group_ids = [g.group_id for g in equivalence_groups]

    if not candidates:
        verdict = Verdict(
            status="no_explanation",
            same_device_possible=False,
            unique_period=None,
            unique_beats=None,
            alias_periods=[],
            group_ids=[],
            message=(
                f"在周期范围 [{case.period_range.lo}, {case.period_range.hi}] µs "
                f"与拍数范围 {case.beat_bounds.lo}.."
                f"{case.beat_bounds.hi if case.beat_bounds.hi is not None else 'P'} "
                "内，不存在能同时精确解释两段屏摄与标定片（遮挡行已剔除）的 "
                "(周期, 亮拍数)；现有观测不支持三者为同一台定频投影机。"
            ),
        )
    elif len(candidates) == 1 and len(all_periods) == 1 and len(all_beats) == 1:
        only = candidates[0]
        verdict = Verdict(
            status="explained_unique",
            same_device_possible=True,
            unique_period=only.period,
            unique_beats=only.beats,
            alias_periods=[only.period],
            group_ids=group_ids,
            message=(
                f"存在唯一联合解释：P={only.period} µs、亮 {only.beats} 拍，"
                f"且各段均有可行起相（用 inspect 查看候选 {only.candidate_id}）。"
                "两段屏摄与标定片可由同一台定频投影机的同一周期/亮拍模型解释；"
                "相位为各段独立未知量，不影响一致性。"
            ),
        )
    else:
        verdict = Verdict(
            status="explained_ambiguous",
            same_device_possible=True,
            unique_period=(all_periods[0] if len(all_periods) == 1 else None),
            unique_beats=(all_beats[0] if len(all_beats) == 1 else None),
            alias_periods=all_periods,
            group_ids=group_ids,
            message=(
                f"共有 {len(candidates)} 个 (周期, 亮拍数) 候选能同时解释全部数据集，"
                f"涉及周期 {_compact_int_list(all_periods)} µs、"
                f"亮拍数 {_compact_int_list(all_beats)}。"
                "这些候选在全部现有已判定行上的逐行预测相同（见等价组 G1；"
                "完整清单见 JSON 报告），属于当前采样下不可区分的别名/欠定候选；"
                "因此只能判定“可能录到同一台定频投影机”，"
                "不能仅凭最小残差（所有候选残差均为 0）选定唯一周期或确认设备一致。"
                "如需收敛周期，应增加更密/跨更多周期的逐行采样或更长观测。"
            ),
        )

    return VerificationReport(
        case_name=case.name,
        period_range=case.period_range,
        beat_bounds=case.beat_bounds,
        dataset_names=dataset_names,
        candidates=candidates,
        equivalence_groups=equivalence_groups,
        verdict=verdict,
        periods_scanned=periods_scanned,
        periods_with_conflict=periods_with_conflict,
        periods_without_common_beats=periods_without_common,
        case=case,
    )


# ---------------------------------------------------------------------------
# 复核员点开候选：各段可行相位 + 逐行预测
# ---------------------------------------------------------------------------


@dataclass
class SegmentView:
    name: str
    role: str
    feasible_phases: list[int]
    phase_runs: list[list[int]]
    selected_phase: int
    rows: list[RowPrediction]

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "role": self.role,
            "feasible_phases": self.feasible_phases,
            "phase_runs": self.phase_runs,
            "selected_phase": self.selected_phase,
            "phase_formula": "bright iff (time_us mod P - phase) mod P < beats",
            "rows": [r.to_dict() for r in self.rows],
        }


@dataclass
class CandidateView:
    candidate: Candidate
    segments: list[SegmentView]

    def to_dict(self) -> dict[str, Any]:
        return {
            "candidate": self.candidate.to_dict(),
            "segments": [s.to_dict() for s in self.segments],
        }


def inspect_candidate(
    report: VerificationReport,
    candidate_id: str,
    selected_phases: dict[str, int] | None = None,
) -> CandidateView:
    """打开一个候选，返回各段全部可行相位与（指定相位下的）逐行预测。

    ``selected_phases`` 可按段名指定复核员选中的相位；缺省取最小可行
    相位。指定的相位必须属于该候选在该段的可行相位集合。
    """
    if report.case is None:
        raise ValueError("报告未携带 Case，无法生成逐行预测；请直接用 verify_case 的报告")
    candidate = report.candidate_by_id(candidate_id)
    selected_phases = selected_phases or {}
    views: list[SegmentView] = []

    for segment in report.case.datasets():
        analysis = report.analysis_for(segment, candidate.period)
        feasible = feasible_phases(analysis, candidate.beats)
        if not feasible:
            raise ValueError(
                f"候选 {candidate_id} 对段 {segment.name!r} 无可行相位，"
                "报告与分析缓存不一致"
            )
        if segment.name in selected_phases:
            chosen = int(selected_phases[segment.name])
            if chosen not in feasible:
                raise ValueError(
                    f"段 {segment.name!r} 的相位 {chosen} 不在候选 "
                    f"{candidate_id} 的可行相位集合 {phase_runs(feasible)} 中"
                )
        else:
            chosen = min(feasible)
        preds = row_predictions(segment, candidate.period, candidate.beats, chosen)
        views.append(
            SegmentView(
                name=segment.name,
                role=segment.role,
                feasible_phases=list(feasible),
                phase_runs=phase_runs(feasible),
                selected_phase=chosen,
                rows=preds,
            )
        )
    return CandidateView(candidate=candidate, segments=views)

"""设备归属核验引擎。

搜索空间是题面给定的有限离散候选与一个连续初相位：

* 设备 ``DeviceSpec``（滚筒周长 ``C``、固定痕迹相位 ``φ_m``、声明的进纸
  方向集合、相邻走纸距离候选 ``d``）；
* 方向 ``s ∈ 设备声明方向``；
* 间隔 ``d ∈ 设备.feed_spacings``；
* 两叠之间的页步定位 ``G``（默认严格首尾相接 ``G = len(A)``；也可显式
  给出 ``gap_candidates`` 以搜索缺页/叠间未知页数）；
* 初相位 ``θ``：由“每条观测 × 每个设备痕迹相位”的反推投票生成候选，
  再经全局分配评分与圆周均值精修。

所有页面在同一 ``(device, s, d, θ)`` 下按其连续页序号 ``k`` 预测，漏记/
多记次数在两叠全部页面上合计，并与作业级预算比较。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Sequence

from .geometry import (
    circular_distance,
    circular_mean,
    implied_phase,
    mod_circle,
    predict_positions,
)
from .matching import match_observations
from .model import MATCH_EPS, DeviceSpec, PageObservation, Stack

#: 报告中保留的全局候选数量上限（按排序键）。
DEFAULT_TOP_K = 20
#: 每个 (设备, 方向, 间隔, 定位) 组合中对多少个原始相位候选做精修。
REFINE_TOP_K = 5
REFINE_ITERS = 3
#: 相位投票数不超过该阈值时，对全部投票逐一评估（小规模下的穷举保证）。
EXHAUSTIVE_VOTE_LIMIT = 64
#: 大规模投票时，最多评估多少个圆周聚类代表（每簇含均值与 medoid 两个 θ）。
MAX_CLUSTER_CANDIDATES = 24


# --------------------------------------------------------------------------- #
# 结果数据结构
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class Hypothesis:
    """一个可复算的共同作业假设。"""

    device_id: str
    direction: int
    spacing: float
    phase: float
    gap: int | None = None

    def recompute(
        self,
        device: DeviceSpec,
        page_index: int,
        interval: tuple[float, float],
    ) -> list:
        """用本假设参数重新计算某页窗口内的全部预测痕迹。"""
        if device.device_id != self.device_id:
            raise ValueError(
                f"假设属于设备 {self.device_id!r}，却传入设备 {device.device_id!r}"
            )
        return predict_positions(
            circumference=device.drum_circumference,
            mark_phases=device.mark_positions,
            direction=self.direction,
            spacing=self.spacing,
            phase=self.phase,
            page_index=page_index,
            interval=interval,
        )

    def to_dict(self) -> dict:
        return {
            "device_id": self.device_id,
            "feed_direction": self.direction,
            "feed_direction_text": "同向(+1)" if self.direction == 1 else "反向(-1)",
            "spacing": self.spacing,
            "initial_phase": self.phase,
            "gap_page_steps": self.gap,
        }


@dataclass(frozen=True)
class MatchRecord:
    observed_index: int
    predicted_index: int
    observed_position: float
    predicted_position: float
    phase: float
    revolution: int
    residual: float
    tolerance: float

    def to_dict(self) -> dict:
        return {
            "observed_index": self.observed_index,
            "observed_position": self.observed_position,
            "predicted_index": self.predicted_index,
            "predicted_position": self.predicted_position,
            "device_phase": self.phase,
            "revolution": self.revolution,
            "residual": self.residual,
            "tolerance": self.tolerance,
        }


@dataclass
class PageReport:
    """单页的可复算匹配明细。"""

    page_id: str
    stack_id: str | None
    job_index: int
    interval: tuple[float, float]
    predicted: list[dict]
    matches: list[MatchRecord]
    missing_positions: list[float]
    extra_observations: list[dict]

    @property
    def predicted_count(self) -> int:
        return len(self.predicted)

    @property
    def matched_count(self) -> int:
        return len(self.matches)

    @property
    def missing_count(self) -> int:
        return len(self.missing_positions)

    @property
    def extra_count(self) -> int:
        return len(self.extra_observations)

    def to_dict(self) -> dict:
        return {
            "page_id": self.page_id,
            "stack_id": self.stack_id,
            "job_index": self.job_index,
            "interval": list(self.interval),
            "predicted_marks": self.predicted,
            "matches": [m.to_dict() for m in self.matches],
            "missing_predicted_positions": self.missing_positions,
            "extra_observations": self.extra_observations,
            "counts": {
                "predicted": self.predicted_count,
                "matched": self.matched_count,
                "missing": self.missing_count,
                "extra": self.extra_count,
            },
        }


@dataclass
class CandidateReport:
    """一个完整假设（含最优初相位）下两叠全部页面的评分与明细。"""

    hypothesis: Hypothesis
    pages: list[PageReport]
    matched_count: int
    missing_count: int
    extra_count: int
    max_residual: float

    @property
    def discrepancy(self) -> int:
        """作业合计差异次数 = 漏记 + 多记。"""
        return self.missing_count + self.extra_count

    def meets_budget(self, max_missing: int, max_extra: int) -> bool:
        return self.missing_count <= max_missing and self.extra_count <= max_extra

    def rank_key(self) -> tuple:
        h = self.hypothesis
        return (
            self.discrepancy,
            self.missing_count,
            self.extra_count,
            round(self.max_residual, 12),
            h.device_id,
            h.direction,
            h.spacing,
            h.gap if h.gap is not None else 0,
            round(h.phase, 12),
        )

    def to_dict(self) -> dict:
        return {
            "hypothesis": self.hypothesis.to_dict(),
            "totals": {
                "matched": self.matched_count,
                "missing": self.missing_count,
                "extra": self.extra_count,
                "discrepancy": self.discrepancy,
                "max_residual": self.max_residual,
            },
            "pages": [p.to_dict() for p in self.pages],
        }


@dataclass
class DeviceExclusion:
    """单个设备在共同归属核验中的最佳证据与排除理由。"""

    device_id: str
    combinations_tried: int
    best: CandidateReport | None
    reasons: list[str]

    def to_dict(self) -> dict:
        return {
            "device_id": self.device_id,
            "combinations_tried": self.combinations_tried,
            "best_candidate": self.best.to_dict() if self.best else None,
            "exclusion_reasons": self.reasons,
        }


@dataclass
class VerificationResult:
    """两叠纸共同作业核验的最终结论。"""

    accepted: bool
    conclusion: str
    best: CandidateReport | None
    ranked: list[CandidateReport] = field(default_factory=list)
    device_evidence: list[DeviceExclusion] = field(default_factory=list)
    stack_a_ranked: list[CandidateReport] = field(default_factory=list)
    stack_b_ranked: list[CandidateReport] = field(default_factory=list)
    budgets: dict = field(default_factory=dict)
    search_info: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "accepted": self.accepted,
            "conclusion": self.conclusion,
            "budgets": self.budgets,
            "search_info": self.search_info,
            "best": self.best.to_dict() if self.best else None,
            "top_candidates": [c.to_dict() for c in self.ranked],
            "device_evidence": [e.to_dict() for e in self.device_evidence],
            "stack_a_top": [c.to_dict() for c in self.stack_a_ranked[:5]],
            "stack_b_top": [c.to_dict() for c in self.stack_b_ranked[:5]],
        }

    def report_text(self) -> str:
        return render_report(self)


# --------------------------------------------------------------------------- #
# 单假设评估
# --------------------------------------------------------------------------- #

#: 规范化后的索引页：(栈标识, 页观测, 连续页序号 k)。
IndexedPage = tuple[str | None, PageObservation, int]


def _normalize_indexed(
    indexed_pages: Sequence[PageObservation | tuple] | Sequence[tuple],
) -> list[IndexedPage]:
    normalized: list[IndexedPage] = []
    for item in indexed_pages:
        if isinstance(item, PageObservation):
            normalized.append((None, item, item.job_index if item.job_index is not None else 0))
        elif isinstance(item, tuple) and len(item) == 2:
            page, k = item
            if not isinstance(page, PageObservation):
                raise TypeError("(PageObservation, k) 中的第一项必须是 PageObservation")
            normalized.append((None, page, int(k)))
        elif isinstance(item, tuple) and len(item) == 3:
            stack_id, page, k = item
            if not isinstance(page, PageObservation):
                raise TypeError("(stack_id, PageObservation, k) 中的第二项必须是 PageObservation")
            normalized.append((stack_id, page, int(k)))
        else:
            raise TypeError(
                "indexed_pages 元素必须是 PageObservation、(page, k) 或 (stack_id, page, k)"
            )
    if not normalized:
        raise ValueError("至少需要一页观测")
    return normalized


def evaluate_hypothesis(
    indexed_pages: Sequence[IndexedPage],
    device: DeviceSpec,
    direction: int,
    spacing: float,
    phase: float,
    gap: int | None = None,
) -> CandidateReport:
    """在给定假设参数下评估全部页面，返回逐页匹配明细与合计计数。"""
    theta = mod_circle(float(phase), device.drum_circumference)
    hypothesis = Hypothesis(
        device_id=device.device_id,
        direction=int(direction),
        spacing=float(spacing),
        phase=theta,
        gap=gap,
    )
    page_reports: list[PageReport] = []
    total_matched = 0
    total_missing = 0
    total_extra = 0
    max_residual = 0.0

    for stack_id, page, k in indexed_pages:
        preds = predict_positions(
            circumference=device.drum_circumference,
            mark_phases=device.mark_positions,
            direction=direction,
            spacing=spacing,
            phase=theta,
            page_index=k,
            interval=page.interval,
        )
        pairs = match_observations(page.marks, preds)
        matched_obs = {p.obs_index for p in pairs}
        matched_pred = {p.pred_index for p in pairs}

        records: list[MatchRecord] = []
        for p in pairs:
            obs = page.marks[p.obs_index]
            pred = preds[p.pred_index]
            records.append(
                MatchRecord(
                    observed_index=p.obs_index,
                    predicted_index=p.pred_index,
                    observed_position=obs.position,
                    predicted_position=pred.position,
                    phase=pred.phase,
                    revolution=pred.revolution,
                    residual=p.distance,
                    tolerance=p.tolerance,
                )
            )
            if p.distance > max_residual:
                max_residual = p.distance
        records.sort(key=lambda r: (r.observed_index, r.predicted_index))

        missing_positions = [
            preds[j].position for j in range(len(preds)) if j not in matched_pred
        ]
        extra_observations = [
            {
                "index": i,
                "position": m.position,
                "error": m.error,
                "label": m.label,
            }
            for i, m in enumerate(page.marks)
            if i not in matched_obs
        ]

        page_reports.append(
            PageReport(
                page_id=page.page_id,
                stack_id=stack_id,
                job_index=k,
                interval=page.interval,
                predicted=[p.to_dict() for p in preds],
                matches=records,
                missing_positions=missing_positions,
                extra_observations=extra_observations,
            )
        )
        total_matched += len(records)
        total_missing += len(missing_positions)
        total_extra += len(extra_observations)

    return CandidateReport(
        hypothesis=hypothesis,
        pages=page_reports,
        matched_count=total_matched,
        missing_count=total_missing,
        extra_count=total_extra,
        max_residual=max_residual,
    )


def _phase_vote_records(
    indexed_pages: Sequence[IndexedPage], device: DeviceSpec, direction: int, spacing: float
) -> list[tuple[float, float]]:
    """生成 ``(θ 投票值, 该观测误差半径)`` 记录。

    每条观测痕迹与设备每个固定相位配对，反推一个初相位投票；投票携带的
    误差半径用于大规模投票时的圆周聚类半径。
    """
    records: list[tuple[float, float]] = []
    c = device.drum_circumference
    for _stack_id, page, k in indexed_pages:
        kd = k * spacing
        for mark in page.marks:
            for phi in device.mark_positions:
                vote = implied_phase(mark.position, k, direction, spacing, phi, c)
                records.append((vote, mark.error))
    return records


def _cluster_theta_candidates(
    records: Sequence[tuple[float, float]], period: float, max_clusters: int
) -> list[float]:
    """对大规模相位投票做确定性圆周 leader 聚类，返回待评估的 θ 候选。

    真实假设下，所有“真实观测×其真实设备相位”的投票都落在真 θ 附近
    （距离不超过该观测误差），因此会形成最大的共识簇；错误配对投票形成
    其余簇。每个保留簇给出圆周均值与距均值最近的 medoid 两个候选。
    """
    max_err = max((e for _v, e in records), default=0.0)
    radius = max_err + MATCH_EPS
    order = sorted(range(len(records)), key=lambda i: records[i][0])

    clusters: list[list[int]] = []
    centers: list[float] = []
    for idx in order:
        v = records[idx][0]
        best_ci = -1
        best_d = float("inf")
        for ci, center in enumerate(centers):
            d = circular_distance(v, center, period)
            if d < best_d:
                best_d = d
                best_ci = ci
        if best_ci >= 0 and best_d <= radius:
            clusters[best_ci].append(idx)
            centers[best_ci] = circular_mean(
                [records[i][0] for i in clusters[best_ci]], period
            ) or centers[best_ci]
        else:
            clusters.append([idx])
            centers.append(v)

    # 共识越大越优先；同规模按簇内最小角度保证确定性。
    ranked = sorted(
        enumerate(clusters),
        key=lambda item: (
            -len(item[1]),
            min(records[i][0] for i in item[1]),
        ),
    )
    thetas: list[float] = []
    seen: set[float] = set()

    def _add(t: float) -> None:
        t = mod_circle(t, period)
        if all(circular_distance(t, s, period) > 1e-8 for s in seen):
            seen.add(t)
            thetas.append(t)

    for _ci, members in ranked[:max_clusters]:
        mean = circular_mean([records[i][0] for i in members], period)
        if mean is not None:
            _add(mean)
        medoid = min(members, key=lambda i: circular_distance(records[i][0], mean or 0.0, period))
        _add(records[medoid][0])
    return thetas


def _refine_candidate(
    base: CandidateReport,
    indexed_pages: Sequence[IndexedPage],
    device: DeviceSpec,
    direction: int,
    spacing: float,
    gap: int | None,
    best: CandidateReport,
) -> CandidateReport:
    """用当前匹配对的反推相位做圆周均值精修，迭代重匹配；保留全局最佳。"""
    current = base
    champion = best
    c = device.drum_circumference
    for _ in range(REFINE_ITERS):
        votes: list[float] = []
        for pr in current.pages:
            for mr in pr.matches:
                votes.append(
                    implied_phase(
                        mr.observed_position,
                        pr.job_index,
                        direction,
                        spacing,
                        mr.phase,
                        c,
                    )
                )
        theta_new = circular_mean(votes, c)
        if theta_new is None:
            break
        theta_old = current.hypothesis.phase
        if circular_distance(theta_new, theta_old, c) < 1e-12:
            break
        refined = evaluate_hypothesis(indexed_pages, device, direction, spacing, theta_new, gap)
        if refined.rank_key() < champion.rank_key():
            champion = refined
        if refined.rank_key() < current.rank_key():
            current = refined
        else:
            break
    return champion


def _best_for_combo(
    indexed_pages: Sequence[IndexedPage],
    device: DeviceSpec,
    direction: int,
    spacing: float,
    gap: int | None,
    refine: bool,
) -> CandidateReport:
    """对单个 (设备, 方向, 间隔, 定位) 组合求最佳初相位与评分。"""
    records = _phase_vote_records(indexed_pages, device, direction, spacing)
    if not records:
        # 所有页都没有观测痕迹：无法反推相位，固定 θ=0 给出纯计数评估
        # （在零预算核验下必然被排除，但库不应崩溃）。
        return evaluate_hypothesis(indexed_pages, device, direction, spacing, 0.0, gap)

    vote_values = [v for v, _e in records]
    if len(vote_values) <= EXHAUSTIVE_VOTE_LIMIT:
        # 小规模：每个“观测×设备相位”配对反推出的 θ 都逐一评估。真实假设的
        # θ 必在其中（无噪声时真实配对投票恰为 θ，有误差时相差不超过误差）。
        candidate_thetas = sorted(set(vote_values))
    else:
        # 大规模：圆周聚类后只评估高共识簇代表，再由精修迭代收敛。
        candidate_thetas = _cluster_theta_candidates(
            records, device.drum_circumference, MAX_CLUSTER_CANDIDATES
        )

    raw_candidates: list[CandidateReport] = []
    best: CandidateReport | None = None
    for theta in candidate_thetas:
        cand = evaluate_hypothesis(indexed_pages, device, direction, spacing, theta, gap)
        raw_candidates.append(cand)
        if best is None or cand.rank_key() < best.rank_key():
            best = cand
    assert best is not None  # 候选非空则至少评估了一个

    if refine:
        raw_candidates.sort(key=lambda c: c.rank_key())
        for base in raw_candidates[:REFINE_TOP_K]:
            best = _refine_candidate(
                base, indexed_pages, device, direction, spacing, gap, best
            )
    return best


def _validate_devices(devices: Sequence[DeviceSpec]) -> list[DeviceSpec]:
    devs = list(devices)
    if not devs:
        raise ValueError("devices 至少需要一台演练设备")
    ids = [d.device_id for d in devs]
    if len(set(ids)) != len(ids):
        raise ValueError(f"设备 device_id 重复: {ids}")
    return devs


def search_candidates(
    indexed_pages: Sequence,
    devices: Sequence[DeviceSpec],
    *,
    refine: bool = True,
) -> list[CandidateReport]:
    """在给定带页序号的页面序列上枚举全部设备/方向/间隔组合。

    Returns:
        按评分排序的候选报告列表，每个 ``(设备, 方向, 间隔)`` 组合保留
        最佳初相位对应的一份报告。
    """
    indexed = _normalize_indexed(indexed_pages)
    devs = _validate_devices(devices)
    results: list[CandidateReport] = []
    for dev in devs:
        for direction in dev.allowed_directions:
            for spacing in dev.feed_spacings:
                results.append(
                    _best_for_combo(
                        indexed, dev, direction, spacing, gap=None, refine=refine
                    )
                )
    results.sort(key=lambda c: c.rank_key())
    return results


def analyze_pages(
    indexed_pages: Sequence,
    devices: Sequence[DeviceSpec],
    *,
    refine: bool = True,
) -> list[CandidateReport]:
    """底层入口：对任意已编号页面序列做归属分析。

    ``indexed_pages`` 元素可以是：

    * ``PageObservation``（页内 ``job_index`` 或默认 0）；
    * ``(PageObservation, job_index)``；
    * ``(stack_id, PageObservation, job_index)``。
    """
    return search_candidates(indexed_pages, devices, refine=refine)


def analyze_stack(
    stack: Stack,
    devices: Sequence[DeviceSpec],
    *,
    refine: bool = True,
) -> list[CandidateReport]:
    """对单独一叠纸做设备归属分析（栈内按页序连续编号，栈原点 k=0）。

    单张/单叠纸往往有多个设备同时匹配；返回按差异排序的全部组合，
    供与两叠联合核验的结果对照。
    """
    indexed: list[IndexedPage] = []
    for i, page in enumerate(stack.pages):
        k = page.job_index if page.job_index is not None else i
        indexed.append((stack.stack_id, page, int(k)))
    return search_candidates(indexed, devices, refine=refine)


# --------------------------------------------------------------------------- #
# 两叠联合核验
# --------------------------------------------------------------------------- #


def _resolve_two_stack_indexes(
    stack_a: Stack,
    stack_b: Stack,
    gap_candidates: Sequence[int] | None,
) -> list[tuple[int | None, list[IndexedPage]]]:
    """生成 (G, 索引页列表) 候选。

    编号规则（README 与模块文档同步说明）：

    * A 叠第 i 页：``k = page.job_index``（若显式给出）否则 ``i``；
    * B 叠第 j 页：``k = page.job_index``（若显式给出）否则 ``G + j``；
    * ``gap_candidates is None`` 且 B 未显式编号时，``G = len(A)``，
      即严格按“A 叠各页之后紧接 B 叠各页”的给定分页顺序首尾相接，
      不在分页处另选相位；
    * 显式给出 ``gap_candidates`` 时逐个搜索叠间页步 ``G``（用于缺页
      数量未知的情形）；若 B 所有页都带显式 ``job_index``，则 G 不影响
      编号，只评估一次。
    """
    b_all_explicit = all(p.job_index is not None for p in stack_b.pages)

    if gap_candidates is not None:
        gaps: list[int | None] = sorted({int(g) for g in gap_candidates})
        if any(g is None for g in gaps):  # 类型上不会发生，防御
            raise ValueError("gap_candidates 必须是整数")
        if b_all_explicit:
            gaps = [None]
    elif b_all_explicit:
        gaps = [None]
    else:
        gaps = [len(stack_a.pages)]

    plans: list[tuple[int | None, list[IndexedPage]]] = []
    for g in gaps:
        indexed: list[IndexedPage] = []
        for i, page in enumerate(stack_a.pages):
            k = page.job_index if page.job_index is not None else i
            indexed.append((stack_a.stack_id, page, int(k)))
        for j, page in enumerate(stack_b.pages):
            if page.job_index is not None:
                k = page.job_index
            else:
                if g is None:
                    raise RuntimeError("内部错误：B 叠存在未显式编号页但 G=None")
                k = g + j
            indexed.append((stack_b.stack_id, page, int(k)))
        plans.append((g, indexed))
    return plans


def _exclusion_reasons(
    device: DeviceSpec,
    best: CandidateReport | None,
    max_missing: int,
    max_extra: int,
) -> list[str]:
    if best is None:
        return [f"设备 {device.device_id} 没有可评估的方向/间隔候选"]
    h = best.hypothesis
    loc = (
        f"方向 s={h.direction:+d}、相邻走纸距离 d={h.spacing:g} mm、"
        f"初相位 θ={h.phase:.4f}/{device.drum_circumference:g} mm"
    )
    if h.gap is not None:
        loc += f"、叠间页步 G={h.gap}"
    reasons: list[str] = []
    if best.missing_count > max_missing:
        reasons.append(
            f"最佳对齐假设（{loc}）在观测窗内仍有 {best.missing_count} 个预测痕迹"
            f"未被记录，超过整个作业合计漏记预算 {max_missing}"
        )
    if best.extra_count > max_extra:
        reasons.append(
            f"该假设仍有 {best.extra_count} 条观测痕迹找不到预测对应，"
            f"超过整个作业合计多记预算 {max_extra}"
        )
    if not reasons:
        reasons.append(
            f"最佳假设（{loc}）满足预算但未在全局排序中成为结论候选，请检查预算设置"
        )
    reasons.append(
        f"合计证据：匹配 {best.matched_count} 条，漏记 {best.missing_count}，"
        f"多记 {best.extra_count}，最大残差 {best.max_residual:.4f} mm"
        f"（差异合计 {best.discrepancy}）"
    )
    return reasons


def verify_common_job(
    stack_a: Stack,
    stack_b: Stack,
    devices: Sequence[DeviceSpec],
    *,
    max_missing: int = 0,
    max_extra: int = 0,
    gap_candidates: Sequence[int] | None = None,
    refine: bool = True,
    top_k: int = DEFAULT_TOP_K,
) -> VerificationResult:
    """检验指定两叠纸能否来自同一连续作业。

    参数:
        stack_a, stack_b: 指定的两叠纸（顺序即 A 在前；默认按 A→B 首尾
            相接的连续分页轴编号）。
        devices: 各台演练设备规格。
        max_missing: 整个作业（两叠合计）允许的窗内漏记次数。
        max_extra: 整个作业（两叠合计）允许的窗内多记次数。
        gap_candidates: 两叠首页之间页步 ``G`` 的有限候选；``None`` 表示
            严格使用 ``G=len(A)`` 的首尾相接默认分页。已知缺页时也可直接
            在页上设置 ``PageObservation.job_index``。
        refine: 是否对初相位做圆周均值精修（默认开启，确定性迭代）。
        top_k: 结果中保留的全局候选数量。

    返回:
        :class:`VerificationResult`。``accepted=True`` 时 ``best`` 给出
        可复算的设备/方向/间隔/初相位（以及搜索使用的 G）；否则
        ``device_evidence`` 逐设备列出共同归属被排除的证据。
    """
    if not isinstance(stack_a, Stack) or not isinstance(stack_b, Stack):
        raise TypeError("stack_a 与 stack_b 必须是 Stack 实例")
    if isinstance(max_missing, bool) or not isinstance(max_missing, int) or max_missing < 0:
        raise ValueError("max_missing 必须是非负整数")
    if isinstance(max_extra, bool) or not isinstance(max_extra, int) or max_extra < 0:
        raise ValueError("max_extra 必须是非负整数")
    devs = _validate_devices(devices)

    plans = _resolve_two_stack_indexes(stack_a, stack_b, gap_candidates)

    all_candidates: list[CandidateReport] = []
    combos_total = 0
    for gap, indexed in plans:
        for dev in devs:
            for direction in dev.allowed_directions:
                for spacing in dev.feed_spacings:
                    cand = _best_for_combo(
                        indexed, dev, direction, spacing, gap=gap, refine=refine
                    )
                    all_candidates.append(cand)
                    combos_total += 1

    all_candidates.sort(key=lambda c: c.rank_key())
    ranked = all_candidates[: max(1, top_k)]
    best = all_candidates[0] if all_candidates else None
    accepted = bool(
        best is not None and best.meets_budget(max_missing, max_extra)
    )

    # 逐设备最佳证据（all_candidates 已按全局键排序，过滤后首项即设备最佳）。
    device_evidence: list[DeviceExclusion] = []
    for dev in devs:
        dev_cands = [c for c in all_candidates if c.hypothesis.device_id == dev.device_id]
        dev_best = dev_cands[0] if dev_cands else None
        device_evidence.append(
            DeviceExclusion(
                device_id=dev.device_id,
                combinations_tried=len(dev_cands),
                best=dev_best,
                reasons=_exclusion_reasons(dev, dev_best, max_missing, max_extra)
                if not accepted
                else [
                    f"该设备最佳假设差异合计 {dev_best.discrepancy}（漏 {dev_best.missing_count}/"
                    f"多 {dev_best.extra_count}），最大残差 {dev_best.max_residual:.4f} mm"
                ],
            )
        )

    # 分别对两叠做单叠归属分析，回应“单看一叠/一张可匹配多台设备”的歧义面。
    # 这些结果仅用于报告中的歧义对照与 to_dict 附栏，不需要相位精修迭代，
    # 以避免在大规模证据上重复支付精修成本；主联合核验已使用 refine 设置。
    stack_a_ranked = analyze_stack(stack_a, devs, refine=False)
    stack_b_ranked = analyze_stack(stack_b, devs, refine=False)

    if accepted and best is not None:
        h = best.hypothesis
        conclusion = (
            f"两叠纸可以来自同一连续作业：设备 {h.device_id}，进纸方向 "
            f"{'同向 +1' if h.direction == 1 else '反向 -1'}，相邻走纸距离 "
            f"d={h.spacing:g} mm，初相位 θ={h.phase:.6f} mm（滚筒周长 "
            f"{next(d.drum_circumference for d in devs if d.device_id == h.device_id):g} mm）"
            + (f"，叠间页步 G={h.gap}" if h.gap is not None else "")
            + f"。两叠合计匹配 {best.matched_count} 条、漏记 {best.missing_count}、"
            f"多记 {best.extra_count}（预算 漏≤{max_missing}、多≤{max_extra}）。"
        )
    else:
        conclusion = (
            f"共同归属被排除：在 {len(devs)} 台设备、{combos_total} 个"
            f"（设备×方向×间隔×叠间定位）组合上，最佳假设仍有合计差异 "
            f"{best.discrepancy if best else '无候选'} 次，超过作业合计预算"
            f"（漏≤{max_missing}、多≤{max_extra}）；详见逐设备证据。"
        )

    return VerificationResult(
        accepted=accepted,
        conclusion=conclusion,
        best=best,
        ranked=ranked,
        device_evidence=device_evidence,
        stack_a_ranked=stack_a_ranked[:top_k],
        stack_b_ranked=stack_b_ranked[:top_k],
        budgets={"max_missing": max_missing, "max_extra": max_extra},
        search_info={
            "devices": len(devs),
            "gap_candidates_used": [g for g, _ in plans],
            "combinations_evaluated": combos_total,
            "pages_total": len(stack_a.pages) + len(stack_b.pages),
            "marks_total": sum(len(p.marks) for s in (stack_a, stack_b) for p in s.pages),
            "refine": refine,
        },
    )


# --------------------------------------------------------------------------- #
# 文本报告
# --------------------------------------------------------------------------- #


def _fmt_hypothesis(h: Hypothesis, device: DeviceSpec | None = None) -> str:
    c = device.drum_circumference if device else None
    phase_txt = f"{h.phase:.4f}" + (f"/{c:g}" if c is not None else "")
    txt = (
        f"设备={h.device_id} | 方向 s={h.direction:+d} | 间隔 d={h.spacing:g} mm | "
        f"初相位 θ={phase_txt} mm"
    )
    if h.gap is not None:
        txt += f" | 叠间页步 G={h.gap}"
    return txt


def render_report(result: VerificationResult) -> str:
    lines: list[str] = []
    lines.append("=" * 72)
    lines.append("复印件周期浅痕 · 两叠纸共同作业归属核验报告")
    lines.append("=" * 72)
    lines.append(f"结论：{'【共同作业假设成立】' if result.accepted else '【共同归属被排除】'}")
    lines.append(result.conclusion)
    info = result.search_info
    lines.append(
        f"搜索范围：设备 {info.get('devices')} 台，评估组合 "
        f"{info.get('combinations_evaluated')} 个，页面 {info.get('pages_total')} 页，"
        f"观测痕迹 {info.get('marks_total')} 条；预算 漏记≤"
        f"{result.budgets.get('max_missing')}、多记≤{result.budgets.get('max_extra')}"
    )
    lines.append("")

    if result.accepted and result.best is not None:
        best = result.best
        lines.append("-" * 72)
        lines.append("一、可复算的共同作业参数")
        lines.append("-" * 72)
        lines.append(_fmt_hypothesis(best.hypothesis))
        lines.append(
            f"合计：匹配 {best.matched_count}，窗内漏记 {best.missing_count}，"
            f"多记 {best.extra_count}，最大残差 {best.max_residual:.4f} mm"
        )
        lines.append("复算方法：用上述 (C, φ_m, s, d, θ) 调用")
        lines.append("  attribution.predict_positions(..., page_index=k, interval=窗口)")
        lines.append("即可得到每页预测位置，与下方逐页明细对照。")
        lines.append("")
        lines.append("逐页核对：")
        for pr in best.pages:
            win = f"[{pr.interval[0]:g}, {pr.interval[1]:g}]"
            lines.append(
                f"  · {pr.stack_id or '-'} / {pr.page_id} (k={pr.job_index}, 窗{win}): "
                f"预测 {pr.predicted_count}，匹配 {pr.matched_count}，"
                f"漏记 {pr.missing_count}，多记 {pr.extra_count}"
            )
            for mr in pr.matches:
                lines.append(
                    f"      匹配 观测#{mr.observed_index} y={mr.observed_position:.3f} "
                    f"↔ 预测 y={mr.predicted_position:.3f} "
                    f"(φ={mr.phase:g}, n={mr.revolution}) 残差={mr.residual:.4f} "
                    f"≤ 误差 {mr.tolerance:g}"
                )
            for y in pr.missing_positions:
                lines.append(f"      漏记：预测位置 y={y:.3f} 在窗内但无观测对应")
            for ex in pr.extra_observations:
                lines.append(
                    f"      多记：观测#{ex['index']} y={ex['position']:.3f} "
                    f"(误差 {ex['error']:g}) 无预测对应"
                )
        lines.append("")
        lines.append("二、单叠歧义对照（仅看单叠时的最优设备候选）")
        lines.append(_stack_top_summary("A 叠", result.stack_a_ranked))
        lines.append(_stack_top_summary("B 叠", result.stack_b_ranked))
        lines.append("")
        lines.append("三、其余全局候选（前若干）")
        for c in result.ranked[1:8]:
            lines.append(
                f"  差异{c.discrepancy}（漏{c.missing_count}/多{c.extra_count}） "
                f"最大残差{c.max_residual:.4f} | {_fmt_hypothesis(c.hypothesis)}"
            )
    else:
        lines.append("-" * 72)
        lines.append("排除证据（逐设备）")
        lines.append("-" * 72)
        for ev in result.device_evidence:
            lines.append(f"● 设备 {ev.device_id}：评估 {ev.combinations_tried} 个组合")
            if ev.best is not None:
                lines.append(f"    最佳：{_fmt_hypothesis(ev.best.hypothesis)}")
                lines.append(
                    f"    计数：匹配 {ev.best.matched_count}，漏记 {ev.best.missing_count}，"
                    f"多记 {ev.best.extra_count}，最大残差 {ev.best.max_residual:.4f}"
                )
            for reason in ev.reasons:
                lines.append(f"    证据：{reason}")
            # 指出差异最集中的页面，便于人工复核连续性约束。
            if ev.best is not None:
                worst = sorted(
                    ev.best.pages,
                    key=lambda p: (p.missing_count + p.extra_count),
                    reverse=True,
                )[:3]
                for pr in worst:
                    if pr.missing_count + pr.extra_count > 0:
                        lines.append(
                            f"      问题页 {pr.page_id} (k={pr.job_index})："
                            f"漏记 {pr.missing_positions}，"
                            f"多记 {[e['position'] for e in pr.extra_observations]}"
                        )
        lines.append("")
        lines.append("单叠归属（用于判断歧义是否来自单页信息不足）：")
        lines.append(_stack_top_summary("A 叠", result.stack_a_ranked))
        lines.append(_stack_top_summary("B 叠", result.stack_b_ranked))

    lines.append("=" * 72)
    return "\n".join(lines)


def _stack_top_summary(label: str, ranked: list[CandidateReport]) -> str:
    if not ranked:
        return f"  {label}：无候选"
    top = ranked[:3]
    parts = []
    for c in top:
        parts.append(
            f"{c.hypothesis.device_id}(s={c.hypothesis.direction:+d},"
            f"d={c.hypothesis.spacing:g},θ={c.hypothesis.phase:.2f},"
            f"差异{c.discrepancy})"
        )
    return f"  {label} Top{len(top)}: " + "；".join(parts)

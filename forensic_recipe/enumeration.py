"""穷尽枚举 + 联合相容性求解与四分类。

求解空间
========
* 配方空间 :math:`\\mathcal R` —— 至多 ``max_colorants`` 种候选色料、
  每种取 ``[share_min, share_max]`` 内整数份额的全部规范配方
  （:func:`enumerate_recipes`，确定性顺序、无重复）。
* 校准空间 :math:`\\mathcal C` —— 输入给出的候选增益 × 候选暗电流
  （:func:`enumerate_calibrations`）。**一次扫描只选一个**
  ``(gain, dark)``，校色卡与两处墨迹共享，中途不得换组。

联合判定
========
对查询墨迹所在扫描 ``s``：

1. 对每个候选校准 ``c``，用校色卡的**已知配方**检验全部卡读数；
   只有通过全部卡的校准才是“卡片可行校准”。
2. 对每个校准（含卡片不可行者，用于诊断与单独拟合对照）枚举两处
   墨迹各自相容的配方集合 ``R_A(c)``、``R_B(c)``。
3. 联合可行解为 ``(c, r_A, r_B)``，其中 ``c`` 通过全部校色卡，
   ``r_A ∈ R_A(c)``、``r_B ∈ R_B(c)``。
4. 按全部联合可行解中两配方的相等关系分类：

   * 无解（没有任何 ``(c,r_A,r_B)`` 同时满足卡片与两处墨迹）
     -> ``measurement_contradiction``（整次测量矛盾）；
   * 每个解都有 ``r_A == r_B`` -> ``necessarily_same``（必然同配方）；
   * 存在相等解也存在不等解 -> ``possibly_same``（可能同配方）；
   * 所有解都有 ``r_A != r_B`` -> ``necessarily_different``（必然不同）。

每条结论都附带可代回原读数的见证参数（校准 + 两配方 + 逐波段
预测/残差/饱和判定）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import combinations, product
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .model import (
    STATUS_CONTRADICTION,
    STATUS_NECESSARILY_DIFFERENT,
    STATUS_NECESSARILY_SAME,
    STATUS_POSSIBLY_SAME,
    STATUS_ZH,
    Calibration,
    CaseData,
    Record,
    Recipe,
    ROLE_CALIBRATION_CARD,
    ROLE_UNKNOWN_INK,
    BandEvidence,
    RecordEvidence,
    evaluate_bands,
    evaluate_record,
    mixture_vector,
    predict_from_linear,
)


# ---------------------------------------------------------------------------
# 空间枚举
# ---------------------------------------------------------------------------

def enumerate_recipes(case: CaseData) -> List[Recipe]:
    """枚举全部合法整数份额配方（确定性顺序）。"""
    cfg = case.config
    colorant_ids = sorted(case.colorants.keys())
    recipes: List[Recipe] = []
    if cfg.min_colorants <= 0:  # 预留：允许空配方
        recipes.append(Recipe(()))
    for k in range(cfg.min_colorants, min(cfg.max_colorants, len(colorant_ids)) + 1):
        for combo in combinations(colorant_ids, k):
            share_ranges = [
                range(cfg.share_min, cfg.share_max + 1) for _ in range(k)
            ]
            for shares in product(*share_ranges):
                recipes.append(Recipe(tuple(zip(combo, shares))))
    return recipes


def enumerate_calibrations(case: CaseData) -> List[Calibration]:
    """枚举候选增益 × 候选暗电流的全部组合（按 ``(gain,dark)`` 去重，保序）。"""
    out: List[Calibration] = []
    seen = set()
    for g in case.gain_candidates:
        for d in case.dark_candidates:
            cal = Calibration(gain=float(g), dark=float(d))
            if cal.key() not in seen:
                seen.add(cal.key())
                out.append(cal)
    return out


# ---------------------------------------------------------------------------
# 单独拟合（对照基线 / 诊断）
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class StandaloneCombo:
    calibration: Calibration
    recipe: Recipe
    max_exact_abs_residual: float
    compatible: bool


@dataclass
class StandaloneFit:
    """单条墨迹脱离校色卡、在完整候选空间内的独立拟合结果。"""

    ink_id: str
    combos: List[StandaloneCombo]

    @property
    def compatible_combos(self) -> List[StandaloneCombo]:
        return [c for c in self.combos if c.compatible]

    @property
    def recipes(self) -> List[Recipe]:
        """所有相容组合中出现过的配方（按首次出现顺序去重）。"""
        seen: Dict[Tuple[Tuple[str, int], ...], Recipe] = {}
        for combo in self.compatible_combos:
            seen.setdefault(combo.recipe.signature(), combo.recipe)
        return list(seen.values())

    @property
    def calibrations(self) -> List[Calibration]:
        seen = set()
        out: List[Calibration] = []
        for combo in self.compatible_combos:
            key = combo.calibration.key()
            if key not in seen:
                seen.add(key)
                out.append(combo.calibration)
        return out

    def unique_recipe(self) -> Optional[Recipe]:
        recipes = self.recipes
        return recipes[0] if len(recipes) == 1 else None


def fit_ink_under_calibration(
    case: CaseData, ink_id: str, cal: Calibration, recipes: Optional[Sequence[Recipe]] = None
) -> List[Recipe]:
    """固定一组校准，枚举某墨迹在该校准下全部相容配方。"""
    record = case.record_by_id(ink_id)
    if record.role != ROLE_UNKNOWN_INK:
        raise ValueError(f"{ink_id!r} is not an unknown_ink record")
    if recipes is None:
        recipes = enumerate_recipes(case)
    paper_vec = case.papers[record.paper_id].response
    n = case.band_count()
    out: List[Recipe] = []
    for recipe in recipes:
        mix = mixture_vector(recipe, case.colorants, n)
        predicted = predict_from_linear(paper_vec, mix, cal)
        if all(b.compatible for b in evaluate_bands(case, record, predicted)):
            out.append(recipe)
    return out


def fit_ink_standalone(case: CaseData, ink_id: str) -> StandaloneFit:
    """单独拟合一处墨迹：遍历全部候选校准 × 全部配方。

    这是题面警示的“两处色料单独拟合”基线：它没有校色卡约束、
    也不要求两处共享同一校准，因此可能把校准简并（别名）误判为
    唯一配方。
    """
    record = case.record_by_id(ink_id)
    if record.role != ROLE_UNKNOWN_INK:
        raise ValueError(f"{ink_id!r} is not an unknown_ink record")
    recipes = enumerate_recipes(case)
    calibs = enumerate_calibrations(case)
    paper_vec = case.papers[record.paper_id].response
    n = case.band_count()
    combos: List[StandaloneCombo] = []
    for cal in calibs:
        for recipe in recipes:
            mix = mixture_vector(recipe, case.colorants, n)
            predicted = predict_from_linear(paper_vec, mix, cal)
            checks = evaluate_bands(case, record, predicted)
            ok = all(b.compatible for b in checks)
            exact_res = max(
                (abs(b.residual) for b in checks if not b.saturated), default=0.0
            )
            combos.append(
                StandaloneCombo(
                    calibration=cal,
                    recipe=recipe,
                    max_exact_abs_residual=exact_res,
                    compatible=ok,
                )
            )
    return StandaloneFit(ink_id=ink_id, combos=combos)


# ---------------------------------------------------------------------------
# 联合分析结果结构
# ---------------------------------------------------------------------------

@dataclass
class CalibrationEvaluation:
    calibration: Calibration
    cards_ok: bool
    card_evidence: Dict[str, RecordEvidence] = field(default_factory=dict)
    ink_recipes: Dict[str, List[Recipe]] = field(default_factory=dict)
    ink_best_residual: Dict[str, float] = field(default_factory=dict)

    @property
    def worst_card_residual(self) -> float:
        worst = 0.0
        for ev in self.card_evidence.values():
            worst = max(worst, ev.max_exact_abs_residual)
        return worst

    @property
    def failing_cards(self) -> List[str]:
        return [rid for rid, ev in self.card_evidence.items() if not ev.compatible]


@dataclass
class Witness:
    """一组能代回全部原读数的完整参数与逐波段证据。"""

    kind: str  # "same_recipe" | "different_recipe"
    calibration: Calibration
    recipes: Dict[str, Recipe]
    evidence: List[RecordEvidence]

    def all_compatible(self) -> bool:
        return all(ev.compatible for ev in self.evidence)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "kind": self.kind,
            "calibration": self.calibration.to_dict(),
            "recipes": {ink_id: r.to_dict() for ink_id, r in self.recipes.items()},
            "all_compatible": self.all_compatible(),
            "records": [ev.to_dict() for ev in self.evidence],
        }


@dataclass
class ContradictionDiagnosis:
    stage: str  # "cards" | "ink_recipe"
    message_zh: str
    card_feasible_calibrations: List[Calibration]
    ink_feasible_calibrations: Dict[str, List[Calibration]]
    detail: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "stage": self.stage,
            "message_zh": self.message_zh,
            "card_feasible_calibrations": [c.to_dict() for c in self.card_feasible_calibrations],
            "ink_feasible_calibrations": {
                ink: [c.to_dict() for c in cals]
                for ink, cals in self.ink_feasible_calibrations.items()
            },
            "detail": self.detail,
        }


@dataclass
class AnalysisResult:
    status: str
    status_zh: str
    summary_zh: str
    scan_id: str
    query_ink_ids: Tuple[str, str]
    counts: Dict[str, int]
    evaluations: List[CalibrationEvaluation]
    same_witness: Optional[Witness] = None
    different_witness: Optional[Witness] = None
    contradiction: Optional[ContradictionDiagnosis] = None
    source_path: Optional[str] = None

    # -- 便捷视图 -----------------------------------------------------------

    @property
    def feasible_calibrations(self) -> List[Calibration]:
        return [ev.calibration for ev in self.evaluations if ev.cards_ok]

    def evaluation_for(self, cal: Calibration) -> Optional[CalibrationEvaluation]:
        for ev in self.evaluations:
            if ev.calibration.key() == cal.key():
                return ev
        return None

    def to_dict(self, include_evidence: bool = True) -> Dict[str, Any]:
        q_a, q_b = self.query_ink_ids
        cal_block: List[Dict[str, Any]] = []
        for ev in self.evaluations:
            block: Dict[str, Any] = {
                "gain": ev.calibration.gain,
                "dark": ev.calibration.dark,
                "cards_ok": ev.cards_ok,
                "failing_cards": ev.failing_cards,
                "worst_card_exact_residual": ev.worst_card_residual,
                "ink_recipe_counts": {
                    ink: len(recipes) for ink, recipes in ev.ink_recipes.items()
                },
                "ink_recipes": {
                    ink: [r.to_dict() for r in recipes]
                    for ink, recipes in ev.ink_recipes.items()
                },
            }
            if include_evidence:
                block["card_evidence"] = {
                    rid: evd.to_dict() for rid, evd in ev.card_evidence.items()
                }
            cal_block.append(block)
        return {
            "schema": "forensic-recipe-analysis/1.0",
            "status": self.status,
            "status_zh": self.status_zh,
            "summary_zh": self.summary_zh,
            "scan_id": self.scan_id,
            "query_ink_ids": list(self.query_ink_ids),
            "source_path": self.source_path,
            "counts": self.counts,
            "feasible_calibrations": [c.to_dict() for c in self.feasible_calibrations],
            "calibrations": cal_block,
            "same_recipe_witness": self.same_witness.to_dict() if self.same_witness else None,
            "different_recipe_witness": self.different_witness.to_dict()
            if self.different_witness
            else None,
            "contradiction": self.contradiction.to_dict() if self.contradiction else None,
        }


# ---------------------------------------------------------------------------
# 联合分析主入口
# ---------------------------------------------------------------------------

def _build_witness(
    case: CaseData,
    scan_id: str,
    cal: Calibration,
    chosen: Dict[str, Recipe],
    kind: str,
) -> Witness:
    """用给定参数重建查询墨迹 + 本扫描全部校色卡的逐波段证据。"""
    evidence: List[RecordEvidence] = []
    for ink_id, recipe in chosen.items():
        rec = case.record_by_id(ink_id)
        evidence.append(evaluate_record(case, rec, recipe, cal))
    for card in case.cards_in_scan(scan_id):
        assert card.recipe is not None
        evidence.append(evaluate_record(case, card, card.recipe, cal))
    return Witness(kind=kind, calibration=cal, recipes=dict(chosen), evidence=evidence)


def analyze_case(
    case: CaseData,
    ink_ids: Optional[Sequence[str]] = None,
) -> AnalysisResult:
    """对一个案件执行穷尽联合枚举并给出四分类结论。

    Parameters
    ----------
    case:
        已通过 :meth:`CaseData.validate`（或 :func:`forensic_recipe.io.load_case`）
        的完整案件数据。
    ink_ids:
        可选的两处墨迹记录 id；缺省使用 ``case.query_ink_ids``，
        再缺省要求案件中恰好有两条 ``unknown_ink`` 记录。
    """
    case.validate()

    if ink_ids is not None:
        if len(ink_ids) != 2:
            raise ValueError("ink_ids must contain exactly two record ids")
        case.query_ink_ids = (str(ink_ids[0]), str(ink_ids[1]))
    ink_a, ink_b = case.query_records()
    scan_id = ink_a.scan_id  # validate() 已保证两者同扫描
    cards = case.cards_in_scan(scan_id)

    recipes = enumerate_recipes(case)
    calibs = enumerate_calibrations(case)
    n_bands = case.band_count()

    counts = {
        "bands": n_bands,
        "colorants": len(case.colorants),
        "papers": len(case.papers),
        "records": len(case.records),
        "calibration_candidates": len(calibs),
        "recipes_enumerated": len(recipes),
        "calibrations_enumerated": len(calibs),
        "calibration_cards_in_scan": len(cards),
    }

    evaluations: List[CalibrationEvaluation] = []

    # 预计算每条配方的线性向量，热路径只做加权与逐带比较。
    recipe_linear: Dict[Recipe, Tuple[float, ...]] = {
        recipe: mixture_vector(recipe, case.colorants, n_bands) for recipe in recipes
    }

    for cal in calibs:
        # 1) 校色卡（已知配方）约束共享校准
        card_evidence: Dict[str, RecordEvidence] = {}
        cards_ok = True
        for card in cards:
            ev = evaluate_record(case, card, card.recipe, cal)  # type: ignore[arg-type]
            card_evidence[card.id] = ev
            if not ev.compatible:
                cards_ok = False

        # 2) 两处未知墨迹在该校准下的相容配方集合
        ink_recipes: Dict[str, List[Recipe]] = {}
        ink_best: Dict[str, float] = {}
        for ink in (ink_a, ink_b):
            paper_vec = case.papers[ink.paper_id].response
            compatible_recipes: List[Recipe] = []
            best_res = float("inf")
            for recipe in recipes:
                predicted = predict_from_linear(
                    paper_vec, recipe_linear[recipe], cal
                )
                checks = evaluate_bands(case, ink, predicted)
                exact_res = max(
                    (abs(b.residual) for b in checks if not b.saturated),
                    default=0.0,
                )
                if exact_res < best_res:
                    best_res = exact_res
                if all(b.compatible for b in checks):
                    compatible_recipes.append(recipe)
            ink_recipes[ink.id] = compatible_recipes
            ink_best[ink.id] = 0.0 if best_res == float("inf") else best_res

        evaluations.append(
            CalibrationEvaluation(
                calibration=cal,
                cards_ok=cards_ok,
                card_evidence=card_evidence,
                ink_recipes=ink_recipes,
                ink_best_residual=ink_best,
            )
        )

    feasible = [ev for ev in evaluations if ev.cards_ok]
    qids = (ink_a.id, ink_b.id)

    # 3) 联合解空间分类
    same_witness: Optional[Witness] = None
    diff_witness: Optional[Witness] = None
    possible_same = False
    necessary_same = True
    has_any_solution = False

    for ev in feasible:
        ra = ev.ink_recipes.get(ink_a.id, [])
        rb = ev.ink_recipes.get(ink_b.id, [])
        if not ra or not rb:
            continue
        has_any_solution = True
        set_a = {r.signature(): r for r in ra}
        set_b = {r.signature(): r for r in rb}
        common_keys = set(set_a) & set(set_b)

        if common_keys:
            possible_same = True
            if same_witness is None:
                common_recipe = set_a[next(iter(common_keys))]
                same_witness = _build_witness(
                    case,
                    scan_id,
                    ev.calibration,
                    {ink_a.id: common_recipe, ink_b.id: common_recipe},
                    kind="same_recipe",
                )

        # 找一对不相等配方作为“不同”见证
        if diff_witness is None:
            for ra_r in ra:
                for rb_r in rb:
                    if ra_r != rb_r:
                        diff_witness = _build_witness(
                            case,
                            scan_id,
                            ev.calibration,
                            {ink_a.id: ra_r, ink_b.id: rb_r},
                            kind="different_recipe",
                        )
                        break
                if diff_witness is not None:
                    break

        # 该校准下所有 (rA,rB) 对都相等，当且仅当两边都是同一个单配方
        if not (len(ra) == 1 and len(rb) == 1 and ra[0] == rb[0]):
            necessary_same = False

    # 4) 结论与矛盾诊断
    contradiction: Optional[ContradictionDiagnosis] = None
    if not has_any_solution:
        if not feasible:
            stage = "cards"
            closest = min(
                evaluations,
                key=lambda e: e.worst_card_residual,
            )
            detail = {
                "closest_calibration": closest.calibration.to_dict(),
                "closest_worst_card_residual": closest.worst_card_residual,
                "per_calibration_card_failures": [
                    {
                        "calibration": ev.calibration.to_dict(),
                        "failing_cards": ev.failing_cards,
                        "worst_card_residual": ev.worst_card_residual,
                    }
                    for ev in evaluations
                ],
            }
            msg = (
                f"没有任何候选 (增益,暗电流) 能同时复现扫描 {scan_id!r} 的全部已知校色卡；"
                f"最接近的校准 {closest.calibration} 仍有卡片不相容。"
                "可能原因：候选校准集合遗漏真实参数、校色卡/墨迹中途换了校准组，"
                "或纸张响应/读数本身有误。"
            )
            contradiction = ContradictionDiagnosis(
                stage=stage,
                message_zh=msg,
                card_feasible_calibrations=[],
                ink_feasible_calibrations={
                    ink.id: [
                        ev.calibration
                        for ev in evaluations
                        if ev.ink_recipes.get(ink.id)
                    ]
                    for ink in (ink_a, ink_b)
                },
                detail=detail,
            )
            status = STATUS_CONTRADICTION
            summary = (
                "整次测量矛盾：校色卡无法被任何一组候选校准复现，"
                "无法在“一次扫描共用一组校准”的前提下得到相容配方。"
            )
        else:
            stage = "ink_recipe"
            no_recipe_by_cal = {
                ev.calibration.key(): {
                    ink.id: (len(ev.ink_recipes.get(ink.id, [])) == 0)
                    for ink in (ink_a, ink_b)
                }
                for ev in feasible
            }
            detail = {
                "feasible_calibrations_with_empty_ink_sets": [
                    {
                        "calibration": ev.calibration.to_dict(),
                        "empty_inks": [
                            ink.id
                            for ink in (ink_a, ink_b)
                            if not ev.ink_recipes.get(ink.id)
                        ],
                        "ink_best_residual": dict(ev.ink_best_residual),
                    }
                    for ev in feasible
                ],
                "per_calibration_ink_recipe_counts": [
                    {
                        "calibration": ev.calibration.to_dict(),
                        "ink_recipe_counts": {
                            ink.id: len(ev.ink_recipes.get(ink.id, []))
                            for ink in (ink_a, ink_b)
                        },
                    }
                    for ev in evaluations
                ],
            }
            msg = (
                f"校色卡把共享校准限制在 {len(feasible)} 组，但在这些校准下，"
                f"两处墨迹中至少有一处不存在任何相容整数配方；"
                "卡片与墨迹不能在同一组扫描校准下同时成立。"
            )
            contradiction = ContradictionDiagnosis(
                stage=stage,
                message_zh=msg,
                card_feasible_calibrations=[ev.calibration for ev in feasible],
                ink_feasible_calibrations={
                    ink.id: [
                        ev.calibration
                        for ev in evaluations
                        if ev.ink_recipes.get(ink.id)
                    ]
                    for ink in (ink_a, ink_b)
                },
                detail=detail,
            )
            status = STATUS_CONTRADICTION
            summary = (
                "整次测量矛盾：校色卡可行的校准组无法同时容纳两处墨迹的任何配方；"
                "典型成因是两处墨迹与校色卡实际使用了不同校准参数（中途换组）。"
            )
    elif necessary_same:
        status = STATUS_NECESSARILY_SAME
        only = []
        for ev in feasible:
            ra = ev.ink_recipes.get(ink_a.id, [])
            rb = ev.ink_recipes.get(ink_b.id, [])
            if ra and rb and len(ra) == 1 and len(rb) == 1 and ra[0] == rb[0]:
                only.append((ev.calibration, ra[0]))
        recipe_txt = "；".join(
            f"{cal} 下均为 {recipe}" for cal, recipe in only
        ) or "全部联合可行解中两配方完全一致"
        summary = (
            f"必然同配方：在所有与校色卡和两处读数相容的联合参数解中，"
            f"{ink_a.id} 与 {ink_b.id} 的配方始终相同（{recipe_txt}）。"
        )
    elif possible_same:
        status = STATUS_POSSIBLY_SAME
        summary = (
            "可能同配方：存在至少一组联合可行参数使两处配方相同，"
            "但也存在相容的不同配方解；现有波段/容差/饱和删失不足以必然判定同一配方。"
        )
    else:
        status = STATUS_NECESSARILY_DIFFERENT
        summary = (
            "必然不同：在全部校色卡可行的共享校准下，"
            f"{ink_a.id} 与 {ink_b.id} 的相容配方集合两两不交，"
            "不存在同一配方的联合可行解。"
        )

    return AnalysisResult(
        status=status,
        status_zh=STATUS_ZH[status],
        summary_zh=summary,
        scan_id=scan_id,
        query_ink_ids=qids,
        counts=counts,
        evaluations=evaluations,
        same_witness=same_witness,
        different_witness=diff_witness,
        contradiction=contradiction,
        source_path=case.source_path,
    )


# ---------------------------------------------------------------------------
# 报告渲染
# ---------------------------------------------------------------------------

def render_text_report(result: AnalysisResult) -> str:
    """生成面向终端/归档的中文纯文本报告。"""
    lines: List[str] = []
    q_a, q_b = result.query_ink_ids
    lines.append("=" * 72)
    lines.append("墨迹配方同源性取证报告")
    lines.append("=" * 72)
    lines.append(f"扫描编号        : {result.scan_id}")
    lines.append(f"比较对象        : {q_a}  vs  {q_b}")
    lines.append(f"结论            : 【{result.status_zh}】 ({result.status})")
    lines.append(f"结论说明        : {result.summary_zh}")
    c = result.counts
    lines.append(
        "枚举规模        : "
        f"{c['colorants']} 候选色料 / {c['recipes_enumerated']} 配方 / "
        f"{c['calibrations_enumerated']} 候选校准对 / "
        f"{c['calibration_cards_in_scan']} 张校色卡 / {c['bands']} 波段"
    )
    lines.append("-" * 72)
    lines.append("校色卡约束后的可行共享校准：")
    if result.feasible_calibrations:
        for cal in result.feasible_calibrations:
            ev = result.evaluation_for(cal)
            counts_txt = ""
            if ev is not None:
                counts_txt = "；".join(
                    f"{ink}: {len(recipes)} 个相容配方"
                    for ink, recipes in ev.ink_recipes.items()
                )
            lines.append(f"  * {cal}  [{counts_txt}]")
    else:
        lines.append("  （无）")
    lines.append("-" * 72)

    def print_witness(title: str, w: Optional[Witness]) -> None:
        lines.append(title)
        if w is None:
            lines.append("  （无可行见证）")
            return
        lines.append(f"  校准参数      : {w.calibration}")
        for ink_id, recipe in w.recipes.items():
            lines.append(f"  配方 {ink_id} : {recipe} -> {recipe.to_dict()}")
        lines.append("  代回核对（预测 vs 观测，单位同读数）：")
        for ev in w.evidence:
            tag = "OK " if ev.compatible else "FAIL"
            recipe_txt = str(ev.recipe) if ev.recipe else "-"
            lines.append(
                f"    [{tag}] {ev.record_id} ({ev.role}, paper={ev.paper_id}, "
                f"recipe={recipe_txt})"
            )
            for b in ev.bands:
                flag = "饱和" if b.saturated else "精确"
                lines.append(
                    f"        {b.band:>8} {flag} obs={b.observed:.6g} "
                    f"pred={b.predicted:.6g} resid={b.residual:+.3g} "
                    f"{'相容' if b.compatible else '不相容'}"
                )

    print_witness("同配方见证（可代回原读数的参数）：", result.same_witness)
    lines.append("-" * 72)
    print_witness("不同配方见证：", result.different_witness)

    if result.contradiction is not None:
        lines.append("-" * 72)
        lines.append("矛盾诊断：")
        lines.append(f"  阶段          : {result.contradiction.stage}")
        lines.append(f"  说明          : {result.contradiction.message_zh}")
        cfe = result.contradiction.card_feasible_calibrations
        lines.append(
            "  卡片可行校准  : "
            + ("；".join(str(c) for c in cfe) if cfe else "无")
        )
        for ink_id, cals in result.contradiction.ink_feasible_calibrations.items():
            lines.append(
                f"  {ink_id} 可拟合校准: "
                + ("；".join(str(c) for c in cals) if cals else "无")
            )

    lines.append("=" * 72)
    return "\n".join(lines)

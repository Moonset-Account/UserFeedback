"""本地合成数据：构造覆盖正常场景与题面边界/交错陷阱的案件。

所有数据均为程序内按题面正演模型生成（无外部数据、无网络）。每个场景
返回 ``(CaseData, expectation)``，``expectation`` 记录预期四分类与关键
证据，供 tests 与 ``generate_all`` 的 manifest 使用。

场景清单
--------
``same_recipe``
    正常：两处墨迹真实同配方，校色卡唯一锁定共享校准 -> 必然同配方。
``different_recipe``
    正常：两处真实配方不同（且纸张不同），卡片锁定校准 -> 必然不同。
``metamer_possible_same``
    同波段下两种候选色料响应完全相同（同色异谱），两墨谱相同但配方
    身份不可区分 -> 可能同配方。
``saturation_censored``
    关键波段超出量程只记录饱和端；验证删失不等式与“饱和端非精确值”。
``contradiction_cards``
    一张校色卡来自候选集之外的校准 -> 任何候选校准都无法满足全部卡片
    -> 整次测量矛盾（卡片阶段）。
``twist_switch_contradiction``
    题面交错陷阱（换组）：两墨单独穷尽拟合都唯一指向同一配方 RX
    （实际在增益 2.0 下测量），校色卡却把共享校准锁在增益 1.0；
    联合后无任何共享解 -> 整次测量矛盾，结论相对单独拟合反转。
``twist_alias_flip``
    题面交错陷阱（简并别名）：两墨在“单独拟合假设的增益 cX”下都唯一
    指向同一诱饵配方 RX；卡片强制真实校准 c0 后，两墨分别代回两个
    不同的真实配方 -> 联合结论由“看似必然同”翻转为必然不同。
``noise_robust``（仅构造器，测试使用）
    正常同配方场景加确定性微噪声，验证容差路径。
"""

from __future__ import annotations

import argparse
import json
import random
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Dict, List, Tuple

from .model import (
    Calibration,
    CaseConfig,
    CaseData,
    Colorant,
    Paper,
    Recipe,
    Record,
    ROLE_CALIBRATION_CARD,
    ROLE_UNKNOWN_INK,
    forward_reading,
)
from .io import save_case

BANDS_5 = ("B450", "B520", "B580", "B650", "B720")

# 通用候选色料线性响应（合成单位；数值仅用于构造可判定的线性空间）
COMMON_COLORANTS: Dict[str, Tuple[float, ...]] = {
    "C_red": (0.020, 0.050, 0.100, 0.160, 0.120),
    "C_yel": (0.100, 0.140, 0.080, 0.020, 0.010),
    "C_blu": (0.160, 0.100, 0.050, 0.030, 0.060),
    "C_blk": (0.050, 0.050, 0.050, 0.050, 0.050),
    "C_grn": (0.030, 0.120, 0.100, 0.040, 0.020),
    "C_mag": (0.080, 0.020, 0.120, 0.140, 0.100),
}

PAPER_WHITE = (0.80, 0.82, 0.81, 0.80, 0.78)
PAPER_CREAM = (0.72, 0.70, 0.66, 0.62, 0.58)

COMMON_GAINS = (0.8, 1.0, 1.25)
COMMON_DARKS = (0.0, 0.02)
TWIST_GAINS = (0.8, 1.0, 1.5, 2.0)
TWIST_DARKS = (0.0, 0.02)
SAT_GAINS = (0.9, 1.0, 1.1)
SAT_DARKS = (0.0, 0.01)
C_TRUE = Calibration(1.0, 0.0)


def _make_case(
    *,
    bands: Tuple[str, ...],
    colorants: Dict[str, Tuple[float, ...]],
    papers: Dict[str, Tuple[float, ...]],
    gain_candidates: Tuple[float, ...],
    dark_candidates: Tuple[float, ...],
    records: List[Record],
    query: Tuple[str, str],
    tolerance: float = 1e-8,
    relative_tolerance: float = 0.0,
    range_max: float = 10.0,
    share_min: int = 1,
    share_max: int = 4,
    max_colorants: int = 3,
) -> CaseData:
    cfg = CaseConfig(
        bands=bands,
        tolerance=tolerance,
        relative_tolerance=relative_tolerance,
        range_max=range_max,
        share_min=share_min,
        share_max=share_max,
        max_colorants=max_colorants,
    )
    return CaseData(
        config=cfg,
        colorants={cid: Colorant(id=cid, response=v) for cid, v in colorants.items()},
        papers={pid: Paper(id=pid, response=v) for pid, v in papers.items()},
        gain_candidates= tuple(float(g) for g in gain_candidates),
        dark_candidates=tuple(float(d) for d in dark_candidates),
        records=records,
        query_ink_ids=query,
    )


def _reading(case: CaseData, paper_id: str, recipe: Recipe, cal: Calibration) -> Tuple[float, ...]:
    return forward_reading(case, paper_id, recipe, cal)


# ---------------------------------------------------------------------------
# 场景 1：正常 -> 必然同配方
# ---------------------------------------------------------------------------

def scenario_same_recipe() -> Tuple[CaseData, Dict[str, Any]]:
    colorants = dict(COMMON_COLORANTS)
    papers = {"P_W": PAPER_WHITE, "P_C": PAPER_CREAM}
    case = _make_case(
        bands=BANDS_5,
        colorants=colorants,
        papers=papers,
        gain_candidates=COMMON_GAINS,
        dark_candidates=COMMON_DARKS,
        records=[],
        query=("ink_A", "ink_B"),
    )
    r_common = Recipe((("C_red", 2), ("C_yel", 1)))
    y_ink = _reading(case, "P_W", r_common, C_TRUE)

    def card(cid: str, pid: str, recipe: Recipe) -> Record:
        return Record(
            id=cid, role=ROLE_CALIBRATION_CARD, scan_id="S1", paper_id=pid,
            reading=_reading(case, pid, recipe, C_TRUE), recipe=recipe,
            label=f"known card {cid}",
        )

    records = [
        Record(id="ink_A", role=ROLE_UNKNOWN_INK, scan_id="S1", paper_id="P_W",
               reading=y_ink, label="嫌疑墨迹 A"),
        Record(id="ink_B", role=ROLE_UNKNOWN_INK, scan_id="S1", paper_id="P_W",
               reading=y_ink, label="嫌疑墨迹 B"),
        card("card_1", "P_W", Recipe((("C_blu", 2),))),
        card("card_2", "P_C", Recipe((("C_grn", 1), ("C_mag", 1)))),
        card("card_3", "P_W", Recipe((("C_blk", 3), ("C_yel", 1)))),
    ]
    case.records = records
    expectation = {
        "expected_status": "necessarily_same",
        "true_calibration": C_TRUE.to_dict(),
        "true_recipe_a": r_common.to_dict(),
        "true_recipe_b": r_common.to_dict(),
        "description": "两墨真实同配方；三张已知校色卡唯一锁定 (gain=1,dark=0)，联合枚举下两墨配方唯一且相同。",
    }
    return case, expectation


# ---------------------------------------------------------------------------
# 场景 2：同色异谱 -> 可能同配方
# ---------------------------------------------------------------------------

def scenario_metamer_possible_same() -> Tuple[CaseData, Dict[str, Any]]:
    v_twin = (0.120, 0.180, 0.220, 0.160, 0.100)
    colorants = {
        "M1": v_twin,
        "M2": v_twin,  # 与 M1 在给定波段上线性响应完全相同（同色异谱）
        "D1": (0.050, 0.100, 0.150, 0.100, 0.050),
        "D2": (0.150, 0.100, 0.050, 0.100, 0.150),
        "D3": (0.080, 0.080, 0.080, 0.080, 0.080),
    }
    papers = {"P0": (0.60, 0.62, 0.61, 0.60, 0.58)}
    case = _make_case(
        bands=BANDS_5, colorants=colorants, papers=papers,
        gain_candidates=COMMON_GAINS, dark_candidates=COMMON_DARKS, records=[], query=("ink_A", "ink_B"),
        share_max=3,
    )
    r_m1 = Recipe((("M1", 1),))
    y = _reading(case, "P0", r_m1, C_TRUE)

    def card(cid: str, recipe: Recipe) -> Record:
        return Record(
            id=cid, role=ROLE_CALIBRATION_CARD, scan_id="S1", paper_id="P0",
            reading=_reading(case, "P0", recipe, C_TRUE), recipe=recipe,
        )

    records = [
        Record(id="ink_A", role=ROLE_UNKNOWN_INK, scan_id="S1", paper_id="P0", reading=y),
        Record(id="ink_B", role=ROLE_UNKNOWN_INK, scan_id="S1", paper_id="P0", reading=y),
        card("card_1", Recipe((("D1", 2),))),
        card("card_2", Recipe((("D2", 1), ("D3", 1)))),
        card("card_3", Recipe((("D1", 1), ("D2", 1), ("D3", 2)))),
    ]
    case.records = records
    expectation = {
        "expected_status": "possibly_same",
        "true_calibration": C_TRUE.to_dict(),
        "ambiguous_recipes": [r_m1.to_dict(), Recipe((("M2", 1),)).to_dict()],
        "description": "M1/M2 在 5 个波段响应完全相同，两墨谱一致；每个墨都兼容 {M1,M2}，"
                       "存在同配方解也存在交叉不同配方解，故为可能同配方。",
    }
    return case, expectation


# ---------------------------------------------------------------------------
# 场景 3：正常 -> 必然不同（纸张也不同）
# ---------------------------------------------------------------------------

def scenario_different_recipe() -> Tuple[CaseData, Dict[str, Any]]:
    colorants = dict(COMMON_COLORANTS)
    papers = {"P_W": PAPER_WHITE, "P_C": PAPER_CREAM}
    case = _make_case(
        bands=BANDS_5, colorants=colorants, papers=papers,
        gain_candidates=COMMON_GAINS, dark_candidates=COMMON_DARKS, records=[], query=("ink_A", "ink_B"),
    )
    r_a = Recipe((("C_red", 2),))
    r_b = Recipe((("C_blu", 3),))
    y_a = _reading(case, "P_W", r_a, C_TRUE)
    y_b = _reading(case, "P_C", r_b, C_TRUE)

    def card(cid: str, pid: str, recipe: Recipe) -> Record:
        return Record(
            id=cid, role=ROLE_CALIBRATION_CARD, scan_id="S1", paper_id=pid,
            reading=_reading(case, pid, recipe, C_TRUE), recipe=recipe,
        )

    records = [
        Record(id="ink_A", role=ROLE_UNKNOWN_INK, scan_id="S1", paper_id="P_W", reading=y_a),
        Record(id="ink_B", role=ROLE_UNKNOWN_INK, scan_id="S1", paper_id="P_C", reading=y_b),
        card("card_1", "P_W", Recipe((("C_yel", 2),))),
        card("card_2", "P_C", Recipe((("C_grn", 2),))),
        card("card_3", "P_W", Recipe((("C_blk", 1), ("C_mag", 1)))),
    ]
    case.records = records
    expectation = {
        "expected_status": "necessarily_different",
        "true_calibration": C_TRUE.to_dict(),
        "true_recipe_a": r_a.to_dict(),
        "true_recipe_b": r_b.to_dict(),
        "description": "两墨在不同纸张上、真实配方不同；卡片锁定校准后各自唯一，配方集合不交。",
    }
    return case, expectation


# ---------------------------------------------------------------------------
# 场景 4：校色卡本身矛盾（候选校准遗漏真实参数）
# ---------------------------------------------------------------------------

def scenario_contradiction_cards() -> Tuple[CaseData, Dict[str, Any]]:
    case, exp = scenario_same_recipe()
    # 追加一张用候选集之外校准 (1.37, 0.01) 测量的校色卡
    rogue_cal = Calibration(1.37, 0.01)
    rogue_recipe = Recipe((("C_grn", 1), ("C_mag", 2)))
    rogue_y = forward_reading(case, "P_C", rogue_recipe, rogue_cal)
    case.records.append(
        Record(
            id="card_4_rogue", role=ROLE_CALIBRATION_CARD, scan_id="S1", paper_id="P_C",
            reading=rogue_y, recipe=rogue_recipe,
            label="用候选集外校准测量的卡片（模拟参数遗漏/换组）",
        )
    )
    exp = dict(exp)
    exp.update({
        "expected_status": "measurement_contradiction",
        "contradiction_stage": "cards",
        "description": "前三张卡对应 (1,0)，第四张卡来自候选网格外的 (1.37,0.01)；"
                       "没有任何候选校准能满足全部卡片，整次测量矛盾。",
    })
    return case, exp


# ---------------------------------------------------------------------------
# 场景 5：题面交错陷阱 —— 单独拟合唯一同配方，联合卡片 -> 整次测量矛盾
# ---------------------------------------------------------------------------

def scenario_twist_switch_contradiction() -> Tuple[CaseData, Dict[str, Any]]:
    colorants = dict(COMMON_COLORANTS)
    papers = {
        "P_A": (0.55, 0.58, 0.60, 0.57, 0.54),
        "P_B": (0.70, 0.68, 0.64, 0.60, 0.56),
        "P_W": PAPER_WHITE,
    }
    grid_gains = TWIST_GAINS
    grid_darks = TWIST_DARKS
    case = _make_case(
        bands=BANDS_5, colorants=colorants, papers=papers,
        gain_candidates=grid_gains, dark_candidates=grid_darks,
        records=[], query=("ink_A", "ink_B"),
        tolerance=1e-8, share_max=3,
    )
    c_card = Calibration(1.0, 0.0)     # 校色卡真实共享校准
    c_ink = Calibration(2.0, 0.0)      # 两处墨迹单独拟合所要求的另一组校准
    r_rx = Recipe((("C_blk", 1),))     # 单独拟合下两墨共同的唯一诱饵配方

    y_a = _reading(case, "P_A", r_rx, c_ink)
    y_b = _reading(case, "P_B", r_rx, c_ink)

    def card(cid: str, pid: str, recipe: Recipe) -> Record:
        return Record(
            id=cid, role=ROLE_CALIBRATION_CARD, scan_id="S1", paper_id=pid,
            reading=_reading(case, pid, recipe, c_card), recipe=recipe,
        )

    records = [
        Record(id="ink_A", role=ROLE_UNKNOWN_INK, scan_id="S1", paper_id="P_A",
               reading=y_a, label="陷阱墨迹 A（实际在 gain=2 下测量）"),
        Record(id="ink_B", role=ROLE_UNKNOWN_INK, scan_id="S1", paper_id="P_B",
               reading=y_b, label="陷阱墨迹 B（实际在 gain=2 下测量）"),
        card("card_1", "P_A", Recipe((("C_red", 2),))),
        card("card_2", "P_B", Recipe((("C_blu", 1), ("C_yel", 1)))),
        card("card_3", "P_W", Recipe((("C_grn", 2), ("C_mag", 1)))),
    ]
    case.records = records
    expectation = {
        "expected_status": "measurement_contradiction",
        "contradiction_stage": "ink_recipe",
        "standalone_unique_recipe": r_rx.to_dict(),
        "standalone_calibration": c_ink.to_dict(),
        "card_calibration": c_card.to_dict(),
        "description": "两墨各自脱离卡片穷尽拟合时，唯一相容配方都是 C_blk×1（在 gain=2,dark=0）；"
                       "但校色卡只接受 gain=1,dark=0，该校准下两墨均无配方。"
                       "遵守‘一次扫描一组校准’的联合模型必须判整次测量矛盾，"
                       "而不是沿用单独拟合的‘必然同配方’。",
    }
    return case, expectation


# ---------------------------------------------------------------------------
# 场景 6：题面交错陷阱 —— 校准简并别名，联合后翻转为必然不同
# ---------------------------------------------------------------------------

def scenario_twist_alias_flip() -> Tuple[CaseData, Dict[str, Any]]:
    # 精心构造的线性别名：同一诱饵配方 RX 在 cX=(2,0) 下的读数，
    # 恰好等于两个不同真实配方 R_TA / R_TB 在卡片校准 c0=(1,0) 下的读数。
    p_a = (0.10, 0.10, 0.10, 0.10, 0.10)
    p_b = (0.12, 0.11, 0.10, 0.09, 0.08)
    x_vec = (0.05, 0.04, 0.03, 0.02, 0.01)
    ta_vec = tuple(p_a[b] + 2.0 * x_vec[b] for b in range(5))   # = yA - P_A @c0
    tb_vec = tuple(p_b[b] + 2.0 * x_vec[b] for b in range(5))   # = yB - P_B @c0
    colorants = {
        "X": x_vec,        # 诱饵配方 RX = {X:1}
        "TA": ta_vec,      # A 在 c0 下的真实配方
        "TB": tb_vec,      # B 在 c0 下的真实配方（与 TA 不同）
        "D1": (0.050, 0.100, 0.150, 0.100, 0.050),
        "D2": (0.150, 0.100, 0.050, 0.100, 0.150),
        "D3": (0.080, 0.080, 0.080, 0.080, 0.080),
    }
    papers = {"P_A": p_a, "P_B": p_b}
    case = _make_case(
        bands=BANDS_5, colorants=colorants, papers=papers,
        gain_candidates=TWIST_GAINS, dark_candidates=TWIST_DARKS,
        records=[], query=("ink_A", "ink_B"),
        tolerance=1e-9, share_min=1, share_max=3, max_colorants=3,
    )
    c0 = Calibration(1.0, 0.0)
    c_x = Calibration(2.0, 0.0)
    r_x = Recipe((("X", 1),))
    r_ta = Recipe((("TA", 1),))
    r_tb = Recipe((("TB", 1),))

    y_a = _reading(case, "P_A", r_x, c_x)  # == F(c0, P_A, R_TA)
    y_b = _reading(case, "P_B", r_x, c_x)  # == F(c0, P_B, R_TB)

    def card(cid: str, pid: str, recipe: Recipe) -> Record:
        return Record(
            id=cid, role=ROLE_CALIBRATION_CARD, scan_id="S1", paper_id=pid,
            reading=_reading(case, pid, recipe, c0), recipe=recipe,
        )

    records = [
        Record(id="ink_A", role=ROLE_UNKNOWN_INK, scan_id="S1", paper_id="P_A", reading=y_a),
        Record(id="ink_B", role=ROLE_UNKNOWN_INK, scan_id="S1", paper_id="P_B", reading=y_b),
        card("card_1", "P_A", Recipe((("D1", 2),))),
        card("card_2", "P_B", Recipe((("D2", 1), ("D3", 1)))),
        card("card_3", "P_A", Recipe((("D1", 1), ("D2", 1), ("D3", 2)))),
    ]
    case.records = records
    expectation = {
        "expected_status": "necessarily_different",
        "standalone_fixed_calibration": c_x.to_dict(),
        "standalone_unique_recipe": r_x.to_dict(),
        "card_calibration": c0.to_dict(),
        "true_recipe_a": r_ta.to_dict(),
        "true_recipe_b": r_tb.to_dict(),
        "description": "单独在诱饵校准 cX=(2,0) 下拟合，两墨都唯一得到 RX；"
                       "校色卡联合锁定 c0=(1,0) 后，A 唯一对应 TA、B 唯一对应 TB，"
                       "结论由‘看似必然同配方’翻转为必然不同。",
    }
    return case, expectation


# ---------------------------------------------------------------------------
# 场景 7：饱和删失边界
# ---------------------------------------------------------------------------

def scenario_saturation_censored() -> Tuple[CaseData, Dict[str, Any]]:
    bands = ("w1", "w2", "w3", "w4")
    colorants = {"S": (0.90, 0.90, 0.20, 0.20), "T": (0.10, 0.10, 0.30, 0.30)}
    papers = {"P0": (0.30, 0.30, 0.30, 0.30)}
    case = _make_case(
        bands=bands, colorants=colorants, papers=papers,
        gain_candidates=SAT_GAINS, dark_candidates=SAT_DARKS,
        records=[], query=("ink_A", "ink_B"),
        tolerance=1e-8, range_max=1.0, share_min=1, share_max=2, max_colorants=2,
    )
    c0 = Calibration(1.0, 0.0)
    r_true = Recipe((("S", 1),))
    y_true = _reading(case, "P0", r_true, c0)  # [1.2,1.2,0.5,0.5]
    saturated = (0, 1)
    recorded = tuple(min(1.0, y_true[b]) if b in saturated else y_true[b] for b in range(4))

    def card(cid: str, recipe: Recipe) -> Record:
        return Record(
            id=cid, role=ROLE_CALIBRATION_CARD, scan_id="S1", paper_id="P0",
            reading=_reading(case, "P0", recipe, c0), recipe=recipe,
        )

    records = [
        Record(id="ink_A", role=ROLE_UNKNOWN_INK, scan_id="S1", paper_id="P0",
               reading=recorded, saturated_bands=saturated),
        Record(id="ink_B", role=ROLE_UNKNOWN_INK, scan_id="S1", paper_id="P0",
               reading=recorded, saturated_bands=saturated),
        card("card_1", Recipe((("T", 1),))),
        card("card_2", Recipe((("S", 1), ("T", 1)))),
    ]
    case.records = records
    expectation = {
        "expected_status": "necessarily_same",
        "true_calibration": c0.to_dict(),
        "true_recipe": r_true.to_dict(),
        "saturated_bands": list(saturated),
        "note": "若把饱和端 1.0 当作精确值，真实配方在 w1/w2 的预测 1.2 会被错误拒绝；"
                "删失不等式下真实配方相容，且 w3/w4 精确带仍唯一锁定 S×1。",
        "description": "前两带真实预测 1.2 超过量程 1.0，记录为饱和端 1.0 并带标记；"
                       "模型按 pred>=range_max-tol 的删失约束判定，真实配方与两处墨迹均成立。",
    }
    return case, expectation


# ---------------------------------------------------------------------------
# 噪声稳健性构造器（测试用，不单独落盘为固定场景）
# ---------------------------------------------------------------------------

def with_deterministic_noise(
    case: CaseData, seed: int = 20261202, amplitude: float = 1e-5
) -> CaseData:
    """给全部读数叠加确定性均匀微噪声，并放宽容差以匹配噪声量级。"""
    rng = random.Random(seed)
    new_records: List[Record] = []
    for rec in case.records:
        noisy = tuple(v + rng.uniform(-amplitude, amplitude) for v in rec.reading)
        new_records.append(replace(rec, reading=noisy))
    new_cfg = replace(case.config, tolerance=1e-4)
    return replace(case, config=new_cfg, records=new_records)


SCENARIO_BUILDERS: Dict[str, Callable[[], Tuple[CaseData, Dict[str, Any]]]] = {
    "same_recipe": scenario_same_recipe,
    "different_recipe": scenario_different_recipe,
    "metamer_possible_same": scenario_metamer_possible_same,
    "saturation_censored": scenario_saturation_censored,
    "contradiction_cards": scenario_contradiction_cards,
    "twist_switch_contradiction": scenario_twist_switch_contradiction,
    "twist_alias_flip": scenario_twist_alias_flip,
}

SCENARIO_NAMES: Tuple[str, ...] = tuple(SCENARIO_BUILDERS.keys())


def build_scenario(name: str) -> Tuple[CaseData, Dict[str, Any]]:
    if name not in SCENARIO_BUILDERS:
        raise KeyError(f"Unknown scenario {name!r}; choose from {SCENARIO_NAMES}")
    return SCENARIO_BUILDERS[name]()


def generate_all(out_dir: str | Path) -> Path:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    manifest: Dict[str, Any] = {"schema": "forensic-recipe-synthetic-manifest/1.0", "scenarios": {}}
    for name in SCENARIO_NAMES:
        case, expectation = build_scenario(name)
        path = save_case(case, out / f"{name}.json")
        manifest["scenarios"][name] = {
            "file": path.name,
            "expectation": expectation,
        }
    manifest_path = out / "manifest.json"
    with manifest_path.open("w", encoding="utf-8") as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    return manifest_path


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成全部本地合成案件 JSON 与 manifest")
    parser.add_argument("--out", default="data/synthetic", help="输出目录（默认 data/synthetic）")
    args = parser.parse_args(argv)
    manifest_path = generate_all(args.out)
    print(f"已生成 {len(SCENARIO_NAMES)} 个场景 -> {Path(args.out).resolve()}")
    print(f"manifest: {manifest_path.resolve()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

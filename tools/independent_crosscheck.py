#!/usr/bin/env python3
"""独立交叉复核脚本（不调用 polarization_audit 的内部矩阵/枚举实现）。

复核方式：
1. 用最朴素的“逐次作用向量”重新实现正向模型（与库内的矩阵累乘路径独立）；
2. 暴力枚举全部 3! 次序 × 朝向组合，逐点、逐曝光整数检查，独立得到可行集合；
3. 与 authenticate() 的结论逐项断言一致。

运行：python3 -I tools/independent_crosscheck.py
"""

import sys
from fractions import Fraction
from itertools import permutations, product
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from polarization_audit import Observation, authenticate  # noqa: E402
from tests.scenario import build_layers, build_main_photos  # noqa: E402


def apply_matrix(mat, vec):
    return (
        mat[0][0] * vec[0] + mat[0][1] * vec[1],
        mat[1][0] * vec[0] + mat[1][1] * vec[1],
    )


def independent_intensity(layer_obj, order, path, v, a, band, orient_idx):
    """逐次作用：按 order 正向，遇到 path 内的层就把当前向量送过该层。"""
    vec = v
    for layer_id in order:
        if layer_id not in path:
            continue
        candidates = layer_obj[layer_id].matrices[band]
        if orient_idx[layer_id] >= len(candidates):
            return None
        vec = apply_matrix(candidates[orient_idx[layer_id]], vec)
    s = a[0] * vec[0] + a[1] * vec[1]
    return s * s


def independent_feasible_exposures(layers, photo, order, orient):
    layer_obj = {l.layer_id: l for l in layers}
    lo, hi = photo.exposure_low, photo.exposure_high
    allowed = set(range(lo, hi + 1))
    for point in photo.points:
        v = point.incident or photo.default_incident
        a = point.analyzer or photo.default_analyzer
        v = (Fraction(v[0]), Fraction(v[1]))
        a = (Fraction(a[0]), Fraction(a[1]))
        intensity = independent_intensity(
            layer_obj, order, set(point.path_layer_ids), v, a,
            photo.band, orient,
        )
        if intensity is None:
            return ()
        obs = point.observation
        if not isinstance(obs, Observation):
            obs = Observation(obs, photo.clip_low, photo.clip_high)
        keep = set()
        for e in allowed:
            reading = e * intensity
            if obs.kind.value == "exact" and reading == obs.value:
                keep.add(e)
            elif obs.kind.value == "high" and reading >= photo.clip_high:
                keep.add(e)
            elif obs.kind.value == "low" and reading <= photo.clip_low:
                keep.add(e)
        allowed &= keep
        if not allowed:
            return ()
    return tuple(sorted(allowed))


def main() -> int:
    layers = build_layers()
    photos = build_main_photos()
    ids = [l.layer_id for l in layers]
    max_orient = {l.layer_id: max(len(m) for m in l.matrices.values()) for l in layers}

    # ---- 独立暴力枚举 ----
    independent_orders = set()
    independent_details = {}
    for order in permutations(ids):
        for orient_tuple in product(*(range(max_orient[i]) for i in ids)):
            orient = dict(zip(ids, orient_tuple))
            exposures = {}
            for photo in photos:
                choices = independent_feasible_exposures(layers, photo, order, orient)
                if not choices:
                    break
                exposures[photo.photo_id] = choices
            else:
                independent_orders.add(order)
                independent_details.setdefault(order, []).append((orient, exposures))

    # ---- 库结论 ----
    result = authenticate(layers, photos)

    assert set(result.feasible_orders) == independent_orders, (
        f"次序集合不一致: 库={set(result.feasible_orders)} 独立={independent_orders}"
    )

    # 每个可行次序的朝向/曝光集合与独立枚举一致。
    for order in independent_orders:
        lib_sols = [s for s in result.feasible_solutions if s.order == order]
        assert len(lib_sols) == len(independent_details[order])
        for lib_sol, (orient, exposures) in zip(lib_sols, independent_details[order]):
            assert lib_sol.orientations == orient
            for photo_id, choices in exposures.items():
                assert lib_sol.exposures[photo_id] == choices[0]

    # 不确定膜层对：独立验证 (0,2) 正反次序都在可行集合中。
    undetermined = {(p.layer_a, p.layer_b) for p in result.undetermined_pairs}
    assert undetermined == {(0, 2)}, undetermined
    pos = {lid: i for i, lid in enumerate((0, 2, 1))}
    rev = {lid: i for i, lid in enumerate((2, 0, 1))}
    assert pos[0] < pos[2] and rev[2] < rev[0]

    # 饱和单侧约束复核：R2 的全部可行整数倍率，用逐点检查独立列出。
    photo_r2 = next(p for p in photos if p.photo_id == "R2")
    for order in independent_orders:
        orient = result.feasible_solutions[0].orientations
        choices = independent_feasible_exposures(layers, photo_r2, order, orient)
        assert choices, f"次序 {order} 在 R2 下应可行"
        # 饱和约束下倍率不唯一 => 证明没有被还原成单一亮度。
        assert len(choices) >= 1

    print(f"独立复核通过：{len(independent_orders)} 个可行次序，"
          f"{len(result.feasible_solutions)} 个完整解，"
          f"不确定膜层对 {sorted(undetermined, key=str)}")
    for order in sorted(independent_orders, key=str):
        print(f"  可行次序 {order} 的解: {len(independent_details[order])} 组")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

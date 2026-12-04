"""测试共用工具。"""

import itertools

from benchmark_compare import BenchmarkModel, Observation, Witness


def feasible_d_via_constraints(model: BenchmarkModel, observations):
    """逐 d 调用模型的差分约束可行性判断，返回可行 d 的有序列表。"""
    observations = tuple(observations)
    model._base_edges_cache = model._all_edges(observations)
    return [
        d
        for d in range(model.diff_min, model.diff_max + 1)
        if model._feasible(d)
    ]


def brute_force_feasible_d(model: BenchmarkModel, observations):
    """完全枚举所有整数变量（仅适合小域），返回 ``(可行d列表, {d: Witness})``。

    大域实例请改用 :func:`feasible_d_via_constraints`。
    """
    observations = tuple(observations)
    b_span = model.baseline_max - model.baseline_min + 1
    o_span = model.offset_max - model.offset_min + 1
    d_span = model.diff_max - model.diff_min + 1
    total = (
        (b_span ** len(model.machine_ids))
        * (o_span ** len(model.round_ids))
        * d_span
    )
    if total > 200_000:
        raise AssertionError(
            f"暴力枚举规模 {total} 过大，请缩小测试域或使用约束版助手"
        )
    feasible = []
    witnesses = {}
    b_range = range(model.baseline_min, model.baseline_max + 1)
    o_range = range(model.offset_min, model.offset_max + 1)
    for d in range(model.diff_min, model.diff_max + 1):
        found = None
        for b_vals in itertools.product(b_range, repeat=len(model.machine_ids)):
            baselines = dict(zip(model.machine_ids, b_vals))
            for o_vals in itertools.product(o_range, repeat=len(model.round_ids)):
                offsets = dict(zip(model.round_ids, o_vals))
                ok = True
                for obs in observations:
                    t = (
                        baselines[obs.machine_id]
                        - offsets[obs.round_id]
                        + (d if obs.treatment else 0)
                    )
                    if not (obs.low <= t <= obs.high):
                        ok = False
                        break
                if ok:
                    found = Witness(d, baselines, offsets)
                    break
            if found is not None:
                break
        if found is not None:
            feasible.append(d)
            witnesses[d] = found
    return feasible, witnesses


def brute_force_expression_extrema(
    model: BenchmarkModel,
    observations,
    machine_id: str,
    round_id: str,
    treatment: bool,
):
    """完全枚举可行配置，求指定测量真实耗时 t 的 (最小值, 最大值)。"""
    observations = tuple(observations)
    b_range = range(model.baseline_min, model.baseline_max + 1)
    o_range = range(model.offset_min, model.offset_max + 1)
    t_min = None
    t_max = None
    for d in range(model.diff_min, model.diff_max + 1):
        for b_vals in itertools.product(b_range, repeat=len(model.machine_ids)):
            baselines = dict(zip(model.machine_ids, b_vals))
            for o_vals in itertools.product(o_range, repeat=len(model.round_ids)):
                offsets = dict(zip(model.round_ids, o_vals))
                ok = True
                for obs in observations:
                    t = (
                        baselines[obs.machine_id]
                        - offsets[obs.round_id]
                        + (d if obs.treatment else 0)
                    )
                    if not (obs.low <= t <= obs.high):
                        ok = False
                        break
                if not ok:
                    continue
                t = (
                    baselines[machine_id]
                    - offsets[round_id]
                    + (d if treatment else 0)
                )
                t_min = t if t_min is None else min(t_min, t)
                t_max = t if t_max is None else max(t_max, t)
    return t_min, t_max


def assert_witness_valid(test_case, model, witness, observations):
    """断言配置落在声明范围内且满足全部观测。"""
    for m in model.machine_ids:
        test_case.assertIn(
            witness.baselines[m],
            range(model.baseline_min, model.baseline_max + 1),
        )
    for r in model.round_ids:
        test_case.assertIn(
            witness.offsets[r], range(model.offset_min, model.offset_max + 1)
        )
    test_case.assertIn(witness.diff, range(model.diff_min, model.diff_max + 1))
    for obs in observations:
        t = witness.timing(obs.machine_id, obs.round_id, obs.treatment)
        test_case.assertGreaterEqual(t, obs.low)
        test_case.assertLessEqual(t, obs.high)

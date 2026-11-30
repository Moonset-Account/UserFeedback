"""独立交叉验证：朴素全枚举参考实现 vs 回溯求解器。

参考实现枚举每条边候选域内的每一个整数 MTU 赋值（合成数据刻意保持域很小），
逐记录、逐候选路径直接判断送达/拒绝/超时，收集：
  * 每条边在所有可行赋值下实际可取到的最小值/最大值；
  * 每条拒绝记录在所有可行赋值、所有可行路径选择下可能的故障边集合。
然后断言与 mtu_attribution.analyze 的结论完全一致。

运行：python3 -I crosscheck.py
"""
import itertools
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from mtu_attribution import (  # noqa: E402
    AttributionInput,
    Edge,
    Observation,
    Path,
    ProbeRecord,
    analyze,
)


def reference_solve(inp: AttributionInput):
    edge_ids = [e.edge_id for e in inp.edges]
    domains = [range(e.mtu_min, e.mtu_max + 1) for e in inp.edges]

    possible_min = {eid: None for eid in edge_ids}
    possible_max = {eid: None for eid in edge_ids}
    possible_faults = {
        r.record_id: set()
        for r in inp.records
        if r.observation is Observation.REJECTED
    }
    feasible_count = 0

    for assignment_tuple in itertools.product(*domains):
        assignment = dict(zip(edge_ids, assignment_tuple))
        if not _assignment_feasible(inp, assignment, possible_faults):
            continue
        feasible_count += 1
        for eid, value in assignment.items():
            if possible_min[eid] is None or value < possible_min[eid]:
                possible_min[eid] = value
            if possible_max[eid] is None or value > possible_max[eid]:
                possible_max[eid] = value
    return feasible_count, possible_min, possible_max, possible_faults


def _assignment_feasible(inp: AttributionInput, assignment, possible_faults):
    for record in inp.records:
        if record.observation is Observation.TIMEOUT:
            continue
        any_path_ok = False
        for path_id in record.candidate_path_ids:
            path = inp.path_map[path_id]
            sizes = path.effective_sizes(record.original_size)
            fits = [
                assignment[edge_id] >= size
                for edge_id, size in zip(path.edge_ids, sizes)
            ]
            if record.observation is Observation.DELIVERED:
                if all(fits):
                    any_path_ok = True
                    break
            else:  # REJECTED：至少一段严格装不下
                failing = [
                    edge_id
                    for edge_id, fit in zip(path.edge_ids, fits)
                    if not fit
                ]
                if failing:
                    any_path_ok = True
                    possible_faults[record.record_id].update(failing)
        if not any_path_ok:
            return False
    return True


def random_input(rng: random.Random) -> AttributionInput:
    n_edges = rng.randint(1, 4)
    edge_ids = [f"e{i}" for i in range(n_edges)]
    edges = []
    for eid in edge_ids:
        lo = rng.randint(900, 1100)
        hi = lo + rng.randint(0, 5)
        edges.append(Edge(eid, lo, hi))

    # 先枚举所有可能的边序列（不重复边、长度 1..min(3,n_edges)），再从中
    # 无放回采样，避免边很少时去重 while 退化成死循环。
    all_seqs: list[tuple[str, ...]] = []
    for length in range(1, min(3, n_edges) + 1):
        for combo in itertools.permutations(edge_ids, length):
            all_seqs.append(combo)
    rng.shuffle(all_seqs)
    n_paths = rng.randint(1, min(3, len(all_seqs)))
    paths = []
    for seq in all_seqs[:n_paths]:
        overheads = tuple(rng.choice([-40, -20, 0, 20, 40]) for _ in seq)
        paths.append(Path(f"path{len(paths)}", seq, overheads))

    n_records = rng.randint(1, 5)
    records = []
    for i in range(n_records):
        obs = rng.choice(
            [Observation.DELIVERED, Observation.REJECTED, Observation.TIMEOUT]
        )
        size = rng.randint(850, 1150)
        n_cand = rng.randint(1, len(paths))
        candidates = tuple(
            p.path_id for p in rng.sample(paths, n_cand)
        )
        records.append(ProbeRecord(f"rec{i}", obs, size, candidates))
    return AttributionInput(edges, paths, records)


def main() -> int:
    rng = random.Random(20261201)
    trials = 500
    consistent_trials = 0
    inconsistent_trials = 0
    for trial in range(trials):
        if trial % 25 == 0:
            print(f"progress {trial}/{trials}", flush=True)
        inp = random_input(rng)
        ref_count, ref_min, ref_max, ref_faults = reference_solve(inp)
        result = analyze(inp)

        if ref_count == 0:
            inconsistent_trials += 1
            assert not result.consistent, (
                f"trial {trial}: 参考实现无解但求解器报告一致"
            )
            assert result.feasible_scenarios == 0
            assert len(result.contradictions) >= 1
            # 每条矛盾都必须能从输入复算：证据有效尺寸与逐段开销一致。
            for contradiction in result.contradictions:
                for evidence in contradiction.evidence:
                    if evidence.kind == "domain":
                        continue
                    record = next(
                        r for r in inp.records if r.record_id == evidence.record_id
                    )
                    path = inp.path_map[evidence.path_id]
                    sizes = path.effective_sizes(record.original_size)
                    idx = path.edge_ids.index(evidence.edge_id)
                    assert sizes[idx] == evidence.effective_size, (
                        f"trial {trial}: 矛盾证据有效尺寸无法复算"
                    )
            continue

        consistent_trials += 1
        assert result.consistent, f"trial {trial}: 参考实现有解但求解器报告矛盾"
        solver_bounds = {b.edge_id: (b.mtu_min, b.mtu_max) for b in result.edge_bounds}
        for eid in ref_min:
            assert solver_bounds[eid] == (ref_min[eid], ref_max[eid]), (
                f"trial {trial} 边 {eid}: 求解器 {solver_bounds[eid]} "
                f"vs 参考 ({ref_min[eid]}, {ref_max[eid]})"
            )
        for fault in result.faults:
            solver_set = set(fault.possible_fault_edges)
            ref_set = ref_faults[fault.record_id]
            assert solver_set == ref_set, (
                f"trial {trial} 记录 {fault.record_id}: 故障边 "
                f"{solver_set} vs 参考 {ref_set}"
            )
            if len(ref_set) == 1:
                assert fault.unique_edge_id == next(iter(ref_set))
            else:
                assert fault.unique_edge_id is None

    print(
        f"交叉验证 {trials} 组随机合成数据全部通过："
        f"一致 {consistent_trials} 组，矛盾 {inconsistent_trials} 组。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

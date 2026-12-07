"""精确装箱规划（面向小实例）。

算法分两层：

1. 对每台机器，枚举其安装序列中每个层的全部版本组合（笛卡尔积），用
   :func:`simulate_machine` 得到逐步账本；凡是空间与下载约束都满足的序列，
   称为一个“机器选项”。每个选项声明它必须出现在盘上的制品支撑集
   ``support``（所选层版本 + 字典传递闭包）。
2. 全局盘内容 = 每台机器所选选项支撑集的并集；盘上总字节是并集中各制品
   字节之和（共享的字典/版本只计一次）。用 DFS + 可采纳下界 + 贪心初始
    incumbent 在“每台机器选一个选项”的组合上求最小并集成本。

若某台机器在全部目录制品可用时仍没有任何可行序列，则它是题面要求返回的
“不可行的机器”；此时仍对其余机器求最优共享盘，并附上不可行机器的诊断账本。
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field

from .model import (
    ArtifactKey,
    EnumerationLimitError,
    Instance,
    Machine,
    PlannerError,
    Variant,
)
from .simulator import (
    FAILURE_DOWNLOAD,
    FAILURE_EXISTING,
    FAILURE_SPACE,
    SimulationResult,
    simulate_machine,
)

DEFAULT_ENUMERATE_LIMIT = 500_000


@dataclass(frozen=True)
class MachineOption:
    """一台机器的一个可行版本选择序列及其盘上支撑集。"""

    machine_id: str
    variant_ids: tuple[str, ...]
    support: frozenset[ArtifactKey]
    support_cost: int
    result: SimulationResult

    def marginal_cost(self, union: frozenset[ArtifactKey], catalog) -> int:
        return sum(catalog.artifact_size(k) for k in self.support if k not in union)

    def support_sort_key(self) -> tuple[str, ...]:
        return tuple(sorted(f"{k[0]}:{k[1]}" for k in self.support))


@dataclass(frozen=True)
class MachineDiagnosis:
    """不可行机器的诊断：空间最优序列与下载最优序列等。"""

    machine_id: str
    reason: str
    message: str
    candidate_count: int
    space_best: SimulationResult
    download_best: SimulationResult


@dataclass(frozen=True)
class InfeasibleMachine:
    machine_id: str
    reason: str
    message: str
    diagnosis: MachineDiagnosis


@dataclass(frozen=True)
class DiskVariantEntry:
    layer_id: str
    variant: Variant


@dataclass(frozen=True)
class DiskPlan:
    """最小字节的单盘分发内容。"""

    variant_entries: tuple[DiskVariantEntry, ...]
    dictionary_ids: tuple[str, ...]
    dict_sizes: tuple[tuple[str, int], ...]
    total_bytes: int
    artifact_keys: frozenset[ArtifactKey]

    @property
    def variant_ids(self) -> tuple[str, ...]:
        return tuple(e.variant.id for e in self.variant_entries)

    def dictionary_size(self, dict_id: str) -> int:
        return dict(self.dict_sizes)[dict_id]

    def variants_for_layer(self, layer_id: str) -> tuple[Variant, ...]:
        return tuple(e.variant for e in self.variant_entries if e.layer_id == layer_id)


@dataclass
class MachineReport:
    """结果中每台机器对应的选择与逐步账本。"""

    machine: Machine
    option: MachineOption | None
    result: SimulationResult | None
    diagnosis: MachineDiagnosis | None = None

    @property
    def feasible(self) -> bool:
        return self.option is not None and self.result is not None and self.result.feasible


@dataclass(frozen=True)
class SolveStats:
    sequences_evaluated: int
    feasible_options: dict[str, int]
    dfs_nodes: int
    dfs_leaves: int
    dfs_pruned: int
    enumeration_limit: int | None


@dataclass
class PlanResult:
    """``build_plan`` 的完整结果。"""

    instance_name: str
    ok: bool
    plan: DiskPlan | None
    reports: dict[str, MachineReport]
    infeasible: tuple[InfeasibleMachine, ...]
    stats: SolveStats

    @property
    def infeasible_machine_ids(self) -> tuple[str, ...]:
        return tuple(x.machine_id for x in self.infeasible)

    def report(self, machine_id: str) -> MachineReport:
        return self.reports[machine_id]


def _sequence_count(machine: Machine, instance: Instance) -> int:
    total = 1
    for lid in machine.order:
        total *= len(instance.catalog.variants(lid))
    return total


def enumerate_machine_options(
    machine: Machine,
    instance: Instance,
    *,
    limit: int | None = DEFAULT_ENUMERATE_LIMIT,
) -> list[MachineOption]:
    """枚举一台机器的全部可行序列（仅返回满足空间+下载约束的选项）。"""
    catalog = instance.catalog
    count = _sequence_count(machine, instance)
    if limit is not None and count > limit:
        raise EnumerationLimitError(
            f"machine {machine.id}: 版本组合数 {count} 超过枚举上限 {limit}；"
            "题面约定小实例精确求解，请缩小实例或提高 limit"
        )

    option_lists = [catalog.variants(lid) for lid in machine.order]
    options: list[MachineOption] = []
    for combo in itertools.product(*option_lists):
        choices = {lid: v for lid, v in zip(machine.order, combo)}
        result = simulate_machine(machine, catalog, choices)
        if not result.feasible:
            continue
        support = result.required_artifacts
        cost = sum(catalog.artifact_size(k) for k in support)
        options.append(
            MachineOption(
                machine_id=machine.id,
                variant_ids=tuple(v.id for v in combo),
                support=support,
                support_cost=cost,
                result=result,
            )
        )
    return options


def diagnose_machine(
    machine: Machine,
    instance: Instance,
    *,
    limit: int | None = DEFAULT_ENUMERATE_LIMIT,
) -> MachineDiagnosis:
    """枚举全部序列，给出不可行原因与两条“最接近可行”的账本。"""
    catalog = instance.catalog
    count = _sequence_count(machine, instance)
    if limit is not None and count > limit:
        raise EnumerationLimitError(
            f"machine {machine.id}: 版本组合数 {count} 超过枚举上限 {limit}"
        )

    option_lists = [catalog.variants(lid) for lid in machine.order]
    results: list[SimulationResult] = []
    for combo in itertools.product(*option_lists):
        choices = {lid: v for lid, v in zip(machine.order, combo)}
        results.append(simulate_machine(machine, catalog, choices))

    space_best = min(results, key=lambda r: (r.max_peak, r.total_download))
    download_best = min(results, key=lambda r: (r.total_download, r.max_peak))

    base_fail = any(
        r.first_failure is not None and r.first_failure.code == FAILURE_EXISTING
        for r in results
    )
    space_any = any(r.space_fits for r in results)
    download_any = any(r.download_fits for r in results)

    if base_fail:
        reason = FAILURE_EXISTING
        message = (
            f"机器 {machine.id} 即使选择任意版本都无法装完：原有不可删除层的"
            f"展开占用 {space_best.base_existing_bytes} 字节已超过临时空间 "
            f"{machine.temp_space} 字节；必须减少既有层或增大临时空间。"
        )
    elif not space_any and not download_any:
        reason = "space_and_download"
        message = (
            f"机器 {machine.id} 在全部版本组合下都同时违反临时空间与下载上限："
            f"最小展开峰值 {space_best.max_peak} > {machine.temp_space}，"
            f"最小下载量 {download_best.total_download} > {machine.download_cap}。"
        )
    elif not space_any:
        reason = FAILURE_SPACE
        message = (
            f"机器 {machine.id} 在全部 {len(results)} 种版本组合下都无法满足临时空间："
            f"最小可能展开峰值 {space_best.max_peak} 字节 > 临时空间 "
            f"{machine.temp_space} 字节（参考账本见 space_best）。"
        )
    elif not download_any:
        reason = FAILURE_DOWNLOAD
        message = (
            f"机器 {machine.id} 在全部 {len(results)} 种版本组合下都无法满足下载上限："
            f"最小下载量 {download_best.total_download} 字节 > 下载上限 "
            f"{machine.download_cap} 字节（参考账本见 download_best）。"
        )
    else:
        reason = "constraint_conflict"
        message = (
            f"机器 {machine.id} 的空间可行选择与下载可行选择互不相交："
            f"空间最优序列峰值 {space_best.max_peak}、下载 "
            f"{space_best.total_download}；下载最优序列下载 "
            f"{download_best.total_download}、峰值 {download_best.max_peak}。"
            "需要放宽某一项约束或增加更优的压缩版本/字典。"
        )

    return MachineDiagnosis(
        machine_id=machine.id,
        reason=reason,
        message=message,
        candidate_count=len(results),
        space_best=space_best,
        download_best=download_best,
    )


def _build_disk_plan(instance: Instance, union: frozenset[ArtifactKey]) -> DiskPlan:
    catalog = instance.catalog
    variant_entries: list[DiskVariantEntry] = []
    dict_ids: set[str] = set()
    for key in sorted(union, key=lambda k: (k[0], k[1])):
        kind, ident = key
        if kind == "V":
            variant = catalog.get_variant(ident)
            variant_entries.append(
                DiskVariantEntry(layer_id=variant.layer, variant=variant)
            )
        elif kind == "D":
            dict_ids.add(ident)
        else:  # pragma: no cover - 防御
            raise PlannerError(f"未知制品键: {key!r}")
    # 按目录中层的出现顺序、层内版本顺序排列，输出稳定清单。
    layer_order = {lid: i for i, lid in enumerate(catalog.layer_ids)}
    variant_order = {
        (lid, v.id): i
        for lid, vs in ((lid, catalog.variants(lid)) for lid in catalog.layer_ids)
        for i, v in enumerate(vs)
    }
    variant_entries.sort(
        key=lambda e: (layer_order[e.layer_id], variant_order[(e.layer_id, e.variant.id)])
    )
    ordered_dicts = tuple(did for did in catalog.dictionary_ids if did in dict_ids)
    dict_sizes = tuple((did, catalog.dictionary(did).size) for did in ordered_dicts)
    total = sum(catalog.artifact_size(k) for k in union)
    return DiskPlan(
        variant_entries=tuple(variant_entries),
        dictionary_ids=ordered_dicts,
        dict_sizes=dict_sizes,
        total_bytes=total,
        artifact_keys=union,
    )


def _optimize_union(
    instance: Instance,
    solvable: list[tuple[Machine, list[MachineOption]]],
) -> tuple[tuple[MachineOption, ...], SolveStats]:
    """DFS + 分支限界求最小并集成本，返回每台机器选中的选项。"""
    catalog = instance.catalog
    # 选项少的机器先决策，利于尽早得到好的 incumbent。
    solvable = sorted(solvable, key=lambda mv: (len(mv[1]), mv[0].id))
    n = len(solvable)

    stats = SolveStats(
        sequences_evaluated=0,
        feasible_options={m.id: len(opts) for m, opts in solvable},
        dfs_nodes=0,
        dfs_leaves=0,
        dfs_pruned=0,
        enumeration_limit=DEFAULT_ENUMERATE_LIMIT,
    )
    nodes = leaves = pruned = 0

    # 贪心初始解：按 DFS 顺序逐台选择对当前并集边际成本最小的选项。
    greedy_union: set[ArtifactKey] = set()
    greedy_picks: list[MachineOption] = []
    for _m, opts in solvable:
        pick = min(
            opts,
            key=lambda o: (
                o.marginal_cost(frozenset(greedy_union), catalog),
                o.support_sort_key(),
            ),
        )
        greedy_picks.append(pick)
        greedy_union.update(pick.support)
    best_cost = sum(catalog.artifact_size(k) for k in greedy_union)
    best_picks: tuple[MachineOption, ...] = tuple(greedy_picks)

    def lower_bound(i: int, union: frozenset[ArtifactKey], current_cost: int) -> int:
        # 可采纳下界：对任一剩余机器 j，无论它选哪个选项，最终并集相对当前
        # union 至少要新增该机器的最小边际成本；最终并集包含每台机器的支撑集，
        # 故新增成本至少是这些最小边际中的最大值（不能求和——机器间会共享制品）。
        lb = current_cost
        for j in range(i, n):
            _m, opts = solvable[j]
            min_marginal = min(o.marginal_cost(union, catalog) for o in opts)
            lb = max(lb, current_cost + min_marginal)
        return lb

    def dfs(
        i: int,
        union: frozenset[ArtifactKey],
        current_cost: int,
        picks: list[MachineOption],
    ) -> None:
        nonlocal best_cost, best_picks, nodes, leaves, pruned
        nodes += 1
        # 成本沿路径单调不减；当前成本已不优于 incumbent 时无需继续。
        if current_cost >= best_cost:
            pruned += 1
            return
        if lower_bound(i, union, current_cost) >= best_cost:
            pruned += 1
            return
        if i == n:
            leaves += 1
            if current_cost < best_cost:
                best_cost = current_cost
                best_picks = tuple(picks)
            return

        _m, opts = solvable[i]
        ordered = sorted(
            opts,
            key=lambda o: (
                o.marginal_cost(union, catalog),
                o.support_cost,
                o.support_sort_key(),
            ),
        )
        for opt in ordered:
            added = opt.support - union
            if not added:
                new_cost = current_cost
            else:
                new_cost = current_cost + sum(catalog.artifact_size(k) for k in added)
            picks.append(opt)
            dfs(i + 1, union | opt.support, new_cost, picks)
            picks.pop()

    dfs(0, frozenset(), 0, [])

    final_stats = SolveStats(
        sequences_evaluated=stats.sequences_evaluated,
        feasible_options=stats.feasible_options,
        dfs_nodes=nodes,
        dfs_leaves=leaves,
        dfs_pruned=pruned,
        enumeration_limit=stats.enumeration_limit,
    )
    return best_picks, final_stats


def build_plan(
    instance: Instance,
    *,
    enumerate_limit: int | None = DEFAULT_ENUMERATE_LIMIT,
) -> PlanResult:
    """求解一个实例的最小字节共享单盘方案，并给出每台机器的逐步账本。

    若存在即使使用全部目录制品也无法装完的机器，结果中 ``ok=False``、
    ``infeasible`` 列出这些机器及诊断；``plan`` 与各机器账本仍覆盖其余可
    行机器（没有任何可行机器时 ``plan=None``）。
    """
    # Instance.__post_init__ 已做跨引用校验；这里再保证类型正确。
    if not isinstance(instance, Instance):
        raise PlannerError("build_plan 需要一个 Instance")

    total_sequences = 0
    solvable: list[tuple[Machine, list[MachineOption]]] = []
    reports: dict[str, MachineReport] = {}
    infeasible: list[InfeasibleMachine] = []

    for machine in instance.machines:
        count = _sequence_count(machine, instance)
        total_sequences += count
        options = enumerate_machine_options(machine, instance, limit=enumerate_limit)
        if options:
            solvable.append((machine, options))
            reports[machine.id] = MachineReport(machine=machine, option=None, result=None)
        else:
            diagnosis = diagnose_machine(machine, instance, limit=enumerate_limit)
            infeasible.append(
                InfeasibleMachine(
                    machine_id=machine.id,
                    reason=diagnosis.reason,
                    message=diagnosis.message,
                    diagnosis=diagnosis,
                )
            )
            # 不可行机器也返回一份逐步空间账：优先展示空间最优序列的账本。
            reports[machine.id] = MachineReport(
                machine=machine,
                option=None,
                result=diagnosis.space_best,
                diagnosis=diagnosis,
            )

    if not solvable:
        stats = SolveStats(
            sequences_evaluated=total_sequences,
            feasible_options={},
            dfs_nodes=0,
            dfs_leaves=0,
            dfs_pruned=0,
            enumeration_limit=enumerate_limit,
        )
        return PlanResult(
            instance_name=instance.name,
            ok=False,
            plan=None,
            reports=reports,
            infeasible=tuple(infeasible),
            stats=stats,
        )

    picks, opt_stats = _optimize_union(instance, solvable)
    # 用实际枚举数刷新统计（选项枚举阶段的总数在此补齐）。
    stats = SolveStats(
        sequences_evaluated=total_sequences,
        feasible_options=opt_stats.feasible_options,
        dfs_nodes=opt_stats.dfs_nodes,
        dfs_leaves=opt_stats.dfs_leaves,
        dfs_pruned=opt_stats.dfs_pruned,
        enumeration_limit=enumerate_limit,
    )

    union: frozenset[ArtifactKey] = frozenset().union(*(p.support for p in picks))
    plan = _build_disk_plan(instance, union)

    pick_by_machine = {p.machine_id: p for p in picks}
    for machine, _opts in solvable:
        opt = pick_by_machine[machine.id]
        reports[machine.id] = MachineReport(
            machine=machine,
            option=opt,
            result=opt.result,
        )

    return PlanResult(
        instance_name=instance.name,
        ok=len(infeasible) == 0,
        plan=plan,
        reports=reports,
        infeasible=tuple(infeasible),
        stats=stats,
    )

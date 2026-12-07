"""单台机器的逐步空间账模拟。

空间账口径（题面规则的确定性形式化）：

1. 机器的 ``temp_space`` 是安装工作区总容量。机器原有不可删除层按其展开大小
   形成“期初持续占用”，之后每装完一层，该层输出也转为持续占用。
2. 字典按“使用窗口”驻留：某字典（含字典依赖闭包）在序列中第一次被需要的步骤
   暂存进工作区，在最后一次被需要的步骤结束后释放；窗口内一直占用空间。
   这正是“释放无后续用途的字典后才能腾空间”的标准记账方式：不会提前释放
   后面还要用的字典，同一台机器上每个字典只从盘上读取/暂存一次。
3. 第 i 步展开某个层版本的峰值占用为::

       peak = 期初持续占用(既有层 + 之前各步已装输出)
            + 本步展开期间驻留字典字节数
            + 输入字节(版本 stored)
            + 输出字节(版本 output)

   即题面要求的“输入、输出和字典同时容纳”。
4. 下载上限按从盘上读取的字节计：每个安装步骤读取所选版本的 ``stored``；
   每个被用到的字典（含依赖闭包）读取一次其 ``size``。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

from .model import (
    ArtifactKey,
    Instance,
    LayerCatalog,
    Machine,
    Variant,
)

FAILURE_EXISTING = "existing_over_capacity"
FAILURE_SPACE = "temp_space"
FAILURE_DOWNLOAD = "download_cap"


@dataclass(frozen=True)
class Failure:
    """首个违约点的结构化描述。"""

    code: str
    message: str
    step: int | None = None
    peak: int | None = None
    capacity: int | None = None
    excess: int | None = None
    download: int | None = None
    download_cap: int | None = None


@dataclass(frozen=True)
class StepAccount:
    """一个安装步骤的完整空间账。"""

    index: int
    layer_id: str
    variant_id: str
    kind: str
    stored: int
    output: int
    dictionary_id: str | None
    dict_closure: tuple[str, ...]
    resident_dicts: tuple[str, ...]
    resident_dict_bytes: int
    persistent_before: int
    input_bytes: int
    output_bytes: int
    peak: int
    capacity: int
    space_fits: bool
    download_step_bytes: int
    download_cumulative: int
    loaded_dicts: tuple[str, ...]
    released_dicts: tuple[str, ...]
    persistent_after: int
    settled_occupancy: int

    @property
    def excess(self) -> int:
        return max(0, self.peak - self.capacity)


@dataclass(frozen=True)
class SimulationResult:
    """一台机器在给定版本选择序列下的完整账本与可行性结论。"""

    machine_id: str
    assignment: tuple[tuple[str, str], ...]
    steps: tuple[StepAccount, ...]
    used_dictionaries: frozenset[str]
    required_artifacts: frozenset[ArtifactKey]
    total_download: int
    download_cap: int
    download_fits: bool
    space_fits: bool
    feasible: bool
    max_peak: int
    min_headroom: int
    base_existing_bytes: int
    first_failure: Failure | None

    def step(self, index: int) -> StepAccount:
        return self.steps[index]


def _choices_to_sequence(
    machine: Machine,
    catalog: LayerCatalog,
    choices: Mapping[str, Variant],
) -> list[Variant]:
    seq: list[Variant] = []
    missing = [lid for lid in machine.order if lid not in choices]
    if missing:
        raise KeyError(f"machine {machine.id}: 缺少层版本选择: {missing}")
    for lid in machine.order:
        v = choices[lid]
        if not isinstance(v, Variant):
            raise TypeError(f"choices[{lid!r}] 必须是 Variant 实例")
        # 确认版本 id 属于目录，且确实挂在该层下。
        catalog.get_variant(v.id)
        if v.layer != lid:
            raise ValueError(
                f"machine {machine.id}: 层 {lid!r} 不能使用属于 {v.layer!r} 的版本 {v.id!r}"
            )
        seq.append(v)
    return seq


def simulate_machine(
    machine: Machine,
    catalog_or_instance: LayerCatalog | Instance,
    choices: Mapping[str, Variant] | Mapping[str, str],
) -> SimulationResult:
    """按 ``choices``（layer_id -> Variant 或 variant id）模拟一台机器。

    返回 :class:`SimulationResult`；任何容量违约都记录在逐步账本与
    ``first_failure`` 中，不抛异常（选择本身非法才抛异常）。
    """
    if isinstance(catalog_or_instance, Instance):
        catalog = catalog_or_instance.catalog
    else:
        catalog = catalog_or_instance

    # 允许传 layer_id -> variant_id 字符串。
    normalized: dict[str, Variant] = {}
    for lid, choice in choices.items():
        if isinstance(choice, Variant):
            normalized[lid] = choice
        else:
            normalized[lid] = catalog.get_variant(choice)
    variants = _choices_to_sequence(machine, catalog, normalized)

    base_existing = sum(catalog.layer_output(lid) for lid in machine.existing)

    # 字典使用集合与每步闭包。
    need_per_step: list[frozenset[str]] = []
    used_dicts: set[str] = set()
    required_artifacts: set[ArtifactKey] = {catalog.variant_key(v.id) for v in variants}
    for v in variants:
        if v.dictionary is None:
            need_per_step.append(frozenset())
            continue
        closure = catalog.dictionary_closure(v.dictionary)
        need_per_step.append(closure)
        used_dicts.update(closure)
        for did in closure:
            required_artifacts.add(catalog.dict_key(did))

    first_use: dict[str, int] = {}
    last_use: dict[str, int] = {}
    for i, closure in enumerate(need_per_step):
        for did in closure:
            first_use.setdefault(did, i)
            last_use[did] = i

    total_download = sum(v.stored for v in variants) + sum(
        catalog.dictionary(did).size for did in used_dicts
    )

    # 期初既有层就已超容量：没有任何安装步骤能挽回。
    if base_existing > machine.temp_space:
        failure = Failure(
            code=FAILURE_EXISTING,
            message=(
                f"机器 {machine.id}: 原有不可删除层占用 {base_existing} 字节，"
                f"已超过临时空间 {machine.temp_space} 字节"
            ),
            step=None,
            peak=base_existing,
            capacity=machine.temp_space,
            excess=base_existing - machine.temp_space,
        )
        return SimulationResult(
            machine_id=machine.id,
            assignment=tuple((lid, normalized[lid].id) for lid in machine.order),
            steps=(),
            used_dictionaries=frozenset(used_dicts),
            required_artifacts=frozenset(required_artifacts),
            total_download=total_download,
            download_cap=machine.download_cap,
            download_fits=total_download <= machine.download_cap,
            space_fits=False,
            feasible=False,
            max_peak=base_existing,
            min_headroom=machine.temp_space - base_existing,
            base_existing_bytes=base_existing,
            first_failure=failure,
        )

    steps: list[StepAccount] = []
    persistent = base_existing
    cumulative_download = 0
    max_peak = base_existing
    min_headroom = machine.temp_space - base_existing
    first_failure: Failure | None = None

    for i, (lid, v, closure) in enumerate(
        zip(machine.order, variants, need_per_step)
    ):
        active_dicts = tuple(
            sorted(
                did
                for did in used_dicts
                if first_use[did] <= i <= last_use[did]
            )
        )
        resident_bytes = sum(catalog.dictionary(did).size for did in active_dicts)

        loaded = tuple(
            sorted(did for did in closure if first_use[did] == i)
        )
        download_step = v.stored + sum(
            catalog.dictionary(did).size for did in loaded
        )
        cumulative_download += download_step

        peak = persistent + resident_bytes + v.stored + v.output
        space_fits = peak <= machine.temp_space
        max_peak = max(max_peak, peak)
        min_headroom = min(min_headroom, machine.temp_space - peak)

        released = tuple(sorted(did for did in used_dicts if last_use[did] == i))
        persistent_after = persistent + v.output
        # 步骤结束、释放本步到期字典后仍驻留的字典：必须是本步展开期间已驻留、
        # 且最后使用步骤晚于本步的字典（不能把未来才首次加载的字典算进来）。
        held_after = tuple(did for did in active_dicts if last_use[did] > i)
        settled = persistent_after + sum(
            catalog.dictionary(did).size for did in held_after
        )

        if not space_fits and first_failure is None:
            first_failure = Failure(
                code=FAILURE_SPACE,
                message=(
                    f"机器 {machine.id} 第 {i + 1} 步安装层 {lid} "
                    f"（版本 {v.id}）：展开峰值 {peak} 字节 "
                    f"= 持续占用 {persistent} + 驻留字典 {resident_bytes} "
                    f"({','.join(active_dicts) or '无'}) + 输入 {v.stored} "
                    f"+ 输出 {v.output}，超过临时空间 {machine.temp_space} "
                    f"（超出 {peak - machine.temp_space}）"
                ),
                step=i,
                peak=peak,
                capacity=machine.temp_space,
                excess=peak - machine.temp_space,
            )

        account = StepAccount(
            index=i,
            layer_id=lid,
            variant_id=v.id,
            kind=v.kind,
            stored=v.stored,
            output=v.output,
            dictionary_id=v.dictionary,
            dict_closure=tuple(sorted(closure)),
            resident_dicts=active_dicts,
            resident_dict_bytes=resident_bytes,
            persistent_before=persistent,
            input_bytes=v.stored,
            output_bytes=v.output,
            peak=peak,
            capacity=machine.temp_space,
            space_fits=space_fits,
            download_step_bytes=download_step,
            download_cumulative=cumulative_download,
            loaded_dicts=loaded,
            released_dicts=released,
            persistent_after=persistent_after,
            settled_occupancy=settled,
        )
        steps.append(account)
        persistent = persistent_after

    download_fits = total_download <= machine.download_cap
    if first_failure is None and not download_fits:
        first_failure = Failure(
            code=FAILURE_DOWNLOAD,
            message=(
                f"机器 {machine.id}: 总下载量 {total_download} 字节 "
                f"= 层版本输入 {sum(v.stored for v in variants)} + 字典 "
                f"{sum(catalog.dictionary(d).size for d in used_dicts)}，"
                f"超过下载上限 {machine.download_cap}（超出 "
                f"{total_download - machine.download_cap}）"
            ),
            step=None,
            download=total_download,
            download_cap=machine.download_cap,
            excess=total_download - machine.download_cap,
        )

    return SimulationResult(
        machine_id=machine.id,
        assignment=tuple((lid, normalized[lid].id) for lid in machine.order),
        steps=tuple(steps),
        used_dictionaries=frozenset(used_dicts),
        required_artifacts=frozenset(required_artifacts),
        total_download=total_download,
        download_cap=machine.download_cap,
        download_fits=download_fits,
        space_fits=all(s.space_fits for s in steps) if steps else base_existing <= machine.temp_space,
        feasible=space_fits_check(steps, download_fits, base_existing, machine.temp_space),
        max_peak=max_peak,
        min_headroom=min_headroom,
        base_existing_bytes=base_existing,
        first_failure=first_failure,
    )


def space_fits_check(
    steps: tuple[StepAccount, ...],
    download_fits: bool,
    base_existing: int,
    temp_space: int,
) -> bool:
    return (
        base_existing <= temp_space
        and all(s.space_fits for s in steps)
        and download_fits
    )

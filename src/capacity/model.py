"""数据模型与输入校验。

所有速率、需求、时长、价格都使用 :class:`fractions.Fraction` 精确表示，
全程不引入浮点数，保证有理比例的切分与对偶证明可以逐位核验。
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Mapping, Sequence

__all__ = ["Flow", "NetworkProblem", "as_fraction"]


def as_fraction(value, name: str) -> Fraction:
    """把输入转换为 ``Fraction``，拒绝会丢失精度的 float / bool。"""
    if isinstance(value, bool):
        # bool 是 int 的子类，显式拒绝以免语义混淆。
        raise TypeError(f"{name} 必须是 int / str / Fraction，不能是 bool")
    if isinstance(value, float):
        raise TypeError(f"{name} 必须是精确有理数（int / str / Fraction），不能是 float")
    if isinstance(value, Fraction):
        return value
    try:
        return Fraction(value)
    except (TypeError, ValueError) as exc:  # pragma: no cover - 防御性分支
        raise ValueError(f"{name} 无法解析为有理数: {value!r}") from exc


@dataclass(frozen=True)
class Flow:
    """一条流：名称、有理需求与经过的有向链路（按路径顺序）。"""

    name: str
    demand: Fraction
    path: tuple[str, ...]

    @classmethod
    def build(cls, name: str, demand, path: Sequence[str]) -> "Flow":
        if not isinstance(name, str) or not name:
            raise ValueError("流名称必须是非空字符串")
        d = as_fraction(demand, f"流 {name} 的需求")
        if d <= 0:
            raise ValueError(f"流 {name} 的需求必须为正有理数，收到 {d}")
        path_tuple = tuple(path)
        if not path_tuple:
            raise ValueError(f"流 {name} 的路径不能为空")
        if any(not isinstance(link, str) or not link for link in path_tuple):
            raise ValueError(f"流 {name} 的路径链路名称必须是非空字符串")
        if len(set(path_tuple)) != len(path_tuple):
            raise ValueError(f"流 {name} 的路径中存在重复链路: {path_tuple}")
        return cls(name=name, demand=d, path=path_tuple)


@dataclass(frozen=True)
class NetworkProblem:
    """一次容量求解的完整输入。

    attributes:
        links: 链路名 -> 独占时的有理速率
        flows: 流的有序集合（名称唯一）
        groups: 允许并发的链路组，每组是链路名元组（无序集合语义）
    """

    links: Mapping[str, Fraction]
    flows: tuple[Flow, ...]
    groups: tuple[tuple[str, ...], ...]

    @classmethod
    def build(
        cls,
        links: Mapping[str, object],
        flows: Sequence[Flow],
        groups: Sequence[Sequence[str]],
    ) -> "NetworkProblem":
        if not isinstance(links, Mapping) or not links:
            raise ValueError("links 必须是非空名称->速率映射")
        link_rates: dict[str, Fraction] = {}
        for name, rate in links.items():
            if not isinstance(name, str) or not name:
                raise ValueError("链路名称必须是非空字符串")
            r = as_fraction(rate, f"链路 {name} 的速率")
            if r <= 0:
                raise ValueError(f"链路 {name} 的速率必须为正有理数，收到 {r}")
            link_rates[name] = r

        flow_list = tuple(flows)
        if not flow_list:
            raise ValueError("flows 不能为空")
        seen_flow_names: set[str] = set()
        for flow in flow_list:
            if not isinstance(flow, Flow):
                raise TypeError("flows 中的元素必须是 Flow 实例（用 Flow.build 构造）")
            if flow.name in seen_flow_names:
                raise ValueError(f"流名称重复: {flow.name}")
            seen_flow_names.add(flow.name)
            unknown = [link for link in flow.path if link not in link_rates]
            if unknown:
                raise ValueError(f"流 {flow.name} 的路径引用了未知链路: {unknown}")

        group_list: list[tuple[str, ...]] = []
        for idx, group in enumerate(groups):
            members = tuple(group)
            if not members:
                raise ValueError(f"第 {idx} 个并发组为空")
            if any(not isinstance(link, str) or not link for link in members):
                raise ValueError(f"第 {idx} 个并发组的链路名称必须是非空字符串")
            unknown = [link for link in members if link not in link_rates]
            if unknown:
                raise ValueError(f"第 {idx} 个并发组引用了未知链路: {unknown}")
            if len(set(members)) != len(members):
                raise ValueError(f"第 {idx} 个并发组存在重复链路: {members}")
            group_list.append(members)

        return cls(links=dict(link_rates), flows=flow_list, groups=tuple(group_list))

    def link_set(self, group: tuple[str, ...]) -> frozenset[str]:
        return frozenset(group)

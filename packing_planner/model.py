"""领域模型与校验。

字节口径（整个模块统一使用“字节”整数，不做单位换算）：

* :class:`Variant.stored` —— 该层版本在分发盘上占用的字节数；展开时它同时是
  进入临时空间的“输入”字节数。
* :class:`Variant.output` —— 展开后得到的镜像层字节数（同一层的所有版本展开结果
  相同，因此校验要求同层各版本 ``output`` 一致）。
* :class:`Dictionary.size` —— 字典在盘上的字节数，也是它被暂存进临时空间后的
  驻留字节数。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping

ORIGINAL = "original"
DICT_COMPRESSED = "dict"

# 盘上制品的全局键：("V", variant_id) 表示一个层版本；("D", dict_id) 表示一个字典。
ArtifactKey = tuple[str, str]


class PlannerError(ValueError):
    """模块内所有可预期错误的基类。"""


class CatalogError(PlannerError):
    """目录（层/版本/字典/依赖）定义非法。"""


class InstanceValidationError(PlannerError):
    """实例（机器引用、容量参数等）非法。"""


class EnumerationLimitError(PlannerError):
    """小实例枚举上限被超过（题面要求的是小实例精确规划）。"""


def _is_nonneg_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_positive_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


@dataclass(frozen=True)
class Variant:
    """一个镜像层的某个分发版本。"""

    id: str
    layer: str
    kind: str
    stored: int
    output: int
    dictionary: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id:
            raise CatalogError("variant.id 必须是非空字符串")
        if not isinstance(self.layer, str) or not self.layer:
            raise CatalogError(f"variant {self.id}: layer 必须是非空字符串")
        if self.kind not in (ORIGINAL, DICT_COMPRESSED):
            raise CatalogError(
                f"variant {self.id}: kind 必须是 {ORIGINAL!r} 或 {DICT_COMPRESSED!r}"
            )
        if not _is_positive_int(self.stored):
            raise CatalogError(f"variant {self.id}: stored 必须是正整数字节数")
        if not _is_positive_int(self.output):
            raise CatalogError(f"variant {self.id}: output 必须是正整数字节数")
        if self.kind == ORIGINAL and self.dictionary is not None:
            raise CatalogError(f"variant {self.id}: 原始版不能指定字典")
        if self.kind == DICT_COMPRESSED and (
            not isinstance(self.dictionary, str) or not self.dictionary
        ):
            raise CatalogError(f"variant {self.id}: 字典压缩版必须指定 dictionary id")

    @property
    def is_dict_compressed(self) -> bool:
        return self.kind == DICT_COMPRESSED


@dataclass(frozen=True)
class Dictionary:
    """一个字典制品；``requires`` 是它自身依赖的其他字典 id（DAG）。"""

    id: str
    size: int
    requires: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id:
            raise CatalogError("dictionary.id 必须是非空字符串")
        if not _is_positive_int(self.size):
            raise CatalogError(f"dictionary {self.id}: size 必须是正整数字节数")
        if not isinstance(self.requires, tuple) or not all(
            isinstance(x, str) and x for x in self.requires
        ):
            raise CatalogError(f"dictionary {self.id}: requires 必须是非空字符串元组")
        if self.id in self.requires:
            raise CatalogError(f"dictionary {self.id}: 不能依赖自身")


class LayerCatalog:
    """层版本目录与字典目录，带引用/依赖完整性校验。"""

    def __init__(
        self,
        variants_by_layer: Mapping[str, tuple[Variant, ...] | list[Variant]],
        dictionaries: Mapping[str, Dictionary] | None = None,
    ) -> None:
        layers: dict[str, tuple[Variant, ...]] = {}
        seen_variant_ids: set[str] = set()
        for layer_id, variants in variants_by_layer.items():
            if not isinstance(layer_id, str) or not layer_id:
                raise CatalogError("layer id 必须是非空字符串")
            vtuple = tuple(variants)
            if not vtuple:
                raise CatalogError(f"layer {layer_id}: 至少需要一个版本")
            for v in vtuple:
                if not isinstance(v, Variant):
                    raise CatalogError(f"layer {layer_id}: 版本必须是 Variant 实例")
                if v.layer != layer_id:
                    raise CatalogError(
                        f"variant {v.id} 声明属于 layer {v.layer!r}，"
                        f"却被放在 layer {layer_id!r} 下"
                    )
                if v.id in seen_variant_ids:
                    raise CatalogError(f"variant id 重复: {v.id}")
                seen_variant_ids.add(v.id)
            outputs = {v.output for v in vtuple}
            if len(outputs) != 1:
                raise CatalogError(
                    f"layer {layer_id}: 同一层所有版本的 output（展开大小）必须一致"
                )
            if not any(v.kind == ORIGINAL for v in vtuple):
                raise CatalogError(f"layer {layer_id}: 必须包含一个原始版（kind=original）")
            layers[layer_id] = vtuple

        dicts: dict[str, Dictionary] = dict(dictionaries or {})
        for did, d in dicts.items():
            if not isinstance(d, Dictionary) or d.id != did:
                raise CatalogError(f"dictionaries 映射的键必须与 Dictionary.id 一致: {did!r}")

        # 引用完整性：压缩版引用的字典必须存在。
        for layer_id, vtuple in layers.items():
            for v in vtuple:
                if v.dictionary is not None and v.dictionary not in dicts:
                    raise CatalogError(
                        f"variant {v.id}: 引用了不存在的字典 {v.dictionary!r}"
                    )

        # 字典依赖完整性 + 无环。
        for did, d in dicts.items():
            for req in d.requires:
                if req not in dicts:
                    raise CatalogError(
                        f"dictionary {did}: 依赖了不存在的字典 {req!r}"
                    )
        self._check_dag(dicts)

        self._layers = layers
        self._dictionaries = dicts
        self._closure_cache: dict[str, frozenset[str]] = {}

    @staticmethod
    def _check_dag(dicts: Mapping[str, Dictionary]) -> None:
        WHITE, GRAY, BLACK = 0, 1, 2
        color = {did: WHITE for did in dicts}

        def visit(node: str, stack: list[str]) -> None:
            color[node] = GRAY
            for req in dicts[node].requires:
                if color[req] == GRAY:
                    cycle = " -> ".join(stack + [req])
                    raise CatalogError(f"字典依赖存在环: {cycle}")
                if color[req] == WHITE:
                    visit(req, stack + [req])
            color[node] = BLACK

        for did in dicts:
            if color[did] == WHITE:
                visit(did, [did])

    @property
    def layer_ids(self) -> tuple[str, ...]:
        return tuple(self._layers)

    @property
    def dictionary_ids(self) -> tuple[str, ...]:
        return tuple(self._dictionaries)

    def variants(self, layer_id: str) -> tuple[Variant, ...]:
        try:
            return self._layers[layer_id]
        except KeyError as exc:
            raise CatalogError(f"未知镜像层: {layer_id!r}") from exc

    def get_variant(self, variant_id: str) -> Variant:
        for vtuple in self._layers.values():
            for v in vtuple:
                if v.id == variant_id:
                    return v
        raise CatalogError(f"未知层版本 id: {variant_id!r}")

    def original_variant(self, layer_id: str) -> Variant:
        for v in self._layers[layer_id]:
            if v.kind == ORIGINAL:
                return v
        raise CatalogError(f"layer {layer_id}: 没有原始版")  # 构造时已保证

    def layer_output(self, layer_id: str) -> int:
        return self._layers[layer_id][0].output

    def dictionary(self, dict_id: str) -> Dictionary:
        try:
            return self._dictionaries[dict_id]
        except KeyError as exc:
            raise CatalogError(f"未知字典: {dict_id!r}") from exc

    def dictionary_closure(self, dict_id: str) -> frozenset[str]:
        """返回 ``dict_id`` 及其全部（传递）依赖字典 id 的集合。"""
        if dict_id in self._closure_cache:
            return self._closure_cache[dict_id]
        if dict_id not in self._dictionaries:
            raise CatalogError(f"未知字典: {dict_id!r}")
        seen: set[str] = set()
        stack = [dict_id]
        while stack:
            cur = stack.pop()
            if cur in seen:
                continue
            seen.add(cur)
            stack.extend(self._dictionaries[cur].requires)
        result = frozenset(seen)
        self._closure_cache[dict_id] = result
        return result

    def closure_load_order(self, dict_id: str) -> tuple[str, ...]:
        """依赖在前、被依赖者在后的加载顺序（用于账面上的事件顺序）。"""
        order: list[str] = []
        visited: set[str] = set()

        def walk(cur: str) -> None:
            if cur in visited:
                return
            visited.add(cur)
            for req in self._dictionaries[cur].requires:
                walk(req)
            order.append(cur)

        walk(dict_id)
        return tuple(order)

    def artifact_size(self, key: ArtifactKey) -> int:
        kind, ident = key
        if kind == "V":
            return self.get_variant(ident).stored
        if kind == "D":
            return self.dictionary(ident).size
        raise PlannerError(f"未知制品键: {key!r}")

    def variant_key(self, variant_id: str) -> ArtifactKey:
        self.get_variant(variant_id)
        return ("V", variant_id)

    def dict_key(self, dict_id: str) -> ArtifactKey:
        self.dictionary(dict_id)
        return ("D", dict_id)


@dataclass(frozen=True)
class Machine:
    """一台边缘机的安装约束。

    ``order`` 是需要从分发盘安装的层 id 序列（每个层在序列中出现一次）；
    ``existing`` 是机器上原有、不可删除的层 id，其展开大小按目录中该层的
    ``output`` 计入持续占用。
    """

    id: str
    order: tuple[str, ...]
    temp_space: int
    download_cap: int
    existing: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.id, str) or not self.id:
            raise InstanceValidationError("machine.id 必须是非空字符串")
        if not isinstance(self.order, tuple) or not all(
            isinstance(x, str) and x for x in self.order
        ):
            raise InstanceValidationError(f"machine {self.id}: order 必须是非空字符串元组")
        if len(set(self.order)) != len(self.order):
            raise InstanceValidationError(f"machine {self.id}: order 中层不能重复")
        if not isinstance(self.existing, tuple) or not all(
            isinstance(x, str) and x for x in self.existing
        ):
            raise InstanceValidationError(f"machine {self.id}: existing 必须是字符串元组")
        if len(set(self.existing)) != len(self.existing):
            raise InstanceValidationError(f"machine {self.id}: existing 中层不能重复")
        overlap = set(self.order) & set(self.existing)
        if overlap:
            raise InstanceValidationError(
                f"machine {self.id}: 层 {sorted(overlap)} 同时出现在 order 与 existing 中"
            )
        if not _is_nonneg_int(self.temp_space):
            raise InstanceValidationError(f"machine {self.id}: temp_space 必须是非负整数")
        if not _is_nonneg_int(self.download_cap):
            raise InstanceValidationError(f"machine {self.id}: download_cap 必须是非负整数")


@dataclass(frozen=True)
class Instance:
    """一个完整规划实例：共享目录 + 多台机器。"""

    catalog: LayerCatalog
    machines: tuple[Machine, ...]
    name: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.catalog, LayerCatalog):
            raise InstanceValidationError("instance.catalog 必须是 LayerCatalog")
        if not isinstance(self.machines, tuple) or not all(
            isinstance(m, Machine) for m in self.machines
        ):
            raise InstanceValidationError("instance.machines 必须是 Machine 元组")
        ids = [m.id for m in self.machines]
        if len(set(ids)) != len(ids):
            raise InstanceValidationError(f"机器 id 重复: {ids}")
        for m in self.machines:
            for lid in (*m.order, *m.existing):
                if lid not in self.catalog.layer_ids:
                    raise InstanceValidationError(
                        f"machine {m.id}: 引用了目录中不存在的层 {lid!r}"
                    )

    def machine(self, machine_id: str) -> Machine:
        for m in self.machines:
            if m.id == machine_id:
                return m
        raise InstanceValidationError(f"未知机器: {machine_id!r}")

    def needed_layer_ids(self) -> tuple[str, ...]:
        """所有机器 order 中出现的层（即盘上至少需要一个版本的层）。"""
        seen: list[str] = []
        for m in self.machines:
            for lid in m.order:
                if lid not in seen:
                    seen.append(lid)
        return tuple(seen)

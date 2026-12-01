"""材料分配器: 在所有参与方之间协调同编号材料与实例的绑定。"""

from __future__ import annotations

from typing import Dict, List, Optional, Sequence

from prepmats.exceptions import ReplayError, UnknownInstanceError, WorkbenchError
from prepmats.store import MaterialState, PartyStore


class Allocator:
    """协调多方的材料分配。

    不变量
    ------
    * 同一份材料 (同一 material_id) 在所有方处绑定同一个实例;
    * 每个活跃实例至多绑定一份材料;
    * 不同实例 (即便乘法内容相同) 绑定不同材料;
    * 材料必须被所有参与方持有、承诺核对通过且当前可用, 才能预留。
    """

    def __init__(self, stores: Sequence[PartyStore]):
        if not stores:
            raise WorkbenchError("至少需要一个参与方")
        self.stores: Dict[str, PartyStore] = {s.party: s for s in stores}
        if len(self.stores) != len(stores):
            raise WorkbenchError("参与方名称重复")
        self.party_names: List[str] = [s.party for s in stores]
        # instance_id -> material_id
        self.bindings: Dict[str, int] = {}
        # material_id -> instance_id (跨实例重用拦截的关键索引)
        self.material_owner: Dict[int, str] = {}

    # ------------------------------------------------------------------
    # 资格判断
    # ------------------------------------------------------------------
    def eligible_materials(self) -> List[int]:
        """所有方都持有、承诺可核对、且当前都处于 AVAILABLE 的材料编号。"""
        common: Optional[set[int]] = None
        for store in self.stores.values():
            avail = {
                mid
                for mid in store.held_ids()
                if store.state_of(mid) == MaterialState.AVAILABLE
            }
            common = avail if common is None else common & avail
        assert common is not None
        return sorted(common)

    def _check_all_hold(self, material_id: int) -> None:
        for party, store in self.stores.items():
            if not store.holds(material_id):
                raise WorkbenchError(
                    f"材料 {material_id} 未被参与方 {party!r} 持有"
                )
            store.verify_commitment(material_id)

    # ------------------------------------------------------------------
    # 绑定与预留
    # ------------------------------------------------------------------
    def bind(self, instance_id: str, material_id: int) -> int:
        """为实例显式绑定并预留材料 (所有方同步迁移到 RESERVED)。"""
        if instance_id in self.bindings:
            if self.bindings[instance_id] == material_id:
                return material_id  # 幂等: 重复绑定同一材料
            raise ReplayError(
                f"实例 {instance_id!r} 已绑定材料 {self.bindings[instance_id]}, "
                f"不能改派为 {material_id}"
            )
        owner = self.material_owner.get(material_id)
        if owner is not None and owner != instance_id:
            # 内容相同但实例编号不同的乘法必须拿到不同材料。
            raise ReplayError(
                f"材料 {material_id} 已分配给实例 {owner!r}, "
                f"拒绝跨实例重用于 {instance_id!r}"
            )
        self._check_all_hold(material_id)
        for store in self.stores.values():
            store.reserve(material_id, instance_id)
        self.bindings[instance_id] = material_id
        self.material_owner[material_id] = instance_id
        return material_id

    def reserve_next(self, instance_id: str) -> int:
        """从合格材料中确定性选取最小编号绑定给实例。"""
        if instance_id in self.bindings:
            raise WorkbenchError(f"实例 {instance_id!r} 已有预留材料")
        eligible = self.eligible_materials()
        if not eligible:
            raise WorkbenchError(
                f"没有所有参与方均可用的材料来服务实例 {instance_id!r}"
            )
        return self.bind(instance_id, eligible[0])

    def material_for(self, instance_id: str) -> int:
        if instance_id not in self.bindings:
            raise UnknownInstanceError(f"实例 {instance_id!r} 尚未预留材料")
        return self.bindings[instance_id]

    def is_bound(self, instance_id: str) -> bool:
        return instance_id in self.bindings

    # ------------------------------------------------------------------
    # 生命周期推进 (所有方同步)
    # ------------------------------------------------------------------
    def lock(self, instance_id: str) -> None:
        material_id = self.material_for(instance_id)
        for store in self.stores.values():
            store.lock(material_id)

    def consume(self, instance_id: str) -> None:
        material_id = self.material_for(instance_id)
        for store in self.stores.values():
            store.consume(material_id)

    def release(self, instance_id: str) -> int:
        """撤销预留并回收材料 (调用方需先确认没有任何一方发出过消息)。"""
        material_id = self.material_for(instance_id)
        for store in self.stores.values():
            store.release(material_id)
        self.bindings.pop(instance_id, None)
        self.material_owner.pop(material_id, None)
        return material_id

    # ------------------------------------------------------------------
    # 事件重放支持
    # ------------------------------------------------------------------
    def replay_binding(self, instance_id: str, material_id: int) -> None:
        """日志重放: 校验后重建内存索引 (材料状态由事件本身重建)。"""
        owner = self.material_owner.get(material_id)
        if owner is not None and owner != instance_id:
            raise ReplayError(
                f"重放冲突: 材料 {material_id} 同时属于 {owner!r} 与 "
                f"{instance_id!r}"
            )
        existing = self.bindings.get(instance_id)
        if existing is not None and existing != material_id:
            raise ReplayError(
                f"重放冲突: 实例 {instance_id!r} 同时绑定 {existing} 与 "
                f"{material_id}"
            )
        self.bindings[instance_id] = material_id
        self.material_owner[material_id] = instance_id
        for store in self.stores.values():
            store.force_binding(material_id, instance_id)

    def replay_drop_binding(self, instance_id: str, material_id: int) -> None:
        self.bindings.pop(instance_id, None)
        self.material_owner.pop(material_id, None)

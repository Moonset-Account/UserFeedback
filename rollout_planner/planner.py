"""有状态服务容器换版的离散时间（按“拍”）发布规划器。

模型
----
每个数据卷/副本在换版过程中经历五个状态：

    LEGACY  旧副本在旧节点上读写服务（RW，占 1 槽，可服务）
    WARM    新副本在某节点上只读预热（RO，占 1 槽，不可服务），
            旧副本仍在原节点 RW 服务（该卷仍可服务）；
            预热槽在整个等待期间持续占用
    WAIT    预热完成，等待旧副本退出（RO 挂载保留，仍占 1 槽，
            旧副本继续 RW 服务，故该卷仍可服务）
    SWITCH  旧副本已退出，新副本独占转为写入（占 1 槽，不可服务）
    SERVE   新版副本读写服务（RW，占 1 槽，可服务）

约束：
  * 同一数据卷任一时刻至多一个节点持有 RW 挂载；旧 RW 在切换拍释放，
    新 RW 在同一拍接管（同一卷 RO 预热挂载与旧 RW 可并存）。
  * 每节点占用槽数不得超过其槽位数；预热（WARM）与等待（WAIT）期间
    槽位始终不释放。
  * 每拍动作执行后，可服务副本数不得低于 ``min_servable``。
  * 新副本必须先完成只读预热才能切换；``preheat=0`` 的卷允许在同一拍
    启动预热并立即切换（占用同拍槽位）。
  * 只有标记 ``runs_new`` 的节点能承载新副本；``runs_old`` 的节点
    承载初始旧副本；同一节点可同时具备两种能力。

规划器对小规模输入使用分支限界 DFS（含记忆化）搜索最小完成拍数，
并返回每拍的节点占用、卷挂载与可服务清单。无解时返回最早一拍上
第一个无法满足的容量/可服务性约束。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple


class MountMode:
    """卷在某一节点上的挂载方式。"""

    RW = "rw"                     # 独占读写
    RO = "ro"                     # 只读预热
    SWITCHING = "switching"       # 独占切换中（转为写入）


class VolumeState:
    """副本换版状态机。"""

    LEGACY = "legacy"
    WARM = "warm"
    WAIT = "wait"
    SWITCH = "switch"
    SERVE = "serve"


# 旧副本仍在服务（卷可服务）的状态
_OLD_SERVING = (VolumeState.LEGACY, VolumeState.WARM, VolumeState.WAIT)
_TIMED = (VolumeState.WARM, VolumeState.SWITCH)


# ---------------------------------------------------------------------------
# 输入校验
# ---------------------------------------------------------------------------

def _validate_inputs(
    nodes: List[dict],
    volumes: List[dict],
    min_servable: int,
) -> Tuple[Dict[str, dict], Dict[str, dict]]:
    if not isinstance(nodes, list) or not nodes:
        raise ValueError("nodes 必须是非空列表")
    if not isinstance(volumes, list) or not volumes:
        raise ValueError("volumes 必须是非空列表")
    if not isinstance(min_servable, int) or min_servable < 1:
        raise ValueError("min_servable 必须是 >=1 的整数")

    node_map: Dict[str, dict] = {}
    for n in nodes:
        nid = n.get("id")
        if not isinstance(nid, str) or not nid:
            raise ValueError("节点 id 必须是非空字符串")
        if nid in node_map:
            raise ValueError(f"节点 id 重复: {nid}")
        slots = n.get("slots")
        if not isinstance(slots, int) or slots < 1:
            raise ValueError(f"节点 {nid} 的 slots 必须是 >=1 的整数")
        runs_old = bool(n.get("runs_old", False))
        runs_new = bool(n.get("runs_new", False))
        if not (runs_old or runs_new):
            raise ValueError(f"节点 {nid} 既不能跑旧版也不能跑新版")
        node_map[nid] = {
            "id": nid,
            "slots": slots,
            "runs_old": runs_old,
            "runs_new": runs_new,
        }

    vol_map: Dict[str, dict] = {}
    for v in volumes:
        vid = v.get("id")
        if not isinstance(vid, str) or not vid:
            raise ValueError("卷 id 必须是非空字符串")
        if vid in vol_map:
            raise ValueError(f"卷 id 重复: {vid}")
        old_node = v.get("old_node")
        if old_node is not None and old_node not in node_map:
            raise ValueError(f"卷 {vid} 的 old_node 未知: {old_node}")
        preheat = v.get("preheat", 0)
        switch = v.get("switch", 0)
        if not isinstance(preheat, int) or preheat < 0:
            raise ValueError(f"卷 {vid} 的 preheat 必须是 >=0 的整数")
        if not isinstance(switch, int) or switch < 0:
            raise ValueError(f"卷 {vid} 的 switch 必须是 >=0 的整数")
        vol_map[vid] = {
            "id": vid,
            "old_node": old_node,
            "preheat": preheat,
            "switch": switch,
        }

    if min_servable > len(vol_map):
        raise ValueError("min_servable 不能超过副本总数")
    return node_map, vol_map


# ---------------------------------------------------------------------------
# 诊断（第一个无法满足的约束）
# ---------------------------------------------------------------------------

@dataclass
class _Diagnosis:
    tick: int
    kind: str          # "slots" | "min_servable" | "placement"
    node_id: Optional[str]
    detail: str
    action: Optional[dict]

    def as_dict(self) -> dict:
        return {
            "tick": self.tick,
            "kind": self.kind,
            "node_id": self.node_id,
            "detail": self.detail,
            "action": self.action,
        }


def _countdown(states: dict) -> None:
    """对 WARM/SWITCH 状态推进一拍，零耗时立即完成。"""
    for st in states.values():
        if st["phase"] not in _TIMED:
            continue
        if st["remaining"] <= 0:
            st["phase"] = (
                VolumeState.WAIT if st["phase"] == VolumeState.WARM
                else VolumeState.SERVE
            )
            continue
        st["remaining"] -= 1
        if st["remaining"] == 0:
            st["phase"] = (
                VolumeState.WAIT if st["phase"] == VolumeState.WARM
                else VolumeState.SERVE
            )


# ---------------------------------------------------------------------------
# 规划器
# ---------------------------------------------------------------------------

class _Solver:
    def __init__(
        self,
        node_map: Dict[str, dict],
        vol_map: Dict[str, dict],
        min_servable: int,
    ) -> None:
        self.nodes = node_map
        self.vols = vol_map
        self.min_servable = min_servable
        self.R = len(vol_map)

        # 初始槽位占用：旧副本占其所在旧节点的槽
        self.initial_occ: Dict[str, int] = {nid: 0 for nid in node_map}
        for v in vol_map.values():
            if v["old_node"] is not None:
                self.initial_occ[v["old_node"]] += 1

        # 可承载新副本的节点（固定顺序，保证结果可复现）
        self.new_nodes = sorted(
            nid for nid, n in node_map.items() if n["runs_new"]
        )

        self.best_makespan: Optional[int] = None
        self.best_path: Optional[List[Tuple[dict, dict, dict]]] = None
        # 状态 -> 最早到达该状态的拍；同状态更晚到达的分支不可能更优
        self.best_tick: Dict[tuple, int] = {}
        # 按拍记录最早出现的约束失败
        self.first_diag: Dict[int, _Diagnosis] = {}

    # -- 诊断记录 ---------------------------------------------------------

    def _record(self, diag: _Diagnosis) -> None:
        # 内部 DFS 从 tick=0 决策第一个动作拍；对外时间线动作拍从 1 起，
        # 故动态约束失败的拍号统一 +1。静态预检的诊断直接构造 tick=0，
        # 不经过本方法。
        diag.tick += 1
        cur = self.first_diag.get(diag.tick)
        if cur is None:
            self.first_diag[diag.tick] = diag

    def _earliest_diagnosis(self) -> Optional[_Diagnosis]:
        if not self.first_diag:
            return None
        return self.first_diag[min(self.first_diag)]

    # -- 状态辅助 ---------------------------------------------------------

    @staticmethod
    def _state_key(states: dict) -> tuple:
        # 槽位占用完全由状态决定（LEGACY 占 old_node，其余占 target），
        # 因此键中无需另存占用；也不含 tick：同一状态更早到达必然占优。
        return tuple(sorted(
            (vid, st["phase"], st["target"], st["remaining"])
            for vid, st in states.items()
        ))

    def _servable(self, states: dict, down: Optional[set] = None) -> int:
        down = down or set()
        total = 0
        for vid, st in states.items():
            if vid in down:
                continue
            if st["phase"] in _OLD_SERVING or st["phase"] == VolumeState.SERVE:
                total += 1
        return total

    def _servable_after_cuts(
        self,
        advanced: dict,
        normal_cuts: List[str],
        instant_cuts: List[str],
    ) -> int:
        """动作落地后的可服务副本数。

        普通切换/即时切换中，switch=0 的卷在动作拍内即进入 SERVE，
        仍计入可服务；switch>0 的卷本拍处于 SWITCH，不可服务。
        """
        down = set()
        for vid in normal_cuts:
            if self.vols[vid]["switch"] > 0:
                down.add(vid)
        for vid in instant_cuts:
            if self.vols[vid]["switch"] > 0:
                down.add(vid)
        return self._servable(advanced, down)

    def _lower_bound(self, states: dict, tick: int) -> int:
        """到达全 SERVE 的拍数下界（tick 为当前拍编号）。

        状态是“当前拍入口倒计时之后、动作之前”的快照，remaining 表示
        还需多少次未来倒计时：
          WARM(remaining=r)：经 r 拍倒计时到 WAIT，并在第 r 拍同拍切换，
            再 w 拍 SWITCH => r + w（r=0 时本拍即可切换）；
          WAIT：下一拍切换，1 拍动作 + w 拍 SWITCH => 1 + w；
          SWITCH(remaining=r)：经 r 拍倒计时到 SERVE => r；
          LEGACY：1 拍启动 + p 拍预热 + 1 拍切换 + w 拍。
        均为忽略容量争用的单卷理想值，故为合法下界。
        """
        lb = tick
        for vid, st in states.items():
            v = self.vols[vid]
            phase = st["phase"]
            if phase == VolumeState.SERVE:
                continue
            if phase == VolumeState.SWITCH:
                finish = tick + max(st["remaining"], 0)
            elif phase == VolumeState.WARM:
                finish = tick + max(st["remaining"], 0) + v["switch"]
            elif phase == VolumeState.WAIT:
                finish = tick + 1 + v["switch"]
            else:  # LEGACY
                finish = tick + 1 + v["preheat"] + 1 + v["switch"]
            lb = max(lb, finish)
        return lb

    # -- 静态预检 ---------------------------------------------------------

    def static_prechecks(self) -> Optional[_Diagnosis]:
        # 1) 终态容量：新版节点总槽位必须放得下全部副本
        total_new_slots = sum(
            self.nodes[nid]["slots"] for nid in self.new_nodes
        )
        if total_new_slots < self.R:
            over = self.R - total_new_slots
            return _Diagnosis(
                tick=0,
                kind="slots",
                node_id=None,
                detail=(
                    f"新版节点总槽位 {total_new_slots} 不足以承载全部 "
                    f"{self.R} 个副本，缺口 {over} 个槽"
                ),
                action=None,
            )

        # 注：不做“此刻必须有空闲槽”的静态放置预检——preheat=0 的卷
        # 允许同拍启动并切换，在同一拍内先借槽、旧副本退出后还槽。
        # 逐拍可放置性由 DFS 的槽位枚举保证；若任何一拍都无法启动预热，
        # 搜索会记录该拍最早的 slots 诊断。

        # 2) 初始可服务性
        initial_servable = sum(
            1 for v in self.vols.values() if v["old_node"] is not None
        )
        if initial_servable < self.min_servable:
            return _Diagnosis(
                tick=0,
                kind="min_servable",
                node_id=None,
                detail=(
                    f"初始可服务副本 {initial_servable} 低于最低要求 "
                    f"{self.min_servable}"
                ),
                action=None,
            )
        return None

    # -- 主搜索 -----------------------------------------------------------

    def search(self):
        pre = self.static_prechecks()
        if pre is not None:
            return None, None, pre

        states = {
            vid: {
                "phase": VolumeState.LEGACY,
                "target": None,
                "remaining": v["preheat"],
            }
            for vid, v in self.vols.items()
        }
        self._dfs(dict(self.initial_occ), 0, [])
        if self.best_makespan is None:
            return None, None, self._earliest_diagnosis()
        return self.best_makespan, self.best_path, None

    def _dfs(self, occ: Dict[str, int], tick: int, path: list) -> None:
        states = path[-1][1] if path else {
            vid: {
                "phase": VolumeState.LEGACY,
                "target": None,
                "remaining": v["preheat"],
            }
            for vid, v in self.vols.items()
        }

        if all(st["phase"] == VolumeState.SERVE for st in states.values()):
            if self.best_makespan is None or tick < self.best_makespan:
                self.best_makespan = tick
                self.best_path = list(path)
            return

        if self.best_makespan is not None and \
                self._lower_bound(states, tick) >= self.best_makespan:
            return

        key = self._state_key(states)
        prev_tick = self.best_tick.get(key)
        if prev_tick is not None and prev_tick <= tick:
            # 同一状态已在不晚于当前拍到达过，当前分支不可能更优
            return
        self.best_tick[key] = tick

        # 每拍开始：先对在途的 WARM/SWITCH 倒计时一拍，再决策本拍动作。
        # 新启动的 WARM/SWITCH 从下一拍开始倒计时（与 simulate 同口径）。
        advanced = {vid: dict(st) for vid, st in states.items()}
        _countdown(advanced)

        legacy = sorted(
            vid for vid, st in advanced.items()
            if st["phase"] == VolumeState.LEGACY
        )
        waiting = sorted(
            vid for vid, st in advanced.items()
            if st["phase"] == VolumeState.WAIT
        )
        # preheat=0 的卷启动后本拍即为 WAIT，可在同一拍切换
        instant_legacy = sorted(
            vid for vid in legacy if self.vols[vid]["preheat"] == 0
        )

        self._enumerate_cuts(
            advanced, dict(occ), tick, path,
            legacy, waiting, instant_legacy,
        )

    # -- 阶段 A：枚举 WAIT 卷的切换子集 -----------------------------------

    def _enumerate_cuts(
        self, advanced, occ, tick, path, legacy, waiting, instant_legacy
    ) -> None:
        def rec(idx: int, cut_set: List[str]) -> None:
            if idx == len(waiting):
                self._enumerate_starts(
                    advanced, occ, tick, path,
                    legacy, instant_legacy, cut_set,
                )
                return
            vid = waiting[idx]
            # 不切换
            rec(idx + 1, cut_set)
            # 切换：检查动作落地后的可服务性（w=0 当拍即恢复服务）
            if self._servable_after_cuts(
                advanced, cut_set + [vid], []
            ) < self.min_servable:
                self._record(_Diagnosis(
                    tick=tick,
                    kind="min_servable",
                    node_id=None,
                    detail=(
                        f"第 {tick + 1} 拍切换卷 {vid} 会使可服务副本数 "
                        f"低于最低要求 {self.min_servable}"
                    ),
                    action={"type": "cutover", "volume": vid},
                ))
                return
            rec(idx + 1, cut_set + [vid])

        rec(0, [])

    # -- 阶段 B：逐卷枚举 LEGACY 卷的动作 --------------------------------
    #
    # 对每个 LEGACY 卷有三种选择：
    #   1) 本拍不启动；
    #   2) 在某新版节点启动只读预热（占用 1 槽）；
    #   3) 仅当 preheat=0：启动并在同拍即时切换——先在目标节点借 1 槽，
    #      再释放旧节点的旧 RW 槽，因此同节点迁移可在一拍内完成槽位
    #      交接，且归还的槽可被后续卷的启动复用。

    def _enumerate_starts(
        self, advanced, base_occ, tick, path,
        legacy, instant_legacy, chosen_cuts,
    ) -> None:
        instant_set = set(instant_legacy)

        # 普通切换先释放旧节点槽位（目标节点预热槽早已占用，不变）
        occ0 = dict(base_occ)
        for vid in chosen_cuts:
            old = self.vols[vid]["old_node"]
            if old is not None:
                occ0[old] -= 1

        def rec(
            idx: int,
            occ_now: Dict[str, int],
            starts: Dict[str, str],
            instant_cuts: List[str],
        ) -> None:
            if idx == len(legacy):
                self._commit(
                    advanced, occ_now, tick, path,
                    chosen_cuts, starts, instant_cuts,
                )
                return

            vid = legacy[idx]

            # 选项 1：本拍不启动
            rec(idx + 1, occ_now, starts, instant_cuts)

            for nid in self.new_nodes:
                cap = self.nodes[nid]["slots"]
                if occ_now[nid] + 1 > cap:
                    self._record(_Diagnosis(
                        tick=tick,
                        kind="slots",
                        node_id=nid,
                        detail=(
                            f"第 {tick + 1} 拍节点 {nid} 槽位不足："
                            f"已占用 {occ_now[nid]}/{cap}，卷 {vid} "
                            f"只读预热还需 1 槽"
                        ),
                        action={"type": "start_preheat", "volume": vid},
                    ))
                    continue

                # 选项 2：仅启动预热（p=0 时本拍倒计时后进入 WAIT）
                occ_start = dict(occ_now)
                occ_start[nid] += 1
                starts2 = dict(starts)
                starts2[vid] = nid
                advanced[vid]["target"] = nid
                rec(idx + 1, occ_start, starts2, instant_cuts)

                # 选项 3：preheat=0 时同拍启动并即时切换
                if vid in instant_set:
                    if self._servable_after_cuts(
                        advanced, chosen_cuts, instant_cuts + [vid]
                    ) < self.min_servable:
                        self._record(_Diagnosis(
                            tick=tick,
                            kind="min_servable",
                            node_id=None,
                            detail=(
                                f"第 {tick + 1} 拍即时切换卷 {vid} 会使可服务"
                                f"副本数低于最低要求 {self.min_servable}"
                            ),
                            action={
                                "type": "instant_cutover", "volume": vid,
                            },
                        ))
                        advanced[vid]["target"] = None
                        continue
                    occ_inst = dict(occ_start)
                    old = self.vols[vid]["old_node"]
                    if old is not None:
                        occ_inst[old] -= 1
                    rec(
                        idx + 1, occ_inst, starts2,
                        instant_cuts + [vid],
                    )

                advanced[vid]["target"] = None

        rec(0, occ0, {}, [])

    # -- 提交本拍动作并递归下一拍 -----------------------------------------

    def _commit(
        self, advanced, occ, tick, path,
        chosen_cuts, starts, instant_cuts,
    ) -> None:
        next_states = {vid: dict(st) for vid, st in advanced.items()}
        cuts = sorted(set(chosen_cuts) | set(instant_cuts))
        actions = {"starts": dict(starts), "cuts": cuts}

        for vid, nid in starts.items():
            st = next_states[vid]
            v = self.vols[vid]
            st["target"] = nid
            if vid in instant_cuts:
                # p=0 预热本拍即完成并立刻切换
                if v["switch"] == 0:
                    # 零耗时切换：本拍直接进入新版 RW 服务
                    st["phase"] = VolumeState.SERVE
                    st["remaining"] = 0
                else:
                    st["phase"] = VolumeState.SWITCH
                    st["remaining"] = v["switch"]
            elif v["preheat"] == 0:
                # 仅启动、不即时切换：零耗时预热本拍即 WAIT
                st["phase"] = VolumeState.WAIT
                st["remaining"] = 0
            else:
                st["phase"] = VolumeState.WARM
                st["remaining"] = v["preheat"]

        for vid in chosen_cuts:
            st = next_states[vid]
            w = self.vols[vid]["switch"]
            if w == 0:
                st["phase"] = VolumeState.SERVE
                st["remaining"] = 0
            else:
                st["phase"] = VolumeState.SWITCH
                st["remaining"] = w

        # 本拍不对新启动的 WARM/SWITCH 倒计时；倒计时统一发生在
        # 后续每拍 DFS 入口。零耗时阶段已在上面立即落地。

        # 可服务性终检
        servable = self._servable(next_states)
        if servable < self.min_servable:
            self._record(_Diagnosis(
                tick=tick,
                kind="min_servable",
                node_id=None,
                detail=(
                    f"第 {tick + 1} 拍动作落地后可服务副本 {servable} "
                    f"低于最低要求 {self.min_servable}"
                ),
                action=actions,
            ))
            return

        # 槽位终检（防御性）
        for nid, used in occ.items():
            if used > self.nodes[nid]["slots"]:
                self._record(_Diagnosis(
                    tick=tick,
                    kind="slots",
                    node_id=nid,
                    detail=(
                        f"第 {tick + 1} 拍节点 {nid} 槽位溢出："
                        f"{occ[nid]}/{self.nodes[nid]['slots']}"
                    ),
                    action=actions,
                ))
                return

        path.append((actions, next_states, dict(occ)))
        self._dfs(occ, tick + 1, path)
        path.pop()


# ---------------------------------------------------------------------------
# 时间线重建与校验
# ---------------------------------------------------------------------------

def _snapshot(tick: int, states: dict, occ: dict,
              node_map: dict, vol_map: dict, action=None) -> dict:
    mounts = []
    servable = []
    for vid in sorted(states):
        st = states[vid]
        phase = st["phase"]
        v = vol_map[vid]
        old = v["old_node"]

        if old is not None and phase in _OLD_SERVING:
            mounts.append({
                "volume": vid, "node": old,
                "mode": MountMode.RW, "state": VolumeState.LEGACY,
            })
            servable.append(vid)

        if phase == VolumeState.LEGACY:
            pass
        elif phase == VolumeState.WARM:
            mounts.append({
                "volume": vid, "node": st["target"],
                "mode": MountMode.RO, "state": phase,
                "remaining": st["remaining"],
            })
        elif phase == VolumeState.WAIT:
            mounts.append({
                "volume": vid, "node": st["target"],
                "mode": MountMode.RO, "state": phase,
            })
        elif phase == VolumeState.SWITCH:
            mounts.append({
                "volume": vid, "node": st["target"],
                "mode": MountMode.SWITCHING, "state": phase,
                "remaining": st["remaining"],
            })
        else:  # SERVE
            mounts.append({
                "volume": vid, "node": st["target"],
                "mode": MountMode.RW, "state": phase,
            })
            servable.append(vid)

    node_slots = {}
    for nid in sorted(node_map):
        node_slots[nid] = {
            "used": occ.get(nid, 0),
            "slots": node_map[nid]["slots"],
        }

    snap = {
        "tick": tick,
        "node_slots": node_slots,
        "mounts": mounts,
        "servable": sorted(servable),
    }
    if action is not None:
        snap["action"] = action
    return snap


def simulate(
    nodes: List[dict],
    volumes: List[dict],
    plan_actions: List[dict],
) -> List[dict]:
    """按给定的逐拍动作重放，返回每拍快照（含动作与占用）。

    ``plan_actions`` 中每项形如
    ``{"starts": {volume_id: node_id}, "cuts": [volume_id, ...]}``。
    """
    node_map, vol_map = _validate_inputs(nodes, volumes, 1)
    states = {
        vid: {
            "phase": VolumeState.LEGACY,
            "target": None,
            "remaining": v["preheat"],
        }
        for vid, v in vol_map.items()
    }
    occ = {nid: 0 for nid in node_map}
    for v in vol_map.values():
        if v["old_node"] is not None:
            occ[v["old_node"]] += 1

    timeline = [_snapshot(0, states, occ, node_map, vol_map)]
    for tick, action in enumerate(plan_actions, start=1):
        # 与求解器同口径、同顺序：
        # 1) 每拍入口先倒计时；
        # 2) 先处理普通切换（WAIT -> SWITCH，释放旧节点槽）；
        # 3) 再处理预热启动（其中 preheat=0 的可同拍即时切换）。
        _countdown(states)

        starts = action.get("starts", {})
        cuts = set(action.get("cuts", []))

        # 普通切换（不包含本拍才启动的卷）
        for vid in cuts:
            if vid in starts:
                continue
            st = states[vid]
            if st["phase"] != VolumeState.WAIT:
                raise ValueError(
                    f"卷 {vid} 在第 {tick} 拍未完成预热，不能切换"
                )
            if old := vol_map[vid]["old_node"]:
                occ[old] -= 1
            w = vol_map[vid]["switch"]
            if w == 0:
                st["phase"] = VolumeState.SERVE
                st["remaining"] = 0
            else:
                st["phase"] = VolumeState.SWITCH
                st["remaining"] = w

        # 预热启动，含 preheat=0 的同拍即时切换
        for vid, nid in starts.items():
            st = states[vid]
            v = vol_map[vid]
            if st["phase"] != VolumeState.LEGACY:
                raise ValueError(f"卷 {vid} 在第 {tick} 拍已启动过预热")
            if not node_map[nid]["runs_new"]:
                raise ValueError(f"节点 {nid} 不能承载新副本")
            if occ[nid] + 1 > node_map[nid]["slots"]:
                raise ValueError(
                    f"第 {tick} 拍节点 {nid} 槽位不足，无法预热卷 {vid}"
                )
            occ[nid] += 1
            st["target"] = nid
            if vid in cuts:
                if v["preheat"] != 0:
                    raise ValueError(
                        f"卷 {vid} 预热未完成，不能在第 {tick} 拍切换"
                    )
                if old := v["old_node"]:
                    occ[old] -= 1
                if v["switch"] == 0:
                    st["phase"] = VolumeState.SERVE
                    st["remaining"] = 0
                else:
                    st["phase"] = VolumeState.SWITCH
                    st["remaining"] = v["switch"]
            elif v["preheat"] == 0:
                st["phase"] = VolumeState.WAIT
                st["remaining"] = 0
            else:
                st["phase"] = VolumeState.WARM
                st["remaining"] = v["preheat"]

        timeline.append(_snapshot(
            tick, states, occ, node_map, vol_map,
            action={"starts": dict(starts), "cuts": sorted(cuts)},
        ))
    return timeline


def validate_plan(
    nodes: List[dict],
    volumes: List[dict],
    min_servable: int,
    timeline: List[dict],
) -> List[str]:
    """对时间线做独立的不变量校验，返回违例说明列表（空列表表示通过）。"""
    node_map, vol_map = _validate_inputs(nodes, volumes, min_servable)
    violations: List[str] = []

    for snap in timeline:
        tick = snap["tick"]
        usage = {nid: 0 for nid in node_map}
        rw_seen: Dict[str, str] = {}
        for m in snap["mounts"]:
            nid = m["node"]
            if nid is None:
                continue
            usage[nid] += 1
            if m["mode"] == MountMode.RW:
                vid = m["volume"]
                if vid in rw_seen:
                    violations.append(
                        f"第 {tick} 拍卷 {vid} 同时有两个 RW 挂载"
                    )
                rw_seen[vid] = nid
        for nid, used in usage.items():
            if used > node_map[nid]["slots"]:
                violations.append(
                    f"第 {tick} 拍节点 {nid} 槽位溢出 "
                    f"{used}/{node_map[nid]['slots']}"
                )
        if len(snap["servable"]) < min_servable:
            violations.append(
                f"第 {tick} 拍可服务副本 {len(snap['servable'])} "
                f"< 最低要求 {min_servable}"
            )
        seen_vols = {m["volume"] for m in snap["mounts"]}
        for vid in vol_map:
            if vid not in seen_vols:
                violations.append(f"第 {tick} 拍卷 {vid} 缺少挂载记录")

    last = timeline[-1]
    for m in last["mounts"]:
        if m["mode"] != MountMode.RW or m["state"] != VolumeState.SERVE:
            violations.append(f"终态卷 {m['volume']} 未进入新版 RW 服务")
    return violations


# ---------------------------------------------------------------------------
# 公开入口
# ---------------------------------------------------------------------------

def plan_rollout(
    nodes: List[dict],
    volumes: List[dict],
    min_servable: int,
) -> dict:
    """求全新版发布的最小时间方案。

    参数
    ----
    nodes: 节点定义列表，每项::

        {"id": str, "slots": int,
         "runs_old": bool, "runs_new": bool}

    volumes: 卷/副本定义列表，每项::

        {"id": str, "old_node": str | None,
         "preheat": int, "switch": int}

        ``preheat`` 为只读预热拍数，``switch`` 为转写入拍数。
    min_servable: 每拍必须维持的最低可服务副本数。

    返回
    ----
    可行时::

        {
          "feasible": True,
          "makespan": int,
          "timeline": [每拍快照],
          "actions": [每拍动作],
          "min_servable": int,
        }

    无解时 ``feasible`` 为 False，并带 ``diagnosis`` 字段，指出
    最早一拍上第一个无法满足的容量（slots/placement）或
    可服务性（min_servable）约束。
    """
    node_map, vol_map = _validate_inputs(nodes, volumes, min_servable)
    solver = _Solver(node_map, vol_map, min_servable)
    makespan, path, diagnosis = solver.search()

    if diagnosis is not None or makespan is None:
        return {
            "feasible": False,
            "makespan": None,
            "timeline": [],
            "actions": [],
            "min_servable": min_servable,
            "diagnosis": (
                diagnosis.as_dict() if diagnosis is not None else
                _Diagnosis(
                    tick=0, kind="slots", node_id=None,
                    detail="搜索未找到可行方案", action=None,
                ).as_dict()
            ),
        }

    plan_actions = [p[0] for p in path]
    timeline = simulate(nodes, volumes, plan_actions)
    return {
        "feasible": True,
        "makespan": makespan,
        "timeline": timeline,
        "actions": plan_actions,
        "min_servable": min_servable,
    }

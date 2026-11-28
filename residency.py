"""驻留估算模块（residency）。

为扩容控制器估算各宿主的物理页驻留情况。规则：

- 只有同宿主、同内容身份、仍为只读的页可以共享（多个只读持有者只占 1 个物理页）；
- 跨节点迁移的窗口期内，源端与目的端同时占用（双份计费）；
- 迁移完成释放源端占用；回滚释放目的端占用（已完成的迁移回滚视为迁回原宿主）；
- 写时复制（COW）：发出写的副本获得独立私有页，单独计费，其余只读持有者仍共享原页；
- 系统进程持有的页在副本全部迁走后仍然驻留，副本回迁时可继续共享该页。

每个事件方法都返回事件后的 :class:`Report`，包含超额宿主与各宿主的共享计数；
:meth:`ResidencyEstimator.filter_expansion` 输出当前额度下允许的下一批扩容候选。
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Iterable


@dataclass(frozen=True)
class ExpansionCandidate:
    """一个待扩容副本的放置请求。"""

    replica_id: str
    host_id: str
    pages: frozenset

    def __init__(self, replica_id: str, host_id: str, pages: Iterable[str]):
        object.__setattr__(self, "replica_id", replica_id)
        object.__setattr__(self, "host_id", host_id)
        object.__setattr__(self, "pages", frozenset(pages))


@dataclass(frozen=True)
class HostReport:
    """单个宿主在某事件后的驻留快照。"""

    host_id: str
    budget: int            # 物理页预算
    resident_pages: int    # 实际驻留物理页数（共享页只计一次，私有页逐副本计）
    shared_pages: int      # 被 >=2 个只读持有者共享的物理页数
    private_pages: int     # COW 私有页数
    system_held_pages: int # 系统进程持有的内容页数
    over_budget: bool      # 是否超额
    headroom: int          # 剩余额度（budget - resident_pages，可为负）


@dataclass(frozen=True)
class Report:
    """一次事件后的全局快照。"""

    hosts: dict
    over_budget_hosts: tuple  # 超额宿主 id，按 id 排序
    total_shared_pages: int   # 全部宿主的共享物理页总数


@dataclass
class _Replica:
    host: str
    ro_pages: set          # 只读共享页（内容身份）
    private_pages: set     # COW 私有页
    migrating_to: str | None = None   # 迁移目的端（窗口期内双端占用）
    rollback_host: str | None = None  # 迁移完成前的源端，供完成后回滚（回迁）使用


class ResidencyEstimator:
    """驻留估算器：接收事件流，维护各宿主物理页占用。"""

    def __init__(self) -> None:
        self._budgets: dict[str, int] = {}
        self._replicas: dict[str, _Replica] = {}
        self._system_holds: dict[str, Counter] = {}

    # ------------------------------------------------------------------ 事件

    def add_host(self, host_id: str, budget: int) -> Report:
        """注册宿主及其物理页预算。"""
        if host_id in self._budgets:
            raise ValueError(f"host already registered: {host_id}")
        if budget < 0:
            raise ValueError("budget must be >= 0")
        self._budgets[host_id] = budget
        return self.report()

    def place_replica(self, replica_id: str, host_id: str, pages: Iterable[str]) -> Report:
        """在宿主上放置一个副本，pages 为其只读共享页的内容身份集合。"""
        if host_id not in self._budgets:
            raise KeyError(f"unknown host: {host_id}")
        if replica_id in self._replicas:
            raise ValueError(f"replica already placed: {replica_id}")
        self._replicas[replica_id] = _Replica(host_id, set(pages), set())
        return self.report()

    def private_write(self, replica_id: str, content_id: str) -> Report:
        """副本对某页发出写：COW 为该副本单独计一个私有页。

        对已是私有页的重复写幂等；对未持有的页写入抛 KeyError。
        """
        rep = self._replicas[replica_id]  # 未知副本抛 KeyError
        if content_id in rep.private_pages:
            return self.report()
        if content_id not in rep.ro_pages:
            raise KeyError(f"replica {replica_id} does not hold page {content_id}")
        rep.ro_pages.discard(content_id)
        rep.private_pages.add(content_id)
        return self.report()

    def migration_start(self, replica_id: str, dest_host: str) -> Report:
        """迁移开始：窗口期内源端与目的端双端占用。"""
        if dest_host not in self._budgets:
            raise KeyError(f"unknown host: {dest_host}")
        rep = self._replicas[replica_id]
        if rep.migrating_to is not None:
            raise ValueError(f"replica {replica_id} is already migrating")
        if dest_host == rep.host:
            raise ValueError("destination must differ from current host")
        rep.migrating_to = dest_host
        rep.rollback_host = None
        return self.report()

    def migration_complete(self, replica_id: str) -> Report:
        """迁移完成：释放源端占用，记录源端供回滚使用。"""
        rep = self._replicas[replica_id]
        if rep.migrating_to is None:
            raise ValueError(f"replica {replica_id} is not migrating")
        rep.rollback_host = rep.host
        rep.host = rep.migrating_to
        rep.migrating_to = None
        return self.report()

    def migration_rollback(self, replica_id: str) -> Report:
        """回滚：窗口期内取消（释放目的端）；已完成的迁移则迁回原宿主。"""
        rep = self._replicas[replica_id]
        if rep.migrating_to is not None:
            rep.migrating_to = None
            return self.report()
        if rep.rollback_host is not None:
            rep.host, rep.rollback_host = rep.rollback_host, None
            return self.report()
        raise ValueError(f"replica {replica_id} has no migration to roll back")

    def hold_system_page(self, host_id: str, content_id: str) -> Report:
        """系统进程在宿主上持有一个内容页（只读，可参与共享）。"""
        if host_id not in self._budgets:
            raise KeyError(f"unknown host: {host_id}")
        self._system_holds.setdefault(host_id, Counter())[content_id] += 1
        return self.report()

    def release_system_page(self, host_id: str, content_id: str) -> Report:
        """系统进程释放一个内容页。"""
        holds = self._system_holds.get(host_id)
        if not holds or holds.get(content_id, 0) <= 0:
            raise KeyError(f"no system hold on {host_id}/{content_id}")
        holds[content_id] -= 1
        if holds[content_id] == 0:
            del holds[content_id]
        return self.report()

    # ------------------------------------------------------------------ 查询

    def report(self) -> Report:
        """当前全局快照：各宿主驻留/共享计数与超额宿主列表。"""
        contents = self._content_map()
        hosts: dict[str, HostReport] = {}
        over: list[str] = []
        total_shared = 0
        for host_id, budget in self._budgets.items():
            resident = shared = private = 0
            for ro, priv in contents.get(host_id, {}).values():
                if ro > 0:
                    resident += 1
                    if ro >= 2:
                        shared += 1
                resident += priv
                private += priv
            system_held = sum(
                1 for n in self._system_holds.get(host_id, {}).values() if n > 0
            )
            is_over = resident > budget
            if is_over:
                over.append(host_id)
            total_shared += shared
            hosts[host_id] = HostReport(
                host_id=host_id,
                budget=budget,
                resident_pages=resident,
                shared_pages=shared,
                private_pages=private,
                system_held_pages=system_held,
                over_budget=is_over,
                headroom=budget - resident,
            )
        return Report(hosts=hosts, over_budget_hosts=tuple(sorted(over)),
                      total_shared_pages=total_shared)

    def filter_expansion(self, candidates: Iterable[ExpansionCandidate]) -> list:
        """在当前额度下筛选允许的下一批扩容候选。

        按给定顺序贪心接纳：候选带来的新物理页 = 其页面集合中尚未在该宿主上
        以只读形式驻留的内容（与只读驻留页同内容身份的页零开销共享）。
        已接纳的候选会为同批后续候选提供共享基础；接纳任一个都不会使宿主超额。
        本方法只做试算，不实际放置副本。
        """
        contents = self._content_map()
        ro_contents = {
            h: {c for c, (ro, _priv) in m.items() if ro > 0}
            for h, m in contents.items()
        }
        resident = {
            h: sum((1 if ro > 0 else 0) + priv for ro, priv in m.values())
            for h, m in contents.items()
        }
        admitted: list[ExpansionCandidate] = []
        for cand in candidates:
            host = cand.host_id
            if host not in self._budgets:
                continue
            new_pages = set(cand.pages) - ro_contents.setdefault(host, set())
            if resident.get(host, 0) + len(new_pages) <= self._budgets[host]:
                admitted.append(cand)
                ro_contents[host] |= new_pages
                resident[host] = resident.get(host, 0) + len(new_pages)
        return admitted

    # ------------------------------------------------------------------ 内部

    def _content_map(self) -> dict:
        """host -> content -> [只读持有数, 私有页数]（迁移窗口期双端计入）。"""
        hosts: dict[str, dict[str, list[int]]] = {h: {} for h in self._budgets}
        for host, holds in self._system_holds.items():
            cm = hosts.setdefault(host, {})
            for content, n in holds.items():
                if n > 0:
                    cm.setdefault(content, [0, 0])[0] += n
        for rep in self._replicas.values():
            presence = [rep.host]
            if rep.migrating_to is not None:
                presence.append(rep.migrating_to)
            for host in presence:
                cm = hosts.setdefault(host, {})
                for content in rep.ro_pages:
                    cm.setdefault(content, [0, 0])[0] += 1
                for content in rep.private_pages:
                    cm.setdefault(content, [0, 0])[1] += 1
        return hosts

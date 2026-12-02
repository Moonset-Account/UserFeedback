"""断电模拟器与断点矩阵驱动。

本模块把“脚本化负载 + 可注入断电点 + 重启恢复”组织成可枚举的测试工具：

* :func:`demo_initial_pages` / :func:`demo_script` 构造题面描述的合成场景：
  两个事务依次修改同一页（页 1）中的不同槽，另有一个正常终止（abort）
  的事务和一个提交事务，日志中交织多个页的 LSN 水位；
* :func:`trace_clean_run` 先无故障跑一遍脚本，得到全部可选断点的有序轨迹；
* :func:`run_script_at_crash` 在指定的第 ``ordinal`` 个持久化断点注入断电；
* :func:`run_recovery_once` 在一份磁盘状态上跑一次恢复，可在恢复的第
  ``crash_at`` 个断点再次断电；
* :class:`BreakpointMatrix` 对每个主断点枚举“直接干净恢复”“恢复中每个
  断点再断电一次后干净恢复”以及“每次恢复都在首个断点断电”的重复断电链，
  并可用 :func:`explore_recovery_tree` 做带预算的深度优先全调度枚举。

所有运行都只使用本地合成数据与标准库。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Optional

from .engine import DatabaseEngine
from .recovery import RecoveryManager, RecoveryReport
from .storage import DiskState, FaultInjector, PersistencePoint, PowerFailure, build_disk

Script = Callable[[DatabaseEngine], None]

# ---------------------------------------------------------------------------
# 合成场景：两个事务依次改过同一页中不同槽，外加正常 abort 与提交/落盘交错
# ---------------------------------------------------------------------------


def demo_initial_pages() -> dict[int, dict[int, int]]:
    """页 1：四个槽（不同事务各改不同槽）；页 2：两个槽。"""

    return {
        1: {0: 100, 1: 200, 2: 300, 3: 400},
        2: {0: 500, 1: 600},
    }


def demo_script(engine: DatabaseEngine) -> None:
    """确定性负载脚本。

    持久化断点序号（无故障轨迹）大致为：
      1  log U(T1,p1,s0)  lsn1
      2  log U(T2,p1,s1)  lsn2
      3  page p1 落盘     wm=2
      4  log commit T1    lsn3
      5  log U(T2,p2,s0)  lsn4
      6  page p2 落盘     wm=4
      7  log commit T2    lsn5
      8  log U(T3,p1,s2)  lsn6
      9  page p1 落盘     wm=6
     10  log CLR(T3 补偿) lsn7
     11  page p1 落盘     wm=7
     12  log abort T3     lsn8
     13  log U(T4,p1,s3)  lsn9
     14  log U(T4,p2,s1)  lsn10
     15  page p1 落盘     wm=9
     16  page p2 落盘     wm=10
     17  log commit T4    lsn11
     18  page p1 落盘     wm=9（提交后再次落盘）
     19  page p2 落盘     wm=10
    """

    eng = engine

    eng.begin("T1")
    eng.update("T1", page_id=1, slot_id=0, value=101)

    eng.begin("T2")
    eng.update("T2", page_id=1, slot_id=1, value=202)

    eng.flush_page(1)  # 断点 3：p1 镜像水位 2，含 T1/T2 两个不同槽

    eng.commit("T1")  # 断点 4

    eng.update("T2", page_id=2, slot_id=0, value=505)
    eng.flush_page(2)  # 断点 6
    eng.commit("T2")  # 断点 7

    # T3：更新 p1/s2 后正常终止，走完整 CLR 撤销链。
    eng.begin("T3")
    eng.update("T3", page_id=1, slot_id=2, value=303)
    eng.flush_page(1)  # 断点 9
    eng.abort("T3")  # 断点 10(CLR) / 11(page) / 12(abort)

    # T4：跨两页的事务；在完整脚本中提交，但任意更早断点断电时它会成为
    # 未完成事务，由恢复阶段沿链撤销（测试矩阵重点覆盖）。
    eng.begin("T4")
    eng.update("T4", page_id=1, slot_id=3, value=404)
    eng.update("T4", page_id=2, slot_id=1, value=606)
    eng.flush_page(1)  # 断点 15
    eng.flush_page(2)  # 断点 16
    eng.commit("T4")  # 断点 17

    # 提交之后再落盘，提供“所有事务均已结束”的尾部断点。
    eng.flush_page(1)  # 断点 18
    eng.flush_page(2)  # 断点 19


DEMO_FINAL_PAGES = {
    1: {0: 101, 1: 202, 2: 300, 3: 404},
    2: {0: 505, 1: 606},
}


# ---------------------------------------------------------------------------
# 运行结果与单次运行器
# ---------------------------------------------------------------------------


@dataclass
class ScriptRun:
    disk: DiskState
    clean: bool
    events: list[PersistencePoint]
    crash_point: Optional[PersistencePoint] = None


@dataclass
class RecoveryRun:
    disk: DiskState
    clean: bool
    events: list[PersistencePoint]
    report: Optional[RecoveryReport] = None
    crash_point: Optional[PersistencePoint] = None


def trace_clean_run(
    initial_pages: Mapping[int, Mapping[int, int]],
    script: Script,
) -> ScriptRun:
    """无故障执行脚本，返回最终磁盘与完整断点轨迹。"""

    disk = build_disk(initial_pages)
    injector = FaultInjector(crash_at=None, label="trace")
    engine = DatabaseEngine(disk, injector)
    script(engine)
    return ScriptRun(disk=disk, clean=True, events=list(injector.events))


def run_script_at_crash(
    initial_pages: Mapping[int, Mapping[int, Any]],
    script: Script,
    crash_ordinal: int,
) -> ScriptRun:
    """全新世界执行脚本，在第 ``crash_ordinal`` 个持久化断点后断电。

    序号从 1 开始，与 :func:`trace_clean_run` 的事件 seq 对齐（同一确定性
    脚本在同一前缀上产生相同断点）。
    """

    disk = build_disk(initial_pages)
    injector = FaultInjector(crash_at=crash_ordinal, label=f"main-crash-{crash_ordinal}")
    engine = DatabaseEngine(disk, injector)
    try:
        script(engine)
    except PowerFailure as failure:
        return ScriptRun(
            disk=disk,
            clean=False,
            events=list(injector.events),
            crash_point=failure.point,
        )
    return ScriptRun(disk=disk, clean=True, events=list(injector.events))


def run_recovery_once(
    disk: DiskState,
    crash_at: Optional[int] = None,
    *,
    label: str = "recovery",
) -> RecoveryRun:
    """在给定磁盘状态上执行一次恢复；可在恢复的第 ``crash_at`` 个断点断电。

    注意：``disk`` 会被原地修改（持久化状态按真实模拟演进）；需要保留
    分支起点时由调用方先 ``disk.snapshot()``。
    """

    injector = FaultInjector(crash_at=crash_at, label=label)
    manager = RecoveryManager(disk, injector)
    try:
        report = manager.recover()
    except PowerFailure as failure:
        return RecoveryRun(
            disk=disk,
            clean=False,
            events=list(injector.events),
            report=None,
            crash_point=failure.point,
        )
    return RecoveryRun(
        disk=disk,
        clean=True,
        events=list(injector.events),
        report=report,
        crash_point=None,
    )


# ---------------------------------------------------------------------------
# 断点矩阵
# ---------------------------------------------------------------------------


@dataclass
class Leaf:
    """一次“断电 → 重启 →（可能再断电）→ 最终干净恢复”的终点。"""

    main_ordinal: Optional[int]
    recovery_crash_ordinal: Optional[int]
    chain_rounds: int
    disk: DiskState
    description: str
    recovery_events: int = 0


@dataclass
class MatrixSummary:
    leaves: list[Leaf] = field(default_factory=list)
    main_breakpoints: int = 0
    recovery_breakpoints_covered: int = 0
    chain_leaves: int = 0
    dfs_leaves: int = 0

    def disks(self) -> list[DiskState]:
        return [leaf.disk for leaf in self.leaves]


def breakpoint_matrix(
    initial_pages: Mapping[int, Mapping[int, Any]],
    script: Script,
    *,
    chain_max_rounds: int = 12,
    include_single_recovery_crashes: bool = True,
) -> MatrixSummary:
    """枚举每个主断点的重启结局，以及恢复阶段每个断点的二次断电结局。

    对轨迹中的每个主断点 ``k``：

    * 分支 0：在 ``k`` 断电后直接干净恢复（覆盖“每个可选断点重启”）；
    * 分支 1：先无故障探测该崩溃状态下恢复会产生的断点序列长度 ``N``，
      再对 ``j=1..N`` 分别在恢复的第 ``j`` 个断点再次断电，然后干净恢复；
    * 分支 2：重复“每次恢复都在第 1 个断点断电”，直到某次恢复不再产生
      断点（干净收敛），用于压测 CLR 链的多次重启幂等性。
    """

    summary = MatrixSummary()
    trace = trace_clean_run(initial_pages, script)
    main_events = trace.events
    summary.main_breakpoints = len(main_events)

    for k in range(1, len(main_events) + 1):
        crashed = run_script_at_crash(initial_pages, script, k)
        if crashed.clean:
            # 序号落在无故障轨迹事件范围内时必然触发；防御性处理。
            continue
        start_disk = crashed.disk

        # 分支 0：直接干净恢复。
        direct = run_recovery_once(start_disk.snapshot())
        if direct.clean:
            summary.leaves.append(
                Leaf(k, None, 0, direct.disk, f"main#{k} direct recovery",
                     recovery_events=len(direct.events))
            )

        # 探测：从该崩溃状态无故障恢复，得到恢复断点序列（同时得到一个叶）。
        probe_disk = start_disk.snapshot()
        probe = run_recovery_once(probe_disk)
        if not probe.clean:  # pragma: no cover - 探测不应断电
            raise RuntimeError("恢复探测运行意外触发断电")
        n_rec = len(probe.events)
        summary.recovery_breakpoints_covered += n_rec
        summary.leaves.append(
            Leaf(k, None, 0, probe.disk, f"main#{k} probed clean recovery",
                 recovery_events=n_rec)
        )

        if include_single_recovery_crashes:
            for j in range(1, n_rec + 1):
                branch_disk = start_disk.snapshot()
                first = run_recovery_once(branch_disk, crash_at=j,
                                          label=f"main{k}-rec{j}")
                if first.clean:
                    # 该序号未触发说明事件计数语义变化（不应发生）。
                    continue
                final = run_recovery_once(branch_disk, label=f"main{k}-rec{j}-final")
                if not final.clean:  # pragma: no cover
                    raise RuntimeError("二次断电后的收尾恢复未干净完成")
                summary.leaves.append(
                    Leaf(k, j, 1, final.disk,
                         f"main#{k} -> recovery crash#{j} -> clean",
                         recovery_events=len(final.events))
                )

        # 分支 2：重复在每次恢复的首个断点断电。
        chain_disk = start_disk.snapshot()
        rounds = 0
        for _ in range(chain_max_rounds):
            attempt = run_recovery_once(chain_disk, crash_at=1,
                                        label=f"chain-main{k}-round{rounds}")
            if attempt.clean:
                summary.leaves.append(
                    Leaf(k, 1, rounds, attempt.disk,
                         f"main#{k} first-event crash chain x{rounds} then clean",
                         recovery_events=len(attempt.events))
                )
                summary.chain_leaves += 1
                break
            rounds += 1
        else:  # pragma: no cover - 预算内应收敛
            raise RuntimeError(f"main#{k} 的首断点重复断电链在 {chain_max_rounds} 轮内未收敛")

    return summary


def explore_recovery_tree(
    disk: DiskState,
    *,
    max_leaves: int = 256,
    max_depth: int = 10,
    visitor: Optional[Callable[[Leaf], None]] = None,
) -> list[Leaf]:
    """对一份崩溃后磁盘状态做恢复调度的深度优先枚举（带预算与状态去重）。

    每个节点先无故障恢复以获知本阶段断点序列；把“在第 j 个断点断电”的
    子状态递归展开；无故障恢复终点作为一个叶。返回所有访问到的干净叶。
    """

    leaves: list[Leaf] = []
    seen: set[tuple[Any, ...]] = set()

    def dfs(state: DiskState, depth: int, path: str) -> None:
        if len(leaves) >= max_leaves or depth > max_depth:
            return
        fp = state.fingerprint()
        if fp in seen:
            return
        seen.add(fp)

        probe_state = state.snapshot()
        probe = run_recovery_once(probe_state)
        if not probe.clean:  # pragma: no cover
            raise RuntimeError("DFS 探测恢复意外断电")
        leaf = Leaf(None, None, depth, probe.disk, path + "/clean",
                    recovery_events=len(probe.events))
        leaves.append(leaf)
        if visitor is not None:
            visitor(leaf)

        for j in range(1, len(probe.events) + 1):
            child = state.snapshot()
            crashed = run_recovery_once(child, crash_at=j)
            if crashed.clean:
                continue
            dfs(child, depth + 1, f"{path}->recCrash#{j}")

    dfs(disk, 0, "root")
    return leaves

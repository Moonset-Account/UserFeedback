"""擦除评估：在给定窗口组下统计每个码字实际丢失的符号。

关键规则（题面明确要求）：

* 一个符号只在某个 ``(时隙, 线路)`` 上发送一次；
* 同一窗口组内可能有两段（或多段）窗口重合，若它们同时覆盖同一个符号，
  该符号**只计丢失一次**。实现上以“码字内符号下标”集合去重，而不是把
  各窗口的命中次数相加。
"""

from __future__ import annotations

from .model import (
    CodewordReport,
    GroupHit,
    Problem,
    Report,
    Schedule,
)


def erasure_counts_for_group(
    problem: Problem,
    schedule: Schedule,
    group_index: int,
) -> dict[int, int]:
    """返回某个窗口组下 ``{码字编号: 被擦除符号数}``（重合窗口去重）。"""

    group = problem.groups[group_index]
    windows = [
        problem.window_by_id[wid]
        for wid in group.windows
        if wid in problem.window_by_id
    ]
    erased: dict[int, set[int]] = {c.id: set() for c in problem.codewords}
    for placement in schedule.placements:
        for window in windows:
            if window.covers(placement.slot, placement.line):
                erased[placement.codeword_id].add(placement.symbol_index)
                break  # 同一符号被组内任意窗口覆盖即算一次，无需再看其余窗口
    return {cid: len(indices) for cid, indices in erased.items()}


def erased_detail_for_group(
    problem: Problem,
    schedule: Schedule,
    group_index: int,
    codeword_id: int,
) -> tuple[tuple[int, ...], tuple[str, ...]]:
    """返回某码字在某组下被擦除的符号下标元组，以及覆盖到这些符号的窗口 id。"""

    group = problem.groups[group_index]
    windows = [
        problem.window_by_id[wid]
        for wid in group.windows
        if wid in problem.window_by_id
    ]
    erased_indices: set[int] = set()
    covering_window_ids: set[str] = set()
    for placement in schedule.placements:
        if placement.codeword_id != codeword_id:
            continue
        for window in windows:
            if window.covers(placement.slot, placement.line):
                # 符号按下标去重（重合窗口不重复计数）；但所有覆盖它的窗口
                # 都要列入“对应窗口”。
                erased_indices.add(placement.symbol_index)
                if window.id is not None:
                    covering_window_ids.add(window.id)
    return tuple(sorted(erased_indices)), tuple(
        wid for wid in group.windows if wid in covering_window_ids
    )


def evaluate_problem(problem: Problem, schedule: Schedule) -> Report:
    """对一份日程在全部窗口组下做评估，生成逐码字最坏擦除报告。"""

    reports: list[CodewordReport] = []
    all_recoverable = True

    for codeword in problem.codewords:
        per_group_counts: list[tuple[int, tuple[int, ...], tuple[str, ...]]] = []
        worst = 0
        for gi, _group in enumerate(problem.groups):
            indices, covering = erased_detail_for_group(
                problem, schedule, gi, codeword.id
            )
            count = len(indices)
            per_group_counts.append((count, indices, covering))
            if count > worst:
                worst = count

        worst_hits: list[GroupHit] = []
        if problem.groups:
            for gi, (count, indices, covering) in enumerate(per_group_counts):
                if count == worst:
                    worst_hits.append(
                        GroupHit(
                            group_id=problem.groups[gi].id,
                            erased_symbol_indices=indices,
                            covering_window_ids=covering,
                        )
                    )

        recoverable = worst <= codeword.max_erasures
        all_recoverable = all_recoverable and recoverable
        reports.append(
            CodewordReport(
                codeword_id=codeword.id,
                symbols=codeword.symbols,
                max_erasures=codeword.max_erasures,
                worst_erasures=worst,
                recoverable=recoverable,
                worst_hits=tuple(worst_hits),
            )
        )

    return Report(codeword_reports=tuple(reports), all_recoverable=all_recoverable)

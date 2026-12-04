"""精确排程求解器。

搜索模型（题面 N <= 14 的规模下为穷举级别）：

* 资源 = 每个 ``(时隙, 线路)`` 对；同一资源至多放一个符号。资源按
  ``(slot, 线路规范序)`` 升序排列，一份日程就是一个严格递增的资源下标
  序列，序列上的码字编号序列即交织序列；按构造天然保证每个码字内符号
  保持原顺序，且同一时隙两条线路可以并发（它们是两个相邻资源）。
* 目标第一优先级是最短日程：最小的 ``last_slot``（最大被占用时隙坐标）。
  按“含可用线路的时隙”升序逐档迭代加深，只使用时隙 <= M 的资源，第一个
  存在可行日程的 M 即最优完成时隙。
* 每一档先用 :func:`horizon_is_feasible`（记忆化布尔 DFS，带资源余量与
  截止时隙必要裁剪）判断整档是否可能；不可能的档位直接跳过，避免对整档
  全不可行的交织序列做阶乘级枚举。
* 可行档上按码字编号升序**字典序枚举交织序列**（多重集排列，天然保证
  码字内顺序），对每个序列用 :func:`assign_word` 做资源分配 DFS（资源
  升序回溯，首个完整解即该序列下字典序最小的放置）；第一个成功的序列
  就是并列打破后的最优码字序列（先比码字编号序列，再比 (时隙,线路)）。
* 放置时按窗口组增量统计擦除数；任一码字在任一组下超过
  ``max_erasures`` 的转移立即剪枝。同一符号被组内多个重合窗口覆盖只计
  一次（每个符号只放置一次，每个组对该符号至多累加一次）。

该搜索对“网格资源分配 + 码字内顺序”模型是完备的：任何合法放置都可按
``(slot, line)`` 规范序排序成递增资源序列，排序后每个码字的符号下标仍
按原顺序出现；布尔可行性判定与字典序枚举使用同一套转移约束。

:func:`iter_lex_words` 与 :func:`assign_word` 也作为公开工具保留，便于
外部对照与自定义搜索。
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence

from .evaluate import evaluate_problem
from .model import (
    NoFeasibleSchedule,
    Problem,
    Schedule,
    SolveResult,
    Placement,
)

# 线路在同一时隙内的规范排序键：库内部线路已是字符串。
def _line_key(line: str) -> str:
    return line


def build_resources(
    problem: Problem, horizon: int | None = None
) -> tuple[tuple[int, str], ...]:
    """返回按发送总序排序的全部资源 ``(slot, line)``。

    ``horizon`` 给定时只保留 ``slot <= horizon`` 的资源。同一时隙内线路按
    线路名规范升序排列，使同拍并发的两条线路有确定的先后。
    """

    resources: set[tuple[int, str]] = set()
    for slot, lines in problem.availability.items():
        if horizon is not None and slot > horizon:
            continue
        for line in problem.lines_at(slot):
            resources.add((slot, line))
    return tuple(sorted(resources, key=lambda r: (r[0], _line_key(r[1]))))


def iter_lex_words(
    codeword_ids: Sequence[int], counts: Sequence[int]
) -> Iterator[tuple[int, ...]]:
    """按码字编号升序的字典序，生成所有满足各码字符号数的交织序列。"""

    remaining = list(counts)
    word: list[int] = []
    total = sum(counts)
    ids = tuple(codeword_ids)

    def backtrack() -> Iterator[tuple[int, ...]]:
        if len(word) == total:
            yield tuple(word)
            return
        for i, cid in enumerate(ids):
            if remaining[i] > 0:
                remaining[i] -= 1
                word.append(cid)
                yield from backtrack()
                word.pop()
                remaining[i] += 1

    yield from backtrack()


def _group_triggers(problem: Problem, resources: Sequence[tuple[int, str]]):
    """每个资源放置一个符号时，会触发哪些窗口组的擦除（每组至多一次）。"""

    window_lists = [
        [problem.window_by_id[wid] for wid in g.windows if wid in problem.window_by_id]
        for g in problem.groups
    ]
    triggers: list[tuple[int, ...]] = []
    for slot, line in resources:
        hit_groups: list[int] = []
        for gi, windows in enumerate(window_lists):
            if any(w.covers(slot, line) for w in windows):
                hit_groups.append(gi)
        triggers.append(tuple(hit_groups))
    return triggers


def assign_word(
    problem: Problem,
    word: Sequence[int],
    resources: Sequence[tuple[int, str]],
) -> tuple[int, ...] | None:
    """为固定交织序列寻找字典序最小的资源下标递增分配（DFS 回溯）。

    成功返回资源下标元组（长度等于符号数），失败返回 ``None``。
    """

    codeword_index = {c.id: i for i, c in enumerate(problem.codewords)}
    capacities = [c.max_erasures for c in problem.codewords]
    deadlines = {c.id: c.deadline for c in problem.codewords}
    group_count = len(problem.groups)

    triggers = _group_triggers(problem, resources)
    counts = [[0] * group_count for _ in problem.codewords]
    chosen: list[int] = []
    n_positions = len(word)
    n_resources = len(resources)

    def dfs(pos: int, last_r: int) -> tuple[int, ...] | None:
        if pos == n_positions:
            return tuple(chosen)

        cid = word[pos]
        ci = codeword_index[cid]
        deadline = deadlines[cid]
        cap = capacities[ci]

        for r in range(last_r + 1, n_resources):
            slot, _line = resources[r]
            if slot > deadline:
                # 资源按 (slot, line) 排序，之后的时隙只会更大。
                break

            hit = triggers[r]
            applied: list[int] = []
            feasible = True
            for gi in hit:
                counts[ci][gi] += 1
                applied.append(gi)
                if counts[ci][gi] > cap:
                    feasible = False

            if feasible:
                chosen.append(r)
                answer = dfs(pos + 1, r)
                if answer is not None:
                    return answer
                chosen.pop()

            for gi in applied:
                counts[ci][gi] -= 1

        return None

    return dfs(0, -1)


def horizon_is_feasible(
    problem: Problem,
    resources: Sequence[tuple[int, str]],
) -> tuple[bool, int]:
    """判断给定资源集上是否存在任一满足全部窗口组的日程。

    带记忆化的布尔 DFS（只问可行性，不做并列最优），用于在字典序交织
    枚举之前快速排除整档不可能的 horizon，避免对大量全不可行交织序列
    做阶乘级枚举。返回 ``(是否可行, 记忆化状态数)``。

    状态为 ``(各码字已放符号数, 上一资源下标, 各码字×各组擦除计数)``；
    转移与 :func:`assign_word` 完全相同的约束（资源严格递增、截止时隙、
    容量剪枝、重合窗口每组每符号至多计一次），因此判定是完备的。
    """

    codewords = tuple(sorted(problem.codewords, key=lambda c: c.id))
    k = len(codewords)
    sizes = tuple(c.symbols for c in codewords)
    deadlines = tuple(c.deadline for c in codewords)
    caps = tuple(c.max_erasures for c in codewords)
    group_count = len(problem.groups)
    total = sum(sizes)
    n_resources = len(resources)

    triggers = _group_triggers(problem, resources)
    initial_progress = (0,) * k
    initial_counts = tuple((0,) * group_count for _ in range(k))

    # 预计算：对每个码字 ci 和“上一资源下标” last_r，last_r 之后时隙
    # <= 该码字 deadline 的资源数（必要裁剪用，O(1) 查询）。
    deadline_remaining = [
        [0] * (n_resources + 1) for _ in range(k)
    ]  # [ci][last_r+1] 约定：索引 q = last_r+1 表示从资源 q 开始
    for ci in range(k):
        d = deadlines[ci]
        for q in range(n_resources + 1):
            cnt = 0
            for r in range(q, n_resources):
                if resources[r][0] > d:
                    break
                cnt += 1
            deadline_remaining[ci][q] = cnt

    failed: set[tuple[tuple[int, ...], int, tuple[tuple[int, ...], ...]]] = set()
    states_seen = 0

    def dfs(
        progress: tuple[int, ...],
        last_r: int,
        counts: tuple[tuple[int, ...], ...],
    ) -> bool:
        nonlocal states_seen
        state_key = (progress, last_r, counts)
        if state_key in failed:
            return False
        states_seen += 1

        placed = sum(progress)
        if placed == total:
            return True

        q = last_r + 1  # 下一个可用资源的起始下标
        remaining = total - placed
        # 必要裁剪：剩余符号数不能超过剩余资源数。
        if n_resources - q < remaining:
            failed.add(state_key)
            return False
        # 必要裁剪：每个码字剩余符号都需要落在其截止时隙之前的不同资源上。
        for ci in range(k):
            rem_ci = sizes[ci] - progress[ci]
            if rem_ci > 0 and deadline_remaining[ci][q] < rem_ci:
                failed.add(state_key)
                return False

        # 分支顺序：码字编号升序、资源升序，便于在可行档尽早命中解。
        for ci in range(k):
            if progress[ci] >= sizes[ci]:
                continue
            deadline = deadlines[ci]
            cap = caps[ci]
            new_progress = progress[:ci] + (progress[ci] + 1,) + progress[ci + 1 :]

            for r in range(q, n_resources):
                slot, _line = resources[r]
                if slot > deadline:
                    # 资源按 (slot, line) 排序，之后的时隙只会更大。
                    break

                hit = triggers[r]
                row = counts[ci]
                new_row = list(row)
                ok = True
                for gi in hit:
                    value = new_row[gi] + 1
                    if value > cap:
                        ok = False
                        break
                    new_row[gi] = value
                if not ok:
                    continue

                new_counts = counts[:ci] + (tuple(new_row),) + counts[ci + 1 :]
                if dfs(new_progress, r, new_counts):
                    return True

        failed.add(state_key)
        return False

    feasible = dfs(initial_progress, -1, initial_counts)
    return feasible, states_seen


def build_schedule(
    problem: Problem,
    word: Sequence[int],
    resource_indices: Sequence[int],
    resources: Sequence[tuple[int, str]],
) -> Schedule:
    """把交织序列与资源下标组装成 :class:`Schedule`，符号下标按码字内顺序编号。"""

    seen: dict[int, int] = {}
    placements: list[Placement] = []
    for cid, r in zip(word, resource_indices):
        symbol_index = seen.get(cid, 0)
        seen[cid] = symbol_index + 1
        slot, line = resources[r]
        placements.append(
            Placement(
                codeword_id=int(cid),
                symbol_index=symbol_index,
                slot=int(slot),
                line=str(line),
            )
        )
    return Schedule(tuple(placements))


def _horizon_necessary(problem: Problem, horizon: int, resource_count: int) -> bool:
    """裁剪不可能的 horizon：只检查必要条件（保证不会漏掉可行解）。"""

    if resource_count < problem.total_symbols:
        return False
    # 每个码字的 n_i 个符号都需要落在其 deadline 之前的不同资源上。
    for cw in problem.codewords:
        usable = sum(
            1
            for slot, _line in build_resources(problem, horizon)
            if slot <= cw.deadline
        )
        if usable < cw.symbols:
            return False
    return True


def solve_problem(problem: Problem) -> SolveResult:
    """求最优交织日程。

    返回 :class:`SolveResult`；题目合法但无可行日程时 ``feasible=False``
    （不抛异常）。非法输入由 :class:`Problem` 构造或
    :func:`validate_problem` 抛出 :class:`ProblemError`。
    """

    from .model import validate_problem

    validate_problem(problem)

    # 并列打破按码字编号升序，因此搜索使用的码字顺序与输入排列无关。
    ordered_codewords = tuple(sorted(problem.codewords, key=lambda c: c.id))
    ordered_problem = Problem(
        codewords=ordered_codewords,
        availability=problem.availability,
        windows=problem.windows,
        groups=problem.groups,
    )

    horizon_slots = tuple(
        sorted(slot for slot, lines in ordered_problem.availability.items() if lines)
    )

    states_explored = 0
    words_examined = 0
    tried_horizons: list[int] = []

    for horizon in horizon_slots:
        resources = build_resources(ordered_problem, horizon)
        if not _horizon_necessary(ordered_problem, horizon, len(resources)):
            continue
        tried_horizons.append(horizon)

        # 先用记忆化可行性判定整档是否可能；不可能则直接进入下一时隙档，
        # 避免对整档全部不可行的交织序列做阶乘级枚举。
        feasible, oracle_states = horizon_is_feasible(ordered_problem, resources)
        states_explored += oracle_states
        if not feasible:
            continue

        # 可行档：按码字编号字典序枚举交织序列，第一个能完成资源分配的
        # 序列即并列打破后的最优码字序列；assign_word 返回该序列下字典序
        # 最小的资源放置。
        ids = ordered_problem.codeword_ids
        counts = [c.symbols for c in ordered_codewords]
        for word in iter_lex_words(ids, counts):
            words_examined += 1
            indices = assign_word(ordered_problem, word, resources)
            if indices is None:
                continue
            schedule = build_schedule(ordered_problem, word, indices, resources)
            report = evaluate_problem(ordered_problem, schedule)
            # 求解过程中的增量剪枝已保证可恢复；报告再做一次独立完整核验。
            if not report.all_recoverable:
                continue
            return SolveResult(
                problem=ordered_problem,
                feasible=True,
                schedule=schedule,
                report=report,
                horizon_slots_tried=tuple(tried_horizons),
                states_explored=states_explored + words_examined,
            )

    return SolveResult(
        problem=ordered_problem,
        feasible=False,
        schedule=None,
        report=None,
        horizon_slots_tried=tuple(tried_horizons),
        states_explored=states_explored + words_examined,
    )


def solve_problem_strict(problem: Problem) -> SolveResult:
    """与 :func:`solve_problem` 相同，但无可行日程时抛出
    :class:`NoFeasibleSchedule`。"""

    result = solve_problem(problem)
    if not result.feasible:
        raise NoFeasibleSchedule(
            "不存在满足全部窗口组且各码字擦除不超过修复能力的日程"
            f"（已检查时隙档 {result.horizon_slots_tried}，"
            f"DP 状态数 {result.states_explored}）"
        )
    return result


def schedule_tie_key(schedule: Schedule) -> tuple:
    """完整并列键：``(完成时隙, 码字编号序列, (时隙,线路) 序列)``。

    求解器按此顺序搜索；该函数也供外部对任意候选日程做确定性排序/校验。
    """

    return (
        schedule.last_slot,
        schedule.word,
        tuple((p.slot, p.line) for p in schedule.placements),
    )

"""连续性判定引擎（纯函数，不依赖账本状态）。

判定语义（与题面逐条对应）：

1. 输入是某条款绑定的段落版本 ``(pid, version, [a,b))``、已认证会话、
   可见片段上报与遮挡时段。
2. 每条可见上报的每个字符窗口与时间区间构成一个 ``(时间 × 字符)`` 矩形；
   遮挡矩形从可见矩形中精确扣除（时间遮挡切时间，字符遮挡切字符）。
3. 只在**同一个 session** 内组装连续阅读片段（Episode）：两个原子若
   时间区间相交 / 相邻（受 ``gap_tolerance`` 控制）且字符窗口有**正长度
   重叠**（滚动重叠区），则在并查集意义下连通。连通分量即一条可接续的
   连续阅读轨道；跨设备 / 跨会话永远不会连通。
4. 一个 Episode 覆盖整条条款字符区间，且成员时间区间并集长度
   （停留时长，重叠上报不重复计）达到 ``required_seconds`` 时，引擎判定
   该条款在该会话内已读。
5. 确认时间 ``cutoff`` 作为评估右边界裁剪所有证据：确认之后的可见时间
   不计入。
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Optional, Sequence

from .model import (
    Clause,
    ClauseEvaluation,
    Episode,
    Occlusion,
    Session,
    SessionEvaluation,
    VisibilityReport,
)

EPS = 1e-9


# ---------------------------------------------------------------------------
# 区间工具
# ---------------------------------------------------------------------------

def merged_ranges(ranges: Sequence[tuple[int, int]]) -> list[list[int]]:
    """合并半开整数区间，返回排序后的 ``[[s, e), ...]``。"""
    if not ranges:
        return []
    ordered = sorted((int(s), int(e)) for s, e in ranges if e > s)
    merged: list[list[int]] = []
    for s, e in ordered:
        if not merged or s > merged[-1][1]:
            merged.append([s, e])
        elif e > merged[-1][1]:
            merged[-1][1] = e
    return merged


def union_time_length(intervals: Sequence[tuple[float, float]]) -> float:
    """半开时间区间并集长度。"""
    if not intervals:
        return 0.0
    ordered = sorted((float(s), float(e)) for s, e in intervals if e > s)
    total = 0.0
    cs, ce = ordered[0]
    for s, e in ordered[1:]:
        if s <= ce + EPS:
            if e > ce:
                ce = e
        else:
            total += ce - cs
            cs, ce = s, e
    total += ce - cs
    return total


def covers_interval(merged: Sequence[Sequence[int]], start: int, end: int) -> bool:
    """合并后的字符区间并集是否完整覆盖 ``[start, end)``。"""
    cur = start
    for s, e in merged:
        if s > cur:
            return False
        if e >= end:
            return True
        if e > cur:
            cur = e
    return cur >= end


def complement_ranges(merged: Sequence[Sequence[int]], start: int, end: int) -> list[list[int]]:
    """``[start,end)`` 中未被 merged 覆盖的子区间。"""
    gaps: list[list[int]] = []
    cur = start
    for s, e in merged:
        if s > cur:
            gaps.append([cur, min(s, end)])
        if e > cur:
            cur = min(e, end)
        if cur >= end:
            break
    if cur < end:
        gaps.append([cur, end])
    return [g for g in gaps if g[1] > g[0]]


# ---------------------------------------------------------------------------
# 时间 × 字符 矩形裁剪
# ---------------------------------------------------------------------------

# 矩形 = (t0, t1, w0, w1)，均为半开；字符维不使用 None（调用前已与条款求交）。
Rect = tuple[float, float, int, int]


def subtract_rect(rect: Rect, cut: tuple[Optional[float], Optional[float],
                                           Optional[int], Optional[int]]) -> list[Rect]:
    """从 ``rect`` 中扣除轴对齐裁剪矩形 ``cut``（None 表示该维无限）。

    返回扣除后至多 4 个互不重叠的矩形。
    """
    t0, t1, w0, w1 = rect
    ct0, ct1, cw0, cw1 = cut

    it0 = t0 if ct0 is None else max(t0, ct0)
    it1 = t1 if ct1 is None else min(t1, ct1)
    iw0 = w0 if cw0 is None else max(w0, cw0)
    iw1 = w1 if cw1 is None else min(w1, cw1)

    # 两矩形不相交
    if it1 <= it0 + EPS or iw1 <= iw0:
        return [rect]

    pieces: list[Rect] = []
    # 时间维左侧条带
    if t0 < it0 - EPS:
        pieces.append((t0, it0, w0, w1))
    # 时间维右侧条带
    if it1 < t1 - EPS:
        pieces.append((it1, t1, w0, w1))
    # 与裁剪时间重叠的中段：字符维左 / 右条带
    if w0 < iw0:
        pieces.append((it0, it1, w0, iw0))
    if iw1 < w1:
        pieces.append((it0, it1, iw1, w1))
    return pieces


def subtract_rects(rects: Sequence[Rect], cut: tuple[Optional[float], Optional[float],
                                                      Optional[int], Optional[int]]) -> list[Rect]:
    out: list[Rect] = []
    for r in rects:
        out.extend(subtract_rect(r, cut))
    return out


def occlusion_cuts(occlusion: Occlusion, paragraph_id: str, version: str
                  ) -> list[tuple[Optional[float], Optional[float], Optional[int], Optional[int]]]:
    """把一条遮挡转成若干裁剪矩形（仅保留与目标段落版本相关的部分）。"""
    if occlusion.ranges is None:
        # 全屏 / 全内容遮挡：字符维无限
        return [(occlusion.start, occlusion.end, None, None)]
    cuts: list[tuple[Optional[float], Optional[float], Optional[int], Optional[int]]] = []
    for r in occlusion.ranges:
        if r.paragraph_id == paragraph_id and r.version == version:
            cuts.append((occlusion.start, occlusion.end, r.start, r.end))
    return cuts


# ---------------------------------------------------------------------------
# 原子与片段
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Atom:
    atom_id: str
    observation_id: str
    session_id: str
    device_id: str
    t0: float
    t1: float
    w0: int
    w1: int


def _linked(a: Atom, b: Atom, gap_tolerance: float) -> bool:
    """两个原子能否作为同一连续阅读轨道上的相邻接续。

    必须同时满足：时间区间相交 / 相邻（允许 gap_tolerance 的上报抖动），
    且字符窗口存在正长度重叠（滚动重叠区；仅端点相接不算重叠）。
    """
    time_gap = max(a.t0, b.t0) - min(a.t1, b.t1)
    if time_gap > gap_tolerance + EPS:
        return False
    char_overlap = min(a.w1, b.w1) - max(a.w0, b.w0)
    return char_overlap > 0


def _episode_id(atom_ids: Sequence[str]) -> str:
    import hashlib

    h = hashlib.sha1("|".join(sorted(atom_ids)).encode("utf-8")).hexdigest()[:12]
    return f"ep_{h}"


def _make_episode(clause: Clause, session_id: str, device_id: str,
                  atoms: Sequence[Atom]) -> Episode:
    atom_ids = [a.atom_id for a in atoms]
    obs_ids = sorted({a.observation_id for a in atoms})
    dwell = union_time_length([(a.t0, a.t1) for a in atoms])
    covered = merged_ranges([(a.w0, a.w1) for a in atoms])
    full = covers_interval(covered, clause.start, clause.end)
    qualifies = full and dwell + EPS >= clause.required_seconds
    return Episode(
        episode_id=_episode_id(atom_ids),
        clause_id=clause.clause_id,
        session_id=session_id,
        device_id=device_id,
        atom_ids=atom_ids,
        observation_ids=obs_ids,
        time_start=min(a.t0 for a in atoms),
        time_end=max(a.t1 for a in atoms),
        dwell_seconds=round(dwell, 9),
        covered_ranges=covered,
        covers_full_clause=full,
        qualifies=qualifies,
        link_count=max(0, len(atoms) - 1),
    )


def build_atoms(
    clause: Clause,
    sessions: dict[str, Session],
    observations: Sequence[VisibilityReport],
    occlusions: Sequence[Occlusion],
    cutoff: Optional[float] = None,
) -> dict[str, list[Atom]]:
    """按会话收集条款相关的可见原子（已扣除遮挡、已裁剪确认时间）。"""
    atoms_by_session: dict[str, list[Atom]] = defaultdict(list)

    for obs in observations:
        sess = sessions.get(obs.session_id)
        if sess is None or not sess.authenticated:
            # 未认证 / 未知会话的证据不参与已读判定（账本层会单独统计）。
            continue

        ot0, ot1 = obs.start, obs.end
        if cutoff is not None:
            ot1 = min(ot1, cutoff)
        if ot1 - ot0 <= EPS:
            continue

        for ri, rng in enumerate(obs.ranges):
            if rng.paragraph_id != clause.paragraph_id or rng.version != clause.version:
                continue
            w0 = max(rng.start, clause.start)
            w1 = min(rng.end, clause.end)
            if w1 <= w0:
                continue

            rects: list[Rect] = [(ot0, ot1, w0, w1)]
            for oc in occlusions:
                if oc.session_id is not None and oc.session_id != obs.session_id:
                    continue
                for cut in occlusion_cuts(oc, clause.paragraph_id, clause.version):
                    rects = subtract_rects(rects, cut)

            for ai, (t0, t1, aw0, aw1) in enumerate(rects):
                if t1 - t0 <= EPS or aw1 - aw0 <= 0:
                    continue
                atoms_by_session[obs.session_id].append(
                    Atom(
                        atom_id=f"{obs.observation_id}#r{ri}#a{ai}",
                        observation_id=obs.observation_id,
                        session_id=obs.session_id,
                        device_id=sess.device_id,
                        t0=t0,
                        t1=t1,
                        w0=aw0,
                        w1=aw1,
                    )
                )

    return dict(atoms_by_session)


def build_episodes(clause: Clause, session_id: str, device_id: str,
                   atoms: Sequence[Atom], gap_tolerance: float) -> list[Episode]:
    """用并查集把可接续原子聚成连续阅读片段，按开始时间排序返回。"""
    n = len(atoms)
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(x: int, y: int) -> None:
        rx, ry = find(x), find(y)
        if rx != ry:
            parent[max(rx, ry)] = min(rx, ry)

    for i in range(n):
        for j in range(i + 1, n):
            if _linked(atoms[i], atoms[j], gap_tolerance):
                union(i, j)

    groups: dict[int, list[Atom]] = defaultdict(list)
    for i, atom in enumerate(atoms):
        groups[find(i)].append(atom)

    episodes = [
        _make_episode(clause, session_id, device_id, sorted(group, key=lambda a: (a.t0, a.w0, a.atom_id)))
        for group in groups.values()
    ]
    episodes.sort(key=lambda e: (e.time_start, e.episode_id))
    return episodes


def evaluate_clause(
    clause: Clause,
    sessions: dict[str, Session],
    observations: Sequence[VisibilityReport],
    occlusions: Sequence[Occlusion],
    cutoff: Optional[float] = None,
    gap_tolerance: float = 0.0,
) -> ClauseEvaluation:
    """评估单个条款：逐会话给出连续片段与是否已读。"""
    atoms_by_session = build_atoms(
        clause, sessions, observations, occlusions, cutoff=cutoff
    )

    session_evals: list[SessionEvaluation] = []
    all_windows: list[tuple[int, int]] = []
    satisfied = False

    for sid, atoms in sorted(atoms_by_session.items()):
        sess = sessions[sid]
        episodes = build_episodes(clause, sid, sess.device_id, atoms, gap_tolerance)
        for ep in episodes:
            all_windows.extend((r[0], r[1]) for r in ep.covered_ranges)
            if ep.qualifies:
                satisfied = True

        full_cover_eps = [e for e in episodes if e.covers_full_clause]
        best = max(
            episodes,
            key=lambda e: (e.covers_full_clause, e.dwell_seconds, e.time_end),
            default=None,
        )
        best_dwell = best.dwell_seconds if best is not None else 0.0
        best_full = bool(best is not None and best.covers_full_clause)
        best_covered = best.covered_ranges if best is not None else []
        uncovered = complement_ranges(best_covered, clause.start, clause.end)

        session_evals.append(
            SessionEvaluation(
                session_id=sid,
                device_id=sess.device_id,
                authenticated=True,
                atom_count=len(atoms),
                episodes=episodes,
                best_dwell_seconds=round(best_dwell, 9),
                best_full_cover=best_full,
                best_covered_ranges=best_covered,
                uncovered_ranges=uncovered,
            )
        )

    never_visible = complement_ranges(merged_ranges(all_windows), clause.start, clause.end)

    # 统计指向本条款绑定、但来自未认证 / 未知会话的观察条数（供报告归因）。
    unauth_count = 0
    for obs in observations:
        if not any(r.paragraph_id == clause.paragraph_id and r.version == clause.version
                   and max(r.start, clause.start) < min(r.end, clause.end)
                   for r in obs.ranges):
            continue
        sess = sessions.get(obs.session_id)
        if sess is None or not sess.authenticated:
            unauth_count += 1

    return ClauseEvaluation(
        clause_id=clause.clause_id,
        paragraph_id=clause.paragraph_id,
        version=clause.version,
        start=clause.start,
        end=clause.end,
        required_seconds=clause.required_seconds,
        cutoff=cutoff,
        gap_tolerance=gap_tolerance,
        satisfied_by_engine=satisfied,
        never_visible_ranges=never_visible,
        sessions=session_evals,
        unauthenticated_observation_count=unauth_count,
    )

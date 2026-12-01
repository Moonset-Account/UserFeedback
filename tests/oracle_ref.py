"""Independent brute-force oracle for the online forced-alignment tests.

This module deliberately does NOT import the kernel implementation: it
re-implements the state lattice, transition legality, viability filtering and
the consensus rule directly from the task statement, then enumerates every
legal path.  Tests compare the kernel against this oracle at every shard
boundary and against whole-segment enumeration at stream end.
"""

from __future__ import annotations

from typing import Any, Mapping, Sequence


# ---------------------------------------------------------------------------
# Graph (written independently from online_forced_align.kernel)
# ---------------------------------------------------------------------------


def make_states(tokens: Sequence[Any], blank: Any):
    """Return list of (state_id, kind, token_index, label)."""
    states = [(0, "blank", -1, blank)]
    for k, token in enumerate(tokens):
        states.append((len(states), "token", k, token))
        states.append((len(states), "blank", -1, blank))
    return states


def _skip_allowed(states, src: int, dst: int) -> bool:
    if dst != src + 2:
        return False
    s, d = states[src], states[dst]
    return (
        s[1] == "token"
        and d[1] == "token"
        and d[2] == s[2] + 1
        and d[3] != s[3]  # adjacent words differ -> blank may be skipped
    )


def successors(states, p: int):
    out = [p]  # stay
    if p + 1 < len(states):
        out.append(p + 1)  # advance one cell
    if p + 2 < len(states) and _skip_allowed(states, p, p + 2):
        out.append(p + 2)  # skip the blank between two different words
    return out


def terminal_ids(n_tokens: int):
    if n_tokens == 0:
        return (0,)
    return (2 * n_tokens - 1, 2 * n_tokens)


def distances_to_end(states, terminals):
    inf = 10**18
    dist = [inf] * len(states)
    for t in terminals:
        dist[t] = 0
    term_set = set(terminals)
    for p in range(len(states) - 1, -1, -1):
        if p in term_set:
            continue
        if p + 1 < len(states):
            dist[p] = min(dist[p], 1 + dist[p + 1])
        if p + 2 < len(states) and _skip_allowed(states, p, p + 2):
            dist[p] = min(dist[p], 1 + dist[p + 2])
    return dist


# ---------------------------------------------------------------------------
# Scoring / enumeration
# ---------------------------------------------------------------------------


def frame_score(frame: Any, labels: Sequence[Any], label_index: Mapping[Any, int],
                states, t: int, p: int) -> int:
    label = states[p][3]
    if isinstance(frame, Mapping):
        return int(frame[label])
    return int(frame[label_index[label]])


def enumerate_partial_paths(tokens, blank, labels, label_index, frames, f: int):
    """All legal state sequences of length ``f`` (frames 0..f-1).

    The virtual position before frame 0 is state 0 (the leading blank).
    """
    states = make_states(tokens, blank)
    results: list[tuple[int, tuple[int, ...]]] = []

    def dfs(t: int, previous: int, seq: list[int], score: int) -> None:
        if t == f:
            results.append((score, tuple(seq)))
            return
        for p in successors(states, previous):
            dfs(
                t + 1,
                p,
                seq + [p],
                score + frame_score(frames[t], labels, label_index, states, t, p),
            )

    dfs(0, 0, [], 0)
    return states, results


def checkpoint_reference(tokens, blank, labels, frames, total_frames: int, f: int):
    """Reference streaming publication rule at checkpoint after ``f`` frames.

    Returns ``(locked_length, candidate_states, union_best_paths)`` where
    union_best_paths contains every tied-best path of every viable end state.
    """
    label_index = {label: i for i, label in enumerate(labels)}
    states, paths = enumerate_partial_paths(
        tokens, blank, labels, label_index, frames, f
    )
    terminals = terminal_ids(len(tokens))
    dist = distances_to_end(states, terminals)
    remaining = total_frames - f

    by_end: dict[int, list[tuple[int, tuple[int, ...]]]] = {}
    for score, seq in paths:
        by_end.setdefault(seq[-1], []).append((score, seq))

    candidates = sorted(
        p for p in by_end if dist[p] <= remaining
    )
    union: list[tuple[int, ...]] = []
    for p in candidates:
        entries = by_end[p]
        best = max(score for score, _ in entries)
        union.extend(seq for score, seq in entries if score == best)

    length = 0
    if union:
        for t in range(f):
            if len({seq[t] for seq in union}) == 1:
                length = t + 1
            else:
                break
    return length, tuple(candidates), union, states


def full_enumeration(tokens, blank, labels, frames):
    """Whole-request enumeration restricted to the two legal terminals.

    Returns ``(best_score, top_paths, winner_terminals, common_prefix_length,
    frame_state_sets)``.
    """
    label_index = {label: i for i, label in enumerate(labels)}
    states = make_states(tokens, blank)
    terminals = terminal_ids(len(tokens))
    results: list[tuple[int, tuple[int, ...]]] = []

    def dfs(t: int, previous: int, seq: list[int], score: int) -> None:
        if t == len(frames):
            if seq[-1] in terminals:
                results.append((score, tuple(seq)))
            return
        for p in successors(states, previous):
            dfs(
                t + 1,
                p,
                seq + [p],
                score + frame_score(frames[t], labels, label_index, states, t, p),
            )

    dfs(0, 0, [], 0)
    if not results:
        raise AssertionError("no legal terminal path for the synthetic case")
    best_score = max(score for score, _ in results)
    top = [seq for score, seq in results if score == best_score]

    end_best = {p: -10**18 for p in terminals}
    for score, seq in results:
        end_best[seq[-1]] = max(end_best[seq[-1]], score)
    winners = tuple(p for p in terminals if end_best[p] == best_score)

    t_count = len(frames)
    frame_sets = tuple(
        tuple(sorted({seq[t] for seq in top})) for t in range(t_count)
    )
    common = 0
    for states_at_t in frame_sets:
        if len(states_at_t) == 1:
            common += 1
        else:
            break
    return best_score, tuple(top), winners, common, frame_sets, states

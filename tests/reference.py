"""Exhaustive reference checker used only by the test suite.

Re-derives the hypothesis space straight from the definitions and computes
the minimax depth by brute force, independently of the planner's incremental
``_split`` / ``_depth`` implementation.  A state is the vector of disagreement
counts per still-admissible commit; two states are equal only when both the
candidate set and every count agree.
"""

from regression_localizer import FAIL, MAX_FLIPS, PASS, implied_outcome

INF = float("inf")


def blame(graph, records):
    """Disagreement count for each still-admissible commit.

    Candidates past the budget are dropped entirely; they can never come
    back, so keeping them would make the state space infinite without
    affecting any decision.
    """
    anc = {c: graph.ancestors(c) for c in graph.commits}
    out = {}
    for cand in graph.commits:
        n = sum(
            1
            for commit, observed in records
            if implied_outcome(anc, cand, commit) != observed
        )
        if n <= MAX_FLIPS:
            out[cand] = n
    return out


def survivors(graph, records):
    """Commit names still admissible under the one-flip budget."""
    return sorted(blame(graph, records))


def separable(graph, probes, candidates):
    anc = {c: graph.ancestors(c) for c in graph.commits}
    for probe in probes:
        if len({implied_outcome(anc, c, probe) for c in candidates}) > 1:
            return True
    return False


def brute_depth(graph, probes, records):
    """Reference minimax depth: worst-case further runs under any strategy.

    ``inf`` means no sequence of runs guarantees resolution.
    """
    anc = {c: graph.ancestors(c) for c in graph.commits}
    memo = {}

    def depth(recs):
        counts = blame(graph, recs)
        state = frozenset(counts.items())
        if state in memo:
            return memo[state]
        cands = sorted(counts)
        if len(cands) <= 1 or not separable(graph, probes, cands):
            memo[state] = 0
            return 0
        best = INF
        for probe in sorted(probes):
            worst = 0
            for answer in (FAIL, PASS):
                child_counts = blame(graph, recs + ((probe, answer),))
                if not child_counts:
                    continue  # adversary cannot produce this answer
                if child_counts == counts:
                    worst = INF  # identical state: adversary repeats forever
                    break
                worst = max(worst, depth(recs + ((probe, answer),)))
                if worst >= best:
                    break
            if worst < INF:
                best = min(best, 1 + worst)
        memo[state] = best
        return best

    return depth(tuple(records))

#ifndef SOLVER_H
#define SOLVER_H

#include <cstdint>
#include <vector>

using i64 = int64_t;
using u64 = uint64_t;
using VI = std::vector<int>;
using Out = std::vector<u64>;

// Functional graph: every node i has exactly one successor next[i], or
// next[i] == -1 meaning the walk exits the graph.
//
// For every start node s the output contains a pair of values:
//   out[2*s]     = non-cyclic step count:
//                    steps before the walk first reaches a node already seen
//                    on this walk, or the total number of steps (including
//                    the last one) when the walk exits;
//   out[2*s + 1] = cycle length entered (0 when the walk exits).
//
// Runs in O(n) time and O(n) memory:
//   1. Kahn peeling over reverse edges removes every non-cycle node;
//   2. surviving nodes are the cycle members, each gets (0, cycle length);
//   3. peeled nodes are replayed in reverse peeling order, inheriting the
//      answer of their unique successor with one extra non-cyclic step.
static inline Out solve(const VI& next) {
    const int n = static_cast<int>(next.size());
    Out out(2 * static_cast<size_t>(n), 0);
    if (n == 0) return out;

    VI indeg(n, 0);
    for (int i = 0; i < n; ++i) {
        if (next[i] >= 0) ++indeg[next[i]];
    }

    // Kahn queue implemented as an array-backed ring-free queue: order is
    // only needed to reverse it later, so a plain vector works.
    VI queue;
    queue.reserve(n);
    for (int i = 0; i < n; ++i) {
        if (indeg[i] == 0) queue.push_back(i);
    }

    for (size_t head = 0; head < queue.size(); ++head) {
        const int x = queue[head];
        const int y = next[x];
        if (y >= 0 && --indeg[y] == 0) queue.push_back(y);
    }

    // Nodes never peeled belong to cycles.
    for (int i = 0; i < n; ++i) {
        if (indeg[i] <= 0) continue;
        int len = 0;
        int x = i;
        do {
            indeg[x] = 0;   // mark as visited cycle member
            ++len;
            x = next[x];
        } while (x != i);
        x = i;
        do {
            out[2 * static_cast<size_t>(x) + 1] = static_cast<u64>(len);
            x = next[x];
        } while (x != i);
    }

    // Non-cycle nodes, in reverse peeling order: successors are already
    // resolved (either another non-cycle node peeled later, a cycle node,
    // or an exit).
    for (int k = static_cast<int>(queue.size()) - 1; k >= 0; --k) {
        const int x = queue[k];
        const int y = next[x];
        const size_t bx = 2 * static_cast<size_t>(x);
        if (y < 0) {
            out[bx] = 1;       // the last step leaving the graph counts
            out[bx + 1] = 0;
        } else {
            const size_t by = 2 * static_cast<size_t>(y);
            out[bx] = out[by] + 1;
            out[bx + 1] = out[by + 1];
        }
    }

    return out;
}

#endif

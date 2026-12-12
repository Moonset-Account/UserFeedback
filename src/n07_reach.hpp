#pragma once

#include <cstddef>
#include <cstdint>
#include <stdexcept>
#include <vector>

namespace n07 {

using Count = std::uint64_t;

// Counts the distinct vertices reachable from every node.
//
// The published N07 generator only creates edges i -> j with j < i, so the
// numeric order is a topological order.  For each row i, reach[i] is the union
// of every directly referenced dependency and all reachable sets of those
// dependencies.  A 2700-bit set is stored as 64-bit words; duplicate edges
// and repeated convergence are handled by idempotent bitwise OR.
//
// Node i itself is never inserted: every edge points to a smaller ID.
inline std::vector<Count> count_reachable_by_earlier_ids(
    const std::vector<std::vector<int>>& links) {
    const int n = static_cast<int>(links.size());
    const int words = (n + 63) / 64;

    // Flat row-major storage keeps the working set contiguous.
    std::vector<std::uint64_t> reach(static_cast<std::size_t>(n) *
                                         static_cast<std::size_t>(words),
                                     0);
    std::vector<Count> answer(static_cast<std::size_t>(n), 0);

    for (int i = 0; i < n; ++i) {
        std::uint64_t* row =
            reach.data() + static_cast<std::size_t>(i) * words;

        for (int dependency : links[static_cast<std::size_t>(i)]) {
            if (dependency < 0 || dependency >= n) {
                throw std::out_of_range("dependency node id is outside [0, n)");
            }
            if (dependency >= i) {
                throw std::invalid_argument(
                    "this solver requires edges to reference earlier nodes");
            }

            // The directly referenced node is reachable.
            row[dependency >> 6] |=
                std::uint64_t{1} << (dependency & 63);

            // Merge the complete closure of this dependency.
            const std::uint64_t* predecessor =
                reach.data() +
                static_cast<std::size_t>(dependency) * words;
            for (int w = 0; w < words; ++w) {
                row[w] |= predecessor[w];
            }
        }

        Count distinct = 0;
        for (int w = 0; w < words; ++w) {
            distinct += static_cast<Count>(__builtin_popcountll(row[w]));
        }
        answer[static_cast<std::size_t>(i)] = distinct;
    }

    return answer;
}

}  // namespace n07

#ifndef N23_SOLVER_HPP
#define N23_SOLVER_HPP

#include <algorithm>
#include <cstdint>
#include <vector>

// Slot scheduler equivalent to the reference implementation in N23.cpp:
//   * each slot keeps the earliest time it becomes available again;
//   * a job (t, d, h) first applies an optional pause notice h:
//         ready[h] = max(ready[h], t + 33);
//   * then the smallest slot id with ready[id] <= t is chosen, its
//     ready time becomes t + d, and the id is emitted;
//   * if every slot is busy, -1 is emitted.
//
// The reference scans all n slots for every job (O(q*n)).
// This version keeps the minimum ready time of every segment in a
// segment tree, so each job costs O(log n):
//   * "first index with ready <= t" is a single tree descent;
//   * point updates (pause / assignment) cost O(log n).

namespace n23 {

using i64 = std::int64_t;
using u64 = std::uint64_t;
using Out = std::vector<u64>;

struct Job {
    int t;
    int d;
    int closed; // pause notice slot, or -1
};

class Scheduler {
public:
    explicit Scheduler(int n)
        : n_(n), size_(1), ready_(n, 0) {
        while (size_ < n) size_ <<= 1;
        tree_.assign(static_cast<std::size_t>(size_) * 2, kInf);
        // Real leaves start at 0; padding leaves stay at kInf so they
        // are never selected by first_ready_le.
        for (int i = 0; i < n; ++i)
            tree_[static_cast<std::size_t>(size_) + i] = 0;
        for (int i = size_ - 1; i >= 1; --i)
            pull(i);
    }

    // Processes one job at time t with duration d and an optional pause
    // notice on slot h (h < 0 means no notice). Returns the chosen slot
    // id, or -1 when all slots are unavailable at time t.
    int run_job(int t, int d, int h) {
        if (h >= 0) {
            int nt = t + 33;
            if (ready_[h] < nt) {
                ready_[h] = nt;
                update(h, nt);
            }
        }
        int id = first_ready_le(t);
        if (id < 0) return -1;
        ready_[id] = t + d;
        update(id, t + d);
        return id;
    }

    const std::vector<int>& ready() const { return ready_; }

private:
    static constexpr int kInf = (1 << 30);

    void pull(int node) {
        tree_[node] = std::min(tree_[static_cast<std::size_t>(node) * 2],
                               tree_[static_cast<std::size_t>(node) * 2 + 1]);
    }

    void update(int pos, int value) {
        int node = size_ + pos;
        tree_[static_cast<std::size_t>(node)] = value;
        for (node >>= 1; node >= 1; node >>= 1) {
            int before = tree_[static_cast<std::size_t>(node)];
            pull(node);
            if (tree_[static_cast<std::size_t>(node)] == before) {
                // Ancestors cannot change once this node's minimum is stable.
                break;
            }
        }
    }

    // Returns the smallest index whose ready time is <= limit, or -1.
    int first_ready_le(int limit) const {
        if (tree_[1] > limit) return -1;
        int node = 1;
        while (node < size_) {
            int left = node * 2;
            if (tree_[static_cast<std::size_t>(left)] <= limit)
                node = left;
            else
                node = left + 1;
        }
        int id = node - size_;
        return id < n_ ? id : -1;
    }

    int n_;
    int size_;
    std::vector<int> ready_;
    std::vector<int> tree_;
};

inline Out solve(int n, const std::vector<Job>& requests) {
    Scheduler scheduler(n);
    Out out;
    out.reserve(requests.size());
    for (const Job& job : requests) {
        int id = scheduler.run_job(job.t, job.d, job.closed);
        out.push_back(static_cast<u64>(id)); // -1 becomes uint64 max, as in N23.cpp
    }
    return out;
}

} // namespace n23

#endif

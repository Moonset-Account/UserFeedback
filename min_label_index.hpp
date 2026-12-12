#ifndef MIN_LABEL_INDEX_HPP
#define MIN_LABEL_INDEX_HPP

// Query structure for the classifier-replay problem:
//
//   Given per-category frequencies counts[0..m-1] and a threshold t, answer
//   the smallest label l with counts[l] >= t, or -1 when no such label exists.
//   Threshold 0 admits labels that never occurred (count 0), so for t == 0 the
//   answer is label 0 whenever at least one label exists.
//
// The answers are fully characterised by the prefix maxima of counts:
//
//   P[l] = max(counts[0..l])         (non-decreasing in l)
//
//   answer(t) = first l with P[l] >= t  (or -1 when t > P[m-1])
//
// This is exact for every distribution, including heavily skewed ones: if the
// first index whose prefix maximum reaches t is l, then that maximum must
// actually be counts[l], because earlier indices would otherwise already have
// reached t.
//
// Rather than binary-searching P for every query, we materialise the inverse
// map.  P only changes when a new running maximum is reached, so label l owns
// the contiguous threshold range (previous_max, counts[l]].  Filling that
// range in increasing-label order is O(max_count + m) work, after which every
// query is a single table lookup.
//
// Memory: max_count + 1 entries in the default dense path.  Since the counts
// are produced by replaying n IDs, max_count <= n, so that table is O(n); the
// sparse fallback bounds it by O(m) for arbitrarily large hand-fed counts.

#include <cstddef>
#include <cstdint>
#include <vector>

namespace fml {

class MinLabelIndex {
public:
    // Dense build is only a memory concern, never a time concern: if the
    // counts come from replaying n IDs then max_count <= n, so the table is
    // O(n) entries and the whole build stays O(n + labels + q).  The cap keeps
    // pathological hand-fed counts from allocating unbounded memory; past it
    // we fall back to prefix maxima plus binary search, which is O(labels) in
    // space and O(log labels) per query.
    static constexpr std::uint32_t kDenseLimit = 1u << 21;

    // Build the index from per-label frequencies.
    void build(const std::vector<std::uint32_t>& counts) {
        n_labels_ = counts.size();
        max_count_ = 0;
        for (std::uint32_t c : counts) {
            if (c > max_count_) max_count_ = c;
        }
        prefix_max_.clear();
        table_.clear();
        if (n_labels_ == 0) {
            dense_ = false;
            return;
        }
        if (max_count_ <= kDenseLimit) {
            dense_ = true;
            // Answers live in [0, max_count_]; larger thresholds are impossible.
            table_.resize(static_cast<std::size_t>(max_count_) + 1);
            // Threshold 0: every label qualifies (count >= 0), smallest is 0.
            table_[0] = 0;
            std::uint32_t running = 0;
            for (std::size_t l = 0; l < n_labels_; ++l) {
                const std::uint32_t c = counts[l];
                if (c > running) {
                    // Labels are visited in increasing order, so l is the
                    // smallest label able to satisfy any threshold in
                    // (running, c].
                    for (std::uint32_t t = running + 1; t <= c; ++t) {
                        table_[t] = static_cast<int>(l);
                    }
                    running = c;
                }
            }
            return;
        }
        // Sparse fallback: store only the non-decreasing prefix maxima.
        dense_ = false;
        prefix_max_.resize(n_labels_);
        std::uint32_t running = 0;
        for (std::size_t l = 0; l < n_labels_; ++l) {
            if (counts[l] > running) running = counts[l];
            prefix_max_[l] = running;
        }
    }

    // Smallest label with counts[label] >= t, or -1 if none.
    int query(int t) const {
        if (n_labels_ == 0) return -1;
        if (t <= 0) return 0;  // all labels satisfy t <= 0
        if (static_cast<std::uint64_t>(t) > max_count_) return -1;
        if (dense_) return table_[static_cast<std::size_t>(t)];
        // First index whose prefix maximum reaches t.
        const std::uint32_t target = static_cast<std::uint32_t>(t);
        std::size_t lo = 0, hi = n_labels_;
        while (lo < hi) {
            const std::size_t mid = lo + (hi - lo) / 2;
            if (prefix_max_[mid] >= target) hi = mid;
            else lo = mid + 1;
        }
        return lo < n_labels_ ? static_cast<int>(lo) : -1;
    }

    std::size_t label_count() const { return n_labels_; }
    std::uint32_t max_count() const { return max_count_; }
    bool dense() const { return dense_; }

private:
    std::vector<int> table_;
    std::vector<std::uint32_t> prefix_max_;
    std::size_t n_labels_ = 0;
    std::uint32_t max_count_ = 0;
    bool dense_ = false;
};

}  // namespace fml

#endif  // MIN_LABEL_INDEX_HPP

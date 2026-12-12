// Core lookup structure for problem N13.
//
// Semantics (as specified):
//   * A run-length encoded array is given by `n` segments (len[i], value[i]).
//   * Segment lengths may be zero; segment values may be negative.
//   * A query is a zero-based position `x` in the expanded array.
//   * Length-zero segments occupy no position, so a position that falls on a
//     segment boundary belongs to the next non-empty segment (the "right side").
//   * Any out-of-range position (x < 0 or x >= total length) returns 1001.
//
// The reference implementation answers each query by scanning all segments.
// Here the non-empty segments are indexed by their prefix sums and each query
// is answered with one binary search, which is O(log n) per query.
#pragma once

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <vector>

namespace segl {

using i64 = std::int64_t;

inline constexpr i64 kOutOfRange = 1001;

class Lookup {
  public:
    // len[i] <= 0 cells are empty and never own a position.
    template <class Len, class Val>
    void build(const Len* len, const Val* val, std::size_t n) {
        prefix_.clear();
        values_.clear();
        prefix_.reserve(n);
        values_.reserve(n);
        i64 acc = 0;
        for (std::size_t i = 0; i < n; ++i) {
            const i64 l = static_cast<i64>(len[i]);
            if (l > 0) {
                acc += l;
                prefix_.push_back(acc);
                values_.push_back(static_cast<i64>(val[i]));
            }
        }
        total_ = acc;
    }

    // Answer one zero-based position query.
    i64 find(i64 x) const {
        if (x < 0 || x >= total_) return kOutOfRange;
        // First non-empty segment whose right end is strictly past x.
        const auto it = std::upper_bound(prefix_.begin(), prefix_.end(), x);
        const std::size_t k = static_cast<std::size_t>(it - prefix_.begin());
        return values_[k];
    }

    i64 total() const { return total_; }
    std::size_t segment_count() const { return values_.size(); }

  private:
    std::vector<i64> prefix_;  // cumulative lengths of non-empty segments
    std::vector<i64> values_;  // values of those segments, in order
    i64 total_ = 0;
};

}  // namespace segl

// Fast lexicographically-minimal cyclic rotation with exact tie rule.
//
// Contract (matches the published reference N11.cpp exactly):
//   For a table s of length n, consider the n cyclic rotations
//   R_j = s[j..n) + s[0..j), j = 0..n-1.
//   Return the offset j whose rotation is lexicographically smallest;
//   if several offsets yield byte-identical minimal rotations
//   (periodic tables, including an all-equal table where every offset
//   ties), return the SMALLEST such offset.
//
// Complexity: O(n) time and O(n) bytes of temporary storage per table
// (one doubled copy of the row).  On the shipped 500 x 1300 workload
// this is tens of times faster than the reference's O(n^2) scan.
//
// Algorithm: the classic two-candidate elimination (minimum
// representation) scan, run over d = s + s so no modular indexing is
// needed in the hot loop.  Invariant: candidates i and j are the only
// starts that can still hold a globally minimal rotation; every start
// skipped by a jump was proved strictly larger than the opposing
// candidate at the first differing byte.
//   * On a strict mismatch the losing pointer jumps past the matched
//     prefix (those offsets cannot be minimal).
//   * If n equal bytes are matched (k == n), the two rotations are
//     identical and the loop ends with both pointers in [0, n);
//     returning min(i, j) keeps the earlier offset of that tied class.
//   * If one pointer advances out of [0, n), the other pointer is the
//     unique surviving minimal candidate, and no smaller offset was
//     ever eliminated (a minimal rotation can never lose a strict
//     comparison).
// The earliest-tie property is additionally pinned by exhaustive
// enumeration and a 200k-case oracle fuzz in tests/test_min_rotation.cpp.
#pragma once

#include <algorithm>
#include <cstddef>
#include <string>

namespace fastrot {

// Brute-force oracle with the same strict-less update rule as N11.cpp:
// best starts at 0 and is replaced only on a strictly smaller rotation,
// so ties naturally keep the earliest offset.  Intended for tests.
inline int brute_earliest_min_rotation(const std::string& s) {
    const int w = static_cast<int>(s.size());
    if (w <= 1) return 0;
    const std::string d = s + s;
    int best = 0;
    for (int j = 1; j < w; ++j) {
        if (d.compare(static_cast<std::size_t>(j),
                      static_cast<std::size_t>(w),
                      d,
                      static_cast<std::size_t>(best),
                      static_cast<std::size_t>(w)) < 0) {
            best = j;
        }
    }
    return best;
}

// Returns the earliest offset of the lexicographically smallest rotation.
// Byte ordering is unsigned, exactly like std::string::compare
// (char_traits<char>::compare / memcmp semantics).
inline int earliest_min_rotation(const std::string& s) {
    const int n = static_cast<int>(s.size());
    if (n <= 1) return 0;

    const std::string d = s + s;  // length 2n; d[i+k] with i,k < n is safe

    int i = 0;
    int j = 1;
    int k = 0;
    while (i < n && j < n && k < n) {
        const unsigned char a =
            static_cast<unsigned char>(d[static_cast<std::size_t>(i + k)]);
        const unsigned char b =
            static_cast<unsigned char>(d[static_cast<std::size_t>(j + k)]);
        if (a == b) {
            ++k;
        } else if (a > b) {
            // Rotation at i is larger at the first mismatch: discard i..i+k.
            i = i + k + 1;
            if (i == j) ++i;
            k = 0;
        } else {
            // Rotation at j is larger at the first mismatch: discard j..j+k.
            j = j + k + 1;
            if (i == j) ++j;
            k = 0;
        }
    }

    if (i >= n) return j;  // j is the sole surviving candidate
    if (j >= n) return i;
    return std::min(i, j);  // k == n: equal minimal rotations, earliest wins
}

}  // namespace fastrot

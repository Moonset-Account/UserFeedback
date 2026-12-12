#ifndef SOLUTION_CORE_HPP
#define SOLUTION_CORE_HPP

#include <climits>

// Returns the t-th smallest value (1-based, t >= 1) in the multiset union of
// the half-open windows a[abeg, aend) and b[bbeg, bend).  Duplicates occupy
// distinct positions (equal values from either side are interchangeable),
// which is exactly what a stable merge of the two windows yields at rank t.
//
// Standard "k-th element of two sorted arrays" binary search: choose i values
// from window A and j = t - i from window B; feasibility is monotone in i,
// so the valid split is found in O(log min(la, lb)) steps.
inline int kth_of_two(const int* a, int abeg, int aend,
                      const int* b, int bbeg, int bend,
                      int t) {
    const int la = aend - abeg;
    const int lb = bend - bbeg;

    int lo = t - lb;
    if (lo < 0) lo = 0;
    int hi = t;
    if (hi > la) hi = la;

    while (lo <= hi) {
        const int i = lo + ((hi - lo) >> 1);
        const int j = t - i;
        // Too many elements taken from A: move left.
        if (i > 0 && j < lb && a[abeg + i - 1] > b[bbeg + j]) {
            hi = i - 1;
            continue;
        }
        // Too few elements taken from A: move right.
        if (j > 0 && i < la && b[bbeg + j - 1] > a[abeg + i]) {
            lo = i + 1;
            continue;
        }
        const int va = (i > 0) ? a[abeg + i - 1] : INT_MIN;
        const int vb = (j > 0) ? b[bbeg + j - 1] : INT_MIN;
        return (va > vb) ? va : vb;
    }
    // Unreachable for a valid t in [1, la + lb].
    return INT_MIN;
}

#endif

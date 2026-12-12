// Independent boundary/correctness tester for kth_of_two.  Compares the
// binary-search answer against a naive stable merge on many small random
// window pairs, explicitly covering empty A, empty B, equal values across
// arrays, heavy duplicates, and every valid rank.  Prints the mismatch count
// and exits nonzero if any mismatch is found.
#include <algorithm>
#include <cstdio>
#include <random>
#include <vector>

#include "solution_core.hpp"

using VI = std::vector<int>;

static int naive_kth(const VI& a, int abeg, int aend,
                     const VI& b, int bbeg, int bend, int t) {
    int i = abeg, j = bbeg, last = 0;
    for (int step = 0; step < t; ++step) {
        const bool a_ok = i < aend;
        const bool b_ok = j < bend;
        if (a_ok && (!b_ok || a[i] <= b[j])) last = a[i++];
        else last = b[j++];
    }
    return last;
}

int main() {
    std::mt19937 rng(0xC0FFEEu);
    long long checked = 0, mismatches = 0;

    auto run_case = [&](const VI& a, const VI& b) {
        const int la = static_cast<int>(a.size());
        const int lb = static_cast<int>(b.size());
        if (la + lb == 0) return;
        for (int t = 1; t <= la + lb; ++t) {
            const int got = kth_of_two(a.data(), 0, la, b.data(), 0, lb, t);
            const int want = naive_kth(a, 0, la, b, 0, lb, t);
            ++checked;
            if (got != want && mismatches < 8) {
                std::printf("MISMATCH la=%d lb=%d t=%d got=%d want=%d\n", la, lb, t, got, want);
            }
            if (got != want) ++mismatches;
        }
    };

    // Exhaustive-ish small value domain with wide duplicate densities.
    for (int trial = 0; trial < 20000; ++trial) {
        const int la = static_cast<int>(rng() % 9);
        const int lb = static_cast<int>(rng() % 9);
        const int range = static_cast<int>(rng() % 5);  // 0..4 => values span <= 4 -> many ties
        VI a(la), b(lb);
        for (int& v : a) v = static_cast<int>(rng() % (range + 1)) - 2;
        for (int& v : b) v = static_cast<int>(rng() % (range + 1)) - 2;
        std::sort(a.begin(), a.end());
        std::sort(b.begin(), b.end());
        run_case(a, b);
    }

    // Explicit boundary shapes: one side empty, both singleton ties, etc.
    for (int la = 0; la <= 6; ++la) {
        for (int lb = 0; lb <= 6; ++lb) {
            for (int rep = 0; rep < 40; ++rep) {
                VI a(la), b(lb);
                for (int& v : a) v = (rep % 3 == 0) ? 7 : static_cast<int>(rng() % 7) - 3;
                for (int& v : b) v = (rep % 3 == 0) ? 7 : static_cast<int>(rng() % 7) - 3;
                std::sort(a.begin(), a.end());
                std::sort(b.begin(), b.end());
                run_case(a, b);
            }
        }
    }

    // Windows at nonzero offsets inside larger arrays, to exercise indexing.
    for (int trial = 0; trial < 4000; ++trial) {
        const int n = static_cast<int>(rng() % 12);
        const int m = static_cast<int>(rng() % 12);
        VI a(n), b(m);
        for (int& v : a) v = static_cast<int>(rng() % 6) - 3;
        for (int& v : b) v = static_cast<int>(rng() % 6) - 3;
        std::sort(a.begin(), a.end());
        std::sort(b.begin(), b.end());
        const int abeg = static_cast<int>(rng() % (n + 1));
        const int aend = abeg + static_cast<int>(rng() % (n - abeg + 1));
        const int bbeg = static_cast<int>(rng() % (m + 1));
        const int bend = bbeg + static_cast<int>(rng() % (m - bbeg + 1));
        const int total = (aend - abeg) + (bend - bbeg);
        if (total == 0) continue;
        for (int t = 1; t <= total; ++t) {
            const int got = kth_of_two(a.data(), abeg, aend, b.data(), bbeg, bend, t);
            const int want = naive_kth(a, abeg, aend, b, bbeg, bend, t);
            ++checked;
            if (got != want) {
                if (mismatches < 8)
                    std::printf("MISMATCH off la=%d lb=%d t=%d got=%d want=%d\n",
                                aend - abeg, bend - bbeg, t, got, want);
                ++mismatches;
            }
        }
    }

    std::printf("checked=%lld mismatches=%lld\n", checked, mismatches);
    return mismatches == 0 ? 0 : 1;
}

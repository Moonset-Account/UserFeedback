// Differential / edge-case harness for MinLabelIndex.
//
// Compares the indexed answers against the reference definition
// (linear scan for the smallest label with counts[l] >= t) over
//
//   * randomized distributions, including heavily skewed ones,
//   * thresholds below, at and far above the maximum count,
//   * degenerate label sets (0 labels, 1 label),
//   * labels that never occurred (always present once labels>0).
//
// Exit code 0 iff every comparison matched.  Prints the observed value for
// each named edge case so callers can inspect them.

#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <random>
#include <vector>

#include "min_label_index.hpp"

static int ref_query(const std::vector<std::uint32_t>& counts, long long t) {
    for (std::size_t l = 0; l < counts.size(); ++l) {
        if (static_cast<long long>(counts[l]) >= t) return static_cast<int>(l);
    }
    return -1;
}

static bool check_case(const std::vector<std::uint32_t>& counts,
                       const std::vector<long long>& thresholds, const char* name) {
    fml::MinLabelIndex idx;
    idx.build(counts);
    bool ok = true;
    for (long long t : thresholds) {
        const int got = idx.query(static_cast<int>(t));
        const int want = ref_query(counts, t);
        if (got != want) {
            std::printf("MISMATCH %s t=%lld got=%d want=%d\n", name, t, got, want);
            ok = false;
        }
    }
    return ok;
}

int main() {
    bool ok = true;

    // --- Named edge cases -------------------------------------------------
    {
        std::vector<std::uint32_t> c{5, 1, 9, 0, 0, 4};
        ok &= check_case(c, {0, 1, 2, 4, 5, 6, 9, 10, 100, 2147483647}, "mixed-sparse");
        fml::MinLabelIndex m;
        m.build(c);
        std::printf("mixed-sparse answers: t=0:%d t=1:%d t=2:%d t=4:%d t=5:%d t=9:%d t=10:%d\n",
                    m.query(0), m.query(1), m.query(2), m.query(4), m.query(5), m.query(9), m.query(10));
    }
    {
        std::vector<std::uint32_t> c{0, 0, 0};
        ok &= check_case(c, {0, 1, 2, 100}, "all-unseen");
        fml::MinLabelIndex m; m.build(c);
        std::printf("all-unseen answers: t=0:%d t=1:%d\n", m.query(0), m.query(1));
    }
    {
        std::vector<std::uint32_t> c{};
        ok &= check_case(c, {0, 1, -5}, "no-labels");
        fml::MinLabelIndex m; m.build(c);
        std::printf("no-labels answers: t=0:%d t=1:%d\n", m.query(0), m.query(1));
    }
    {
        std::vector<std::uint32_t> c{7};
        ok &= check_case(c, {0, 1, 7, 8}, "single-label");
        fml::MinLabelIndex m; m.build(c);
        std::printf("single-label answers: t=0:%d t=7:%d t=8:%d\n", m.query(0), m.query(7), m.query(8));
    }
    {
        std::vector<std::uint32_t> c{0, 0, 3, 3, 3};
        ok &= check_case(c, {0, 1, 2, 3, 4}, "late-first");
        fml::MinLabelIndex m; m.build(c);
        std::printf("late-first answers: t=0:%d t=1:%d t=3:%d t=4:%d\n", m.query(0), m.query(1), m.query(3), m.query(4));
    }
    {
        // Extreme skew: one label dominates, the rest are sparse.
        std::vector<std::uint32_t> c(1000, 0);
        c[0] = 1000000u; c[999] = 1u; c[500] = 1u;
        ok &= check_case(c, {0, 1, 2, 999999, 1000000, 1000001}, "extreme-skew");
        fml::MinLabelIndex m; m.build(c);
        std::printf("extreme-skew answers: t=0:%d t=1:%d t=2:%d t=1000000:%d t=1000001:%d\n",
                    m.query(0), m.query(1), m.query(2), m.query(1000000), m.query(1000001));
    }

    // --- Randomized differential tests ------------------------------------
    std::mt19937_64 rng(0xC0FFEEULL);
    const std::vector<long long> probe_small = {0, 1, 2, 3, 5, 7, 11, 13, 17, 19, 23, 29, 31};
    for (int iter = 0; iter < 400; ++iter) {
        const std::size_t labels = static_cast<std::size_t>(rng() % 40) + 1;  // 1..40
        const std::uint32_t cap = static_cast<std::uint32_t>(rng() % 200);
        std::vector<std::uint32_t> counts(labels);
        const int mode = static_cast<int>(rng() % 4);
        for (std::size_t l = 0; l < labels; ++l) {
            switch (mode) {
                case 0: counts[l] = static_cast<std::uint32_t>(rng() % (cap + 1)); break;
                case 1: counts[l] = (rng() % 8 == 0) ? static_cast<std::uint32_t>(rng() % (cap + 1)) : 0u; break;
                case 2: counts[l] = (rng() % 2) ? cap : 0u; break;  // ties everywhere
                default: counts[l] = static_cast<std::uint32_t>(rng() % 3); break;
            }
        }
        std::vector<long long> t = probe_small;
        for (int k = 0; k < 30; ++k) t.push_back(static_cast<long long>(rng() % (cap + 3)));
        t.push_back(static_cast<long long>(cap) + 1);
        t.push_back(static_cast<long long>(cap) + 2);
        if (!check_case(counts, t, "random")) ok = false;
    }

    // --- Ties at a threshold must always pick the smallest label ----------
    {
        std::vector<std::uint32_t> c(700, 0);
        for (std::size_t l = 0; l < c.size(); l += 3) c[l] = 4;
        fml::MinLabelIndex m; m.build(c);
        for (int t = 0; t <= 5; ++t) {
            const int want = ref_query(c, t);
            if (m.query(t) != want) { std::printf("TIE MISMATCH t=%d\n", t); ok = false; }
        }
        std::printf("tie-heavy t=0:%d t=1:%d t=4:%d t=5:%d\n", m.query(0), m.query(1), m.query(4), m.query(5));
    }

    {
        // Sparse fallback: tiny label set, huge counts ----------------------
        // Forces the binary-search path so memory stays O(labels) regardless of
        // how large the individual frequencies are.
        std::vector<std::uint32_t> c{0u, 90000000u, 5u, 90000000u, 7u};
        ok &= check_case(c, {0, 1, 5, 6, 7, 8, 90000000, 90000001}, "sparse-fallback");
        fml::MinLabelIndex m; m.build(c);
        std::printf("sparse-fallback (dense=%d) answers: t=0:%d t=1:%d t=5:%d t=6:%d t=7:%d t=8:%d t=90000000:%d t=90000001:%d\n",
                    m.dense() ? 1 : 0, m.query(0), m.query(1), m.query(5), m.query(6), m.query(7),
                    m.query(8), m.query(90000000), m.query(90000001));
    }
    {
        // Thresholds at/above INT_MAX must not overflow.
        std::vector<std::uint32_t> c{3u, 4u};
        ok &= check_case(c, {0, 1, 4, 5, 2147483647LL}, "near-int-max");
        fml::MinLabelIndex m; m.build(c);
        std::printf("near-int-max answers: t=0:%d t=4:%d t=5:%d t=INT_MAX:%d\n",
                    m.query(0), m.query(4), m.query(5), m.query(2147483647));
    }
    {
        // Both storage strategies must agree on the same data.  Shapes straddle
        // the dense cap (1 << 21) so each iteration exercises both paths.
        std::mt19937_64 rng2(0xBEEFULL);
        const std::uint32_t cap_ref = fml::MinLabelIndex::kDenseLimit;
        for (int iter = 0; iter < 100; ++iter) {
            const std::size_t labels = static_cast<std::size_t>(rng2() % 12) + 1;
            std::vector<std::uint32_t> counts(labels);
            for (auto& v : counts) {
                v = static_cast<std::uint32_t>(((rng2() % 4) == 0) ? rng2() % 5000000u : rng2() % 50u);
            }
            std::vector<long long> t;
            for (int k = 0; k < 40; ++k) t.push_back(static_cast<long long>(rng2() % 5000001u));
            t.push_back(0);
            t.push_back(5000001LL);
            // Also probe exactly around the dense cap so both modes see it.
            t.push_back(static_cast<long long>(cap_ref));
            t.push_back(static_cast<long long>(cap_ref) + 1);
            if (!check_case(counts, t, "storage-modes")) ok = false;
        }
        std::printf("storage-mode agreement checked over 100 random shapes (dense cap %u)\n", cap_ref);
    }

    std::printf(ok ? "ALL_CHECKS_PASS\n" : "CHECKS_FAILED\n");
    return ok ? 0 : 1;
}

// Correctness harness for the radix sort core.  Runs randomized and adversarial
// cases and compares against a straightforward stable-sort oracle, checking
// both the ordering and the exact score<->id pairing.  Exits non-zero on any
// mismatch so verify.py can gate on it.
#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <random>
#include <utility>
#include <vector>

#include "../radix_stable.h"

using i32 = std::int32_t;
using u32 = std::uint32_t;
using u64 = std::uint64_t;

static int failures = 0;

// Oracle: stable sort by score, then encode exactly like the reference does.
static std::vector<u64> oracle(const std::vector<std::pair<i32, u32>>& in) {
    auto rows = in;
    std::stable_sort(rows.begin(), rows.end(),
                     [](const auto& a, const auto& b) { return a.first < b.first; });
    std::vector<u64> out;
    out.reserve(rows.size());
    for (const auto& r : rows) out.push_back((u64(u32(r.first)) << 32) | r.second);
    return out;
}

static void check(const char* name, const std::vector<std::pair<i32, u32>>& in,
                  radix::Scratch& s) {
    std::vector<u64> got;
    radix::sort_records(in, got, s);
    auto want = oracle(in);
    if (got.size() != want.size()) {
        std::printf("FAIL %s: size %zu != %zu\n", name, got.size(), want.size());
        ++failures;
        return;
    }
    for (std::size_t i = 0; i < got.size(); ++i) {
        if (got[i] != want[i]) {
            std::printf("FAIL %s: first diff at %zu: got %llu want %llu\n", name, i,
                        (unsigned long long)got[i], (unsigned long long)want[i]);
            ++failures;
            return;
        }
    }
    // Explicitly re-check the invariants the task calls out: ascending signed
    // scores, and each id still paired with its original score.
    for (std::size_t i = 1; i < got.size(); ++i) {
        const i32 prev = i32(u32(got[i - 1] >> 32));
        const i32 cur = i32(u32(got[i] >> 32));
        if (prev > cur) {
            std::printf("FAIL %s: not ascending at %zu (%d > %d)\n", name, i, prev, cur);
            ++failures;
            return;
        }
    }
    for (const u64 v : got) {
        const i32 score = i32(u32(v >> 32));
        const u32 id = u32(v & 0xFFFFFFFFu);
        if (id >= in.size() || in[id].first != score) {
            std::printf("FAIL %s: id %u paired with wrong score %d\n", name, id, score);
            ++failures;
            return;
        }
    }
    // Stability: equal scores must appear in increasing arrival order (ids are
    // the arrival index in these cases).
    for (std::size_t i = 1; i < got.size(); ++i) {
        if (got[i - 1] >> 32 == got[i] >> 32 && (got[i - 1] & 0xFFFFFFFFu) > (got[i] & 0xFFFFFFFFu)) {
            std::printf("FAIL %s: unstable tie at %zu\n", name, i);
            ++failures;
            return;
        }
    }
}

int main() {
    radix::Scratch s;
    std::mt19937 rng(20261212);

    // Empty and single record.
    check("empty", {}, s);
    check("single", {{42, 0}}, s);

    // All scores identical: pure stability test.
    {
        std::vector<std::pair<i32, u32>> v;
        for (int i = 0; i < 50000; ++i) v.emplace_back(-7, u32(i));
        check("all-equal", v, s);
    }

    // The "many records crowd a few negative values" case.
    {
        std::vector<std::pair<i32, u32>> v;
        const i32 few[] = {INT32_MIN, -1, -2, -1024, -3};
        for (int i = 0; i < 200000; ++i) v.emplace_back(few[rng() % 5], u32(i));
        check("negative-crowd", v, s);
    }

    // Extreme endpoints: INT32_MIN and INT32_MAX, both dense.
    {
        std::vector<std::pair<i32, u32>> v;
        for (int i = 0; i < 100000; ++i) {
            const i32 pick = (i % 3 == 0) ? INT32_MIN : (i % 3 == 1 ? INT32_MAX : -1);
            v.emplace_back(pick, u32(i));
        }
        check("endpoints", v, s);
    }

    // Every score distinct, full random range.
    {
        std::vector<std::pair<i32, u32>> v;
        for (int i = 0; i < 450000; ++i) v.emplace_back(i32(rng()), u32(i));
        check("distinct-random", v, s);
    }

    // Reverse-ordered scores to stress ordering.
    {
        std::vector<std::pair<i32, u32>> v;
        for (int i = 0; i < 450000; ++i) v.emplace_back(1000000 - i, u32(i));
        check("reverse", v, s);
    }

    // Sizes straddling the small/large threshold.
    for (std::size_t n : {std::size_t(1), std::size_t(4095), std::size_t(4096), std::size_t(4097),
                          std::size_t(20000)}) {
        std::vector<std::pair<i32, u32>> v;
        for (std::size_t i = 0; i < n; ++i) v.emplace_back(i32(rng() % 100) - 50, u32(i));
        char name[64];
        std::snprintf(name, sizeof name, "size-%zu", n);
        check(name, v, s);
    }

    // General random mixtures, several seeds.
    for (unsigned seed = 0; seed < 6; ++seed) {
        std::mt19937 g(seed);
        std::vector<std::pair<i32, u32>> v;
        const int n = 450000;
        for (int i = 0; i < n; ++i) {
            i32 k = (i % 7 == 0) ? -1 : i32(g());
            if (seed % 2 == 1) k %= 4096;   // dense band
            v.emplace_back(k, u32(i));
        }
        char name[64];
        std::snprintf(name, sizeof name, "mixed-seed-%u", seed);
        check(name, v, s);
    }

    if (failures == 0) std::printf("correctness: all cases passed\n");
    return failures == 0 ? 0 : 1;
}

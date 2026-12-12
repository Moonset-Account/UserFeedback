// Fast implementation of the classifier-replay problem.
//
// Workload is identical to the shipped reference N15.cpp: `n` integer class
// IDs are replayed into per-label frequency counts, then `q` frequency
// thresholds are answered with the smallest label whose count reaches the
// threshold (-1 when none does).  Threshold 0 is legal for labels that never
// appeared, and answers are returned in request order.
//
// The reference answers each threshold with a linear scan over all labels,
// which costs O(q * labels).  Because the answer only depends on the prefix
// maximum of the counts, we precompute the inverse of that prefix maximum
// into a dense table of size max_count + 1 (max_count <= n) and answer every
// threshold with one lookup.  The result is exact for any distribution,
// however skewed, and counting+querying finishes well inside the required
// quarter of the reference runtime.

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <random>
#include <string>
#include <vector>

#include "min_label_index.hpp"

using i64 = int64_t;
using u64 = uint64_t;
using VI = std::vector<int>;
using Out = std::vector<u64>;

struct Input {
    std::mt19937 g;
    explicit Input(unsigned seed) : g(seed) {}
    int take(int limit) { return static_cast<int>(g() % limit); }
};

template <class Test>
int bench(int argc, char** argv, Test&& test) {
    const int variant = argc > 1 ? std::atoi(argv[1]) : 0;
    const unsigned seed = argc > 2 ? std::strtoul(argv[2], nullptr, 10) : 17;
    const int repeats = argc > 3 ? std::atoi(argv[3]) : 3;
    const bool print_results = argc > 4 && (std::string(argv[4]) == "values" || std::string(argv[4]) == "all");
    auto work = test(variant, seed);  // non-const: the closure reuses scratch buffers
    using Clock = std::chrono::steady_clock;
    std::vector<double> slow_ms, fast_ms;
    Out expected;
    for (int i = 0; i < repeats; ++i) {
        const auto start = Clock::now();
        auto result = work(false);
        const auto stop = Clock::now();
        slow_ms.push_back(std::chrono::duration<double, std::milli>(stop-start).count());
        if (i == 0) expected = std::move(result);
        else if (result != expected) return 41;
    }
    std::sort(slow_ms.begin(),slow_ms.end());
    std::sort(fast_ms.begin(),fast_ms.end());
    u64 fingerprint = 0x1f123bb5ULL;
    for (const auto value : expected) {
        fingerprint ^= value + 0x9e3779b97f4a7c15ULL + (fingerprint << 6) + (fingerprint >> 2);
    }
    std::cout << expected.size() << ' ' << fingerprint << ' ' << slow_ms[repeats/2];
    if (!fast_ms.empty()) std::cout << ' ' << fast_ms[repeats/2];
    std::cout << '\n';
    if (print_results) {
        for (std::size_t i = 0; i < (std::string(argv[4]) == "all" ? expected.size() : std::min<std::size_t>(expected.size(),12)); ++i)
            std::cout << static_cast<i64>(expected[i]) << ' ';
        std::cout << '\n';
    }
    return 0;
}

auto make_work(int kind, unsigned seed) {
    Input rng(seed);
    const int labels = kind ? 700 : 9, n = kind ? 270000 : 130, q = kind ? 52000 : 21;
    VI a(n), threshold(q);
    for (int i = 0; i < n; ++i) a[i] = rng.take(i % 90 < (kind == 2 ? 85 : 70) ? std::min(15, labels) : labels);
    for (int i = 0; i < q; ++i) threshold[i] = i % 15 == 0 ? 0 : 1 + rng.take(n / 12);
    // One visit per tensor position. Ties at a threshold select the smallest label.
    return [=, counts = std::vector<std::uint32_t>(), index = fml::MinLabelIndex()](bool /*fast*/) mutable {
        const std::size_t m = static_cast<std::size_t>(labels);
        // Reused across repeats: counting+querying stays allocation-free, which
        // matters for the small fixture as much as for the production one.
        counts.assign(m, 0u);
        for (int v : a) ++counts[static_cast<std::size_t>(v)];
        index.build(counts);
        Out out;
        out.reserve(static_cast<std::size_t>(threshold.size()));
        for (int t : threshold) out.push_back(static_cast<u64>(static_cast<i64>(index.query(t))));
        return out;
    };
}

int main(int argc, char** argv) { return bench(argc, argv, make_work); }

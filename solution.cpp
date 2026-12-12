// N13: optimized solution.
//
// The published reference (N13.cpp) answers each position query by scanning
// every segment, i.e. O(n) per query and O(n*q) for a batch.  Here the
// non-empty segments are pre-indexed by their prefix sums once (O(n)) and each
// query is answered with a single binary search (O(log n)).
//
// Interface mirrors the reference so the two can be compared directly:
//   solution <variant> <seed> <repeats> [values|all]
// where <variant> selects the generator:
//   0 -> tiny smoke case (27 segments, 50 queries)
//   1 -> 18000 segments of length < 90 plus many empty segments
//   2 -> 18000 segments of length < 900 plus many empty segments
// It prints "<answers> <fingerprint> <median_ms>" and optionally the values,
// exactly like the reference, so counts/fingerprints can be diffed.
#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <random>
#include <string>
#include <vector>

#include "seg_lookup.hpp"

using i64 = std::int64_t;
using u64 = std::uint64_t;
using VI = std::vector<int>;
using Out = std::vector<u64>;

struct Input {
    std::mt19937 g;
    explicit Input(unsigned seed) : g(seed) {}
    int take(int limit) { return static_cast<int>(g() % limit); }
};

// Identical generator to the reference, so the query streams match bit for bit.
static auto make_work(int kind, unsigned seed) {
    Input rng(seed);
    const int n = kind ? 18000 : 27, q = kind ? 24000 : 50;
    VI len(n), value(n), query(q);
    int total = 0;
    for (int i = 0; i < n; ++i) {
        len[i] = i % 11 < 5 ? 0 : rng.take(kind == 2 ? 900 : 90);
        value[i] = rng.take(1000) - 500;
        total += len[i];
    }
    total = std::max(1, total);
    for (int i = 0; i < q; ++i) query[i] = i % 11 == 0 ? -1 : i % 13 == 0 ? total : rng.take(total);

    return [=]() {
        segl::Lookup lookup;
        lookup.build(len.data(), value.data(), len.size());
        Out out;
        out.reserve(query.size());
        for (int x : query) out.push_back(static_cast<u64>(lookup.find(x)));
        return out;
    };
}

int main(int argc, char** argv) {
    const int variant = argc > 1 ? std::atoi(argv[1]) : 0;
    const unsigned seed = argc > 2 ? std::strtoul(argv[2], nullptr, 10) : 17;
    const int repeats = argc > 3 ? std::atoi(argv[3]) : 3;
    const std::string mode = argc > 4 ? std::string(argv[4]) : std::string();

    const auto work = make_work(variant, seed);

    using Clock = std::chrono::steady_clock;
    std::vector<double> ms;
    Out expected;
    for (int i = 0; i < repeats; ++i) {
        const auto start = Clock::now();
        auto result = work();
        const auto stop = Clock::now();
        ms.push_back(std::chrono::duration<double, std::milli>(stop - start).count());
        if (i == 0) expected = std::move(result);
        else if (result != expected) return 41;
    }
    std::sort(ms.begin(), ms.end());

    u64 fingerprint = 0x1f123bb5ULL;
    for (const auto value : expected) {
        fingerprint ^= value + 0x9e3779b97f4a7c15ULL + (fingerprint << 6) + (fingerprint >> 2);
    }
    std::cout << expected.size() << ' ' << fingerprint << ' ' << ms[repeats / 2] << '\n';
    if (mode == "values" || mode == "all") {
        const std::size_t shown = mode == "all" ? expected.size() : std::min<std::size_t>(expected.size(), 12);
        for (std::size_t i = 0; i < shown; ++i) std::cout << static_cast<i64>(expected[i]) << ' ';
        std::cout << '\n';
    }
    return 0;
}

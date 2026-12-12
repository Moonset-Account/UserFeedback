// Fast implementation of the N19 problem.  The benchmark interface (command
// line arguments, input generation, output format and fingerprint) is kept
// identical to the reference N19.cpp; only the per-query work changes: each
// query asks for the (k+1)-th smallest value of the union of two sorted
// half-open windows, which is answered by a binary search in O(log n) instead
// of the reference's O(k) linear merge.
#include <algorithm>
#include <array>
#include <cassert>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <deque>
#include <iostream>
#include <limits>
#include <map>
#include <numeric>
#include <queue>
#include <random>
#include <set>
#include <string>
#include <tuple>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

#include "solution_core.hpp"

using i64 = int64_t;
using u64 = uint64_t;
using VI = std::vector<int>;
using VL = std::vector<i64>;
using Out = std::vector<u64>;

struct Input {
    std::mt19937 g;
    explicit Input(unsigned seed) : g(seed) {}
    int take(int limit) { return static_cast<int>(g() % limit); }
};

template <class Test>
int bench(int argc, char** argv, Test test) {
    const int variant = argc > 1 ? std::atoi(argv[1]) : 0;
    const unsigned seed = argc > 2 ? std::strtoul(argv[2], nullptr, 10) : 17;
    const int repeats = argc > 3 ? std::atoi(argv[3]) : 3;
    const bool print_results = argc > 4 && (std::string(argv[4]) == "values" || std::string(argv[4]) == "all");
    const auto work = test(variant, seed);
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
    const int n = kind ? 29000 : 49, q = kind ? 22000 : 85;
    VI a(n), b(n);
    for (int i = 0; i < n; ++i) {
        a[i] = rng.take(kind == 2 ? 1000 : 10000) - 500;
        b[i] = rng.take(17000) - 700;
    }
    std::sort(a.begin(), a.end());
    std::sort(b.begin(), b.end());
    struct Query { int l, r, L, R, k; };
    std::vector<Query> qs;
    for (int i = 0; i < q; ++i) {
        int l = rng.take(n/2), r = n - rng.take(n/2), L = rng.take(n/2), R = n - rng.take(n/2);
        if (i % 7 == 0) r = l;
        qs.push_back({l, r, L, R, rng.take(r - l + R - L)});
    }
    return [=](bool) {
        Out out;
        out.reserve(qs.size());
        for (auto [l, r, L, R, k] : qs) {
            const int answer = kth_of_two(a.data(), l, r, b.data(), L, R, k + 1);
            out.push_back(static_cast<u64>(answer));
        }
        return out;
    };
}

int main(int argc, char** argv) { return bench(argc, argv, make_work); }

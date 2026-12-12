#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <random>
#include <string>
#include <vector>

#include "solver.h"

using i64 = int64_t;
using u64 = uint64_t;
using VI = std::vector<int>;
using Out = std::vector<u64>;

// Identical graph generation to the reference N25.cpp so both binaries can
// be compared bit-for-bit on the same (variant, seed) pair.
struct Input {
    std::mt19937 g;
    explicit Input(unsigned seed) : g(seed) {}
    int take(int limit) { return static_cast<int>(g() % limit); }
};

static std::vector<int> build_graph(int kind, unsigned seed) {
    Input rng(seed);
    const int n = kind ? 46000 : 43;
    VI next(n);
    for (int i = 0; i < n; ++i) {
        if (i % 433 == 0 && kind == 2) next[i] = i;
        else if (i % 719 == 0) next[i] = -1;
        else if (i == n - 1) next[i] = n / 2;
        else next[i] = std::min(n - 1, i + 1 + (rng.take(19) == 0 ? rng.take(7) : 0));
    }
    return next;
}

template <class Work>
int bench(int argc, char** argv, Work work) {
    const int variant = argc > 1 ? std::atoi(argv[1]) : 0;
    const unsigned seed = argc > 2 ? std::strtoul(argv[2], nullptr, 10) : 17;
    const int repeats = argc > 3 ? std::atoi(argv[3]) : 3;
    const bool print_results =
        argc > 4 && (std::string(argv[4]) == "values" || std::string(argv[4]) == "all");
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
    if (print_results) {
        for (std::size_t i = 0;
             i < (std::string(argv[4]) == "all" ? expected.size()
                                                : std::min<std::size_t>(expected.size(), 12));
             ++i)
            std::cout << static_cast<i64>(expected[i]) << ' ';
        std::cout << '\n';
    }
    (void)variant;
    (void)seed;
    return 0;
}

int main(int argc, char** argv) {
    const int kind = argc > 1 ? std::atoi(argv[1]) : 0;
    const unsigned seed = argc > 2 ? std::strtoul(argv[2], nullptr, 10) : 17;
    VI graph = build_graph(kind, seed);
    auto work = [&]() { return solve(graph); };
    return bench(argc, argv, work);
}

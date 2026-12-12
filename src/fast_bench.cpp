// Fast counterpart of the published reference N11.cpp.
//
// It keeps the exact same input generation, CLI arguments and output
// protocol as N11.cpp so verify.py can compare count + fingerprint +
// every offset directly, and so the reported median is measured with the
// identical harness methodology.  The only difference is the rotation
// solver: O(n) earliest-minimal-rotation instead of the O(n^2) brute
// force scan.

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <random>
#include <string>
#include <vector>

#include "min_rotation.h"

using i64 = int64_t;
using u64 = uint64_t;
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
    const bool print_results =
        argc > 4 && (std::string(argv[4]) == "values" ||
                     std::string(argv[4]) == "all");
    const auto work = test(variant, seed);
    using Clock = std::chrono::steady_clock;
    std::vector<double> slow_ms;
    Out expected;
    for (int i = 0; i < repeats; ++i) {
        const auto start = Clock::now();
        auto result = work(false);
        const auto stop = Clock::now();
        slow_ms.push_back(
            std::chrono::duration<double, std::milli>(stop - start).count());
        if (i == 0) {
            expected = std::move(result);
        } else if (result != expected) {
            return 41;
        }
    }
    std::sort(slow_ms.begin(), slow_ms.end());
    u64 fingerprint = 0x1f123bb5ULL;
    for (const auto value : expected) {
        fingerprint ^=
            value + 0x9e3779b97f4a7c15ULL + (fingerprint << 6) +
            (fingerprint >> 2);
    }
    std::cout << expected.size() << ' ' << fingerprint << ' '
              << slow_ms[repeats / 2] << '\n';
    if (print_results) {
        for (std::size_t i = 0;
             i < (std::string(argv[4]) == "all" ? expected.size()
                                                : std::min<std::size_t>(
                                                      expected.size(), 12));
             ++i) {
            std::cout << static_cast<i64>(expected[i]) << ' ';
        }
        std::cout << '\n';
    }
    return 0;
}

auto make_work(int kind, unsigned seed) {
    Input rng(seed);
    const int n = kind ? 500 : 10, w = kind ? 1300 : 25;
    std::vector<std::string> rows;
    for (int i = 0; i < n; ++i) {
        std::string line(w, 'a' + rng.take(3));
        if (i % 11 != 0) {
            const int changes = kind == 2 ? 6 : 2;
            for (int j = 0; j < changes; ++j)
                line[rng.take(w)] = 'd' + rng.take(2);
        }
        rows.push_back(line);
    }
    return [=](bool /*fast*/) {
        Out out;
        out.reserve(rows.size());
        for (const auto& row : rows) {
            out.push_back(static_cast<u64>(
                fastrot::earliest_min_rotation(row)));
        }
        return out;
    };
}

int main(int argc, char** argv) { return bench(argc, argv, make_work); }

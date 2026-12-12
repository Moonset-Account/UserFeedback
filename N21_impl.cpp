// N21 -- stable ascending order of 450,000 signed 32-bit quantized scores.
//
// The public reference material N21.cpp is kept verbatim in this workspace.  It
// builds the same record set for a variant (kind), sorts it stably by score and
// encodes each row as  (u64(uint32_t(score)) << 32) | id .  This file keeps the
// identical command line and output format:
//
//   ./N21_impl [variant=0] [seed=17] [repeats=3] [values|all]
//
// and prints  "<count> <fingerprint> <median ms>"  (plus the raw values when the
// fourth argument is "values" or "all", matching the reference).
//
// The sorting core is a two-pass 16-bit LSD radix sort over a packed 64-bit
// word (see radix_stable.h).  It is stable by construction: equal scores keep
// arrival order and every id stays paired with its own score.
#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <memory>
#include <random>
#include <string>
#include <utility>
#include <vector>

#include "radix_stable.h"

using i64 = std::int64_t;
using u64 = std::uint64_t;

struct Input {
    std::mt19937 g;
    explicit Input(unsigned seed) : g(seed) {}
    int take(int limit) { return static_cast<int>(g() % limit); }
};

// Build the record set exactly like the reference `make_work`: 450,000 rows for
// the bulk variants, 150 for the tiny variant, with a heavy pile-up on -1 and,
// for variant 2, half the rows squeezed into a small negative band.
static std::vector<std::pair<std::int32_t, std::uint32_t>> make_input(int kind, unsigned seed) {
    Input rng(seed);
    const int n = kind ? 450000 : 150;
    std::vector<std::pair<std::int32_t, std::uint32_t>> input;
    input.reserve(n);
    for (int i = 0; i < n; ++i) {
        std::int32_t k = i % 9 == 0 ? -1 : static_cast<std::int32_t>(rng.g());
        if (kind == 2 && i % 8 < 4) k %= 1024;
        input.emplace_back(k, static_cast<std::uint32_t>(i));
    }
    return input;
}

template <class Test>
static int bench(int argc, char** argv, Test test) {
    const int variant = argc > 1 ? std::atoi(argv[1]) : 0;
    const unsigned seed = argc > 2 ? std::strtoul(argv[2], nullptr, 10) : 17;
    const int repeats = argc > 3 ? std::atoi(argv[3]) : 3;
    const bool print_results =
        argc > 4 && (std::string(argv[4]) == "values" || std::string(argv[4]) == "all");
    const auto work = test(variant, seed);
    using Clock = std::chrono::steady_clock;
    std::vector<double> slow_ms, fast_ms;
    std::vector<u64> expected;
    for (int i = 0; i < repeats; ++i) {
        const auto start = Clock::now();
        auto result = work(false);
        const auto stop = Clock::now();
        slow_ms.push_back(std::chrono::duration<double, std::milli>(stop - start).count());
        if (i == 0) expected = std::move(result);
        else if (result != expected) return 41;
    }
    std::sort(slow_ms.begin(), slow_ms.end());
    std::sort(fast_ms.begin(), fast_ms.end());
    u64 fingerprint = 0x1f123bb5ULL;
    for (const auto value : expected) {
        fingerprint ^= value + 0x9e3779b97f4a7c15ULL + (fingerprint << 6) + (fingerprint >> 2);
    }
    std::cout << expected.size() << ' ' << fingerprint << ' ' << slow_ms[repeats / 2];
    if (!fast_ms.empty()) std::cout << ' ' << fast_ms[repeats / 2];
    std::cout << '\n';
    if (print_results) {
        for (std::size_t i = 0;
             i < (std::string(argv[4]) == "all" ? expected.size()
                                                : std::min<std::size_t>(expected.size(), 12));
             ++i)
            std::cout << static_cast<i64>(expected[i]) << ' ';
        std::cout << '\n';
    }
    return 0;
}

static auto make_work(int kind, unsigned seed) {
    auto input = make_input(kind, seed);
    // Scratch buffers are workspace, not results: keep them alive across calls
    // so the timed region measures the ordering work, not fresh allocation.
    auto scratch = std::make_shared<radix::Scratch>();
    return [input, scratch](bool) {
        std::vector<u64> out;
        radix::sort_records(input, out, *scratch);
        return out;
    };
}

int main(int argc, char** argv) { return bench(argc, argv, make_work); }

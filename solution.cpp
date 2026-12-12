// Optimized implementation of the N01 workload.
//
// Same command line and same observable output as the published reference
// N01.cpp: <count> <fingerprint> <median_ms> [more...] and an optional line with
// the first values when the 5th argument is "values".
//
// Correctness: every reading is the sum of the values of the live stamps that
// cover the query point at that instant.  Rectangles are clipped to the grid
// only for internal bookkeeping; the clipped region contributes exactly the
// same grid points as the reference's raw containment test, including stamps
// that start outside or extend past the lower/right edges.  A replaced stamp is
// always removed with the identical (clipped) footprint that was added, so no
// stale contribution can survive a replacement - in particular not for a new
// rectangle that crosses the grid edge, nor for negative old values.
//
// Speed: a 2D difference Fenwick tree over the grid.  A replacement is 8 point
// updates (`log^2 side` each), a read is one prefix sum, so total work is
// O((slots_updates + reads) * log^2 side) and independent of the number of
// live stamps, unlike the reference's O(live * reads).

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <string>
#include <vector>

#include "common.hpp"

int main(int argc, char** argv) {
    const int variant = argc > 1 ? std::atoi(argv[1]) : 0;
    const unsigned seed = argc > 2 ? std::strtoul(argv[2], nullptr, 10) : 17;
    const int repeats = argc > 3 ? std::atoi(argv[3]) : 3;
    const bool print_results = argc > 4 && std::string(argv[4]) == "values";

    using n01fast::i64;
    using n01fast::Out;
    using n01fast::fingerprint;
    using n01fast::make_work;
    using n01fast::solve_fast;
    using n01fast::Work;

    const Work work = make_work(variant, seed);

    using Clock = std::chrono::steady_clock;
    std::vector<double> ms;
    Out expected;
    for (int i = 0; i < repeats; ++i) {
        const auto start = Clock::now();
        Out result = solve_fast(work);
        const auto stop = Clock::now();
        ms.push_back(std::chrono::duration<double, std::milli>(stop - start).count());
        if (i == 0) expected = std::move(result);
        else if (result != expected) return 41;  // non-deterministic: fail loudly
    }
    std::sort(ms.begin(), ms.end());

    std::cout << expected.size() << ' ' << fingerprint(expected) << ' ' << ms[repeats / 2];
    std::cout << '\n';
    if (print_results) {
        for (std::size_t i = 0; i < std::min<std::size_t>(expected.size(), 12); ++i)
            std::cout << static_cast<i64>(expected[i]) << ' ';
        std::cout << '\n';
    }
    return 0;
}

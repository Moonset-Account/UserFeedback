// Edge-case and randomized cross-validation against a direct transcription
// of the reference algorithm (linear slot scan). Exits non-zero on mismatch.
#include <cstdint>
#include <iostream>
#include <random>
#include <vector>

#include "solver.hpp"

using n23::Job;
using n23::Out;
using n23::Scheduler;

static Out reference_solve(int n, const std::vector<Job>& requests) {
    std::vector<int> ready(n, 0);
    Out out;
    for (const Job& job : requests) {
        int t = job.t, d = job.d, h = job.closed;
        if (h >= 0) ready[h] = std::max(ready[h], t + 33);
        int id = 0;
        while (id < n && ready[id] > t) ++id;
        if (id < n) {
            ready[id] = t + d;
            out.push_back(static_cast<std::uint64_t>(id));
        } else {
            out.push_back(static_cast<std::uint64_t>(-1));
        }
    }
    return out;
}

static int failures = 0;

static void check(const char* name, int n, const std::vector<Job>& jobs) {
    Out got = n23::solve(n, jobs);
    Out want = reference_solve(n, jobs);
    if (got != want) {
        ++failures;
        std::cerr << "FAIL: " << name << " (n=" << n << ", jobs=" << jobs.size() << ")\n";
        for (std::size_t i = 0; i < got.size() && i < want.size(); ++i) {
            if (got[i] != want[i]) {
                std::cerr << "  first mismatch at job " << i << ": got "
                          << static_cast<std::int64_t>(got[i]) << " want "
                          << static_cast<std::int64_t>(want[i]) << "\n";
                break;
            }
        }
    } else {
        std::cout << "ok: " << name << "\n";
    }
}

int main() {
    // 1. Single slot: assignment, then blocked, then free again.
    check("single-slot", 1, {
        {0, 10, -1},   // -> 0, ready[0] = 10
        {5, 2, -1},    // busy -> -1
        {10, 1, -1},   // free exactly at t=10 -> 0
    });

    // 2. Pause notice shorter than existing occupation: max() rule.
    check("pause-shorter-than-occupation", 1, {
        {0, 100, -1},  // -> 0, ready = 100
        {10, 1, 0},    // notice wants 43, stays 100; slot still busy -> -1
        {43, 1, -1},   // still busy -> -1
        {100, 1, -1},  // free -> 0
    });

    // 3. Pause notice longer than occupation: extends unavailability to t+33.
    check("pause-extends", 1, {
        {0, 5, -1},    // -> 0, ready = 5
        {10, 1, 0},    // notice: ready = max(5, 43) = 43
        {20, 1, -1},   // busy -> -1
        {42, 1, -1},   // busy -> -1
        {43, 1, -1},   // free -> 0
    });

    // 4. Smallest free id is chosen; earlier slots stay occupied.
    check("smallest-id", 4, {
        {0, 100, -1},  // -> 0
        {0, 100, -1},  // -> 1
        {0, 100, -1},  // -> 2
        {1, 1, -1},    // -> 3
        {2, 1, -1},    // all busy -> -1
        {100, 1, -1},  // 0 frees first -> 0
        {100, 2, -1},  // 1 frees (ready 100) -> 1
    });

    // 5. Same-timestamp jobs follow input order; notice affects later jobs.
    check("same-time-ordering", 2, {
        {0, 10, -1},   // -> 0
        {0, 10, 1},    // notice slot 1 -> ready 33; then slot 1 unavailable -> -1
        {33, 1, -1},   // slot 0 busy (until 10... wait free at 10; now t=33) -> 0
        {33, 1, -1},   // 0 busy until 34; slot 1 free at 33 -> 1
    });

    // 6. Non-power-of-two slot count exercises padding-leaf handling.
    check("non-power-of-two", 5, {
        {0, 1, -1}, {0, 1, -1}, {0, 1, -1}, {0, 1, -1}, {0, 1, -1}, // fill 0..4
        {0, 1, -1},   // full -> -1
        {1, 50, 4},   // all free at t=1 (durations were 1); notice slot 4 -> 34
                      // smallest free is 0 -> 0
        {1, 1, -1},   // -> 1
        {2, 1, 4},    // notice again: max(34, 35) = 35; -> 2
        {35, 1, -1},  // slots: 0 busy 51,1 busy2,2 busy3,3 free,4 free35 -> 3
        {35, 1, -1},  // -> 4
    });

    // 7. Notice on a slot that is currently free blocks it for 33 units.
    check("notice-on-free-slot", 3, {
        {5, 1, 2},     // slot 2 blocked until 38; job takes slot 0
        {5, 1, -1},    // -> 1
        {5, 1, -1},    // 2 blocked -> -1
        {38, 1, -1},   // 0,1 free (ready 6); 2 free at 38 -> 0 (smallest)
    });

    // 8. Fuzz: randomized workloads of varied sizes.
    std::mt19937 rng(20261212u);
    for (int round = 0; round < 400; ++round) {
        int n = 1 + static_cast<int>(rng() % 64);
        int q = 1 + static_cast<int>(rng() % 300);
        std::vector<Job> jobs;
        jobs.reserve(q);
        int t = 0;
        for (int i = 0; i < q; ++i) {
            t += static_cast<int>(rng() % 4);
            int d = 1 + static_cast<int>(rng() % 200);
            int h = (rng() % 4 == 0) ? static_cast<int>(rng() % n) : -1;
            jobs.push_back({t, d, h});
        }
        check(("fuzz-round-" + std::to_string(round)).c_str(), n, jobs);
    }

    // 9. Full-size fuzz with parameters mimicking the benchmark (kind 1 and 2).
    for (int kind : {1, 2}) {
        for (unsigned seed : {1u, 17u, 42u, 99u, 123456u}) {
            std::mt19937 g(seed);
            const int n = 3200, q = 41000;
            std::vector<Job> jobs;
            jobs.reserve(q);
            int t = 0;
            for (int i = 0; i < q; ++i) {
                t += static_cast<int>(g() % 3);
                jobs.push_back({t,
                                1 + static_cast<int>(g() % (kind == 2 ? 7700 : 4800)),
                                i % 11 == 0 ? static_cast<int>(g() % n) : -1});
            }
            check(("full-size-kind" + std::to_string(kind) + "-seed" + std::to_string(seed)).c_str(),
                  n, jobs);
        }
    }

    if (failures) {
        std::cerr << failures << " test(s) failed\n";
        return 1;
    }
    std::cout << "all edge/fuzz tests passed\n";
    return 0;
}

// Fast exact solver for the snapshot-history workload.
//
// Semantics (matching the published N05.cpp reference oracle):
//   * Each write is (cell, logical_time, value) and the log may arrive out of
//     time order.
//   * A query (cell, t) asks for the value of the write on that cell with the
//     largest logical_time <= t.  When several writes share that cell and that
//     logical_time, the one appearing LATER in the log wins.
//   * A cell that was never written (or whose writes are all after t) yields 0.
//   * Answers are produced in query order.
//
// Strategy: bucket the writes by cell (counting sort, which preserves log
// order), sort each bucket by logical time with the log index as tie-breaker so
// the last write of a duplicated instant sorts last, then answer every query
// with a binary search for the last write with time <= t.
//
// The benchmark driver (bench/make_work) is byte-for-byte the same workload as
// the one shipped in N05.cpp so that outputs and timings are directly
// comparable.

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <map>
#include <random>
#include <string>
#include <utility>
#include <vector>

using i64 = int64_t;
using u64 = uint64_t;
using Out = std::vector<u64>;

struct Input {
    std::mt19937 g;
    explicit Input(unsigned seed) : g(seed) {}
    int take(int limit) { return static_cast<int>(g() % limit); }
};

struct Change { int cell, t, v; };

// ---------------------------------------------------------------------------
// Fast exact solver.
// ---------------------------------------------------------------------------
// Fallback for ids outside [0, cell_count): group by cell with a map so that
// arbitrary/negative column ids behave exactly like the reference (an out-of-
// range write simply never matches a valid column, and a query on an unknown
// column yields 0) instead of indexing out of bounds.
static Out solve_map(const std::vector<Change>& changes,
                     const std::vector<std::pair<int, int>>& queries) {
    std::map<int, std::vector<std::pair<std::pair<int, int>, int>>> by_cell;
    for (std::size_t i = 0; i < changes.size(); ++i) {
        const auto& c = changes[i];
        by_cell[c.cell].push_back({{c.t, static_cast<int>(i)}, c.v});
    }
    for (auto& kv : by_cell) std::sort(kv.second.begin(), kv.second.end());

    Out out;
    out.reserve(queries.size());
    for (const auto& q : queries) {
        u64 value = 0;
        auto it = by_cell.find(q.first);
        if (it != by_cell.end()) {
            const auto& hist = it->second;
            int lo = 0, hi = static_cast<int>(hist.size());
            while (lo < hi) {
                const int mid = lo + ((hi - lo) >> 1);
                if (hist[static_cast<std::size_t>(mid)].first.first <= q.second) lo = mid + 1;
                else hi = mid;
            }
            if (lo > 0) {
                const int v = hist[static_cast<std::size_t>(lo - 1)].second;
                value = static_cast<u64>(static_cast<i64>(v));
            }
        }
        out.push_back(value);
    }
    return out;
}

static Out solve_fast(const std::vector<Change>& changes,
                      const std::vector<std::pair<int, int>>& queries,
                      int cell_count) {
    Out out;
    out.reserve(queries.size());
    if (cell_count <= 0) {
        out.assign(queries.size(), 0);
        return out;
    }

    // Guard: the counting-sort fast path requires every id in [0, cell_count).
    for (const auto& c : changes)
        if (c.cell < 0 || c.cell >= cell_count) return solve_map(changes, queries);
    for (const auto& q : queries)
        if (q.first < 0 || q.first >= cell_count) return solve_map(changes, queries);

    const int m = static_cast<int>(changes.size());

    // Counting sort of log positions by cell; stable, so each bucket stays in
    // log order.
    std::vector<int> start(static_cast<std::size_t>(cell_count) + 1, 0);
    for (const auto& c : changes) ++start[static_cast<std::size_t>(c.cell) + 1];
    for (int i = 0; i < cell_count; ++i) start[i + 1] += start[i];

    std::vector<int> order(static_cast<std::size_t>(m));
    {
        std::vector<int> cursor(start.begin(), start.end() - 1);
        for (int i = 0; i < m; ++i)
            order[static_cast<std::size_t>(cursor[changes[i].cell]++)] = i;
    }

    // Per-cell sort by (time, log index).  The log index tie-break is what
    // makes "last write in the log wins" hold for duplicated instants.
    for (int c = 0; c < cell_count; ++c) {
        const int b = start[c], e = start[c + 1];
        if (e - b > 1) {
            std::sort(order.begin() + b, order.begin() + e,
                      [&changes](int x, int y) {
                          if (changes[x].t != changes[y].t)
                              return changes[x].t < changes[y].t;
                          return x < y;
                      });
        }
    }

    for (const auto& q : queries) {
        const int cell = q.first;
        const int t = q.second;
        const int base = start[cell];
        int lo = base, hi = start[cell + 1];
        while (lo < hi) {  // find first entry with time > t
            const int mid = lo + ((hi - lo) >> 1);
            if (changes[static_cast<std::size_t>(order[mid])].t <= t) lo = mid + 1;
            else hi = mid;
        }
        u64 value = 0;
        if (lo > base) {
            const int idx = order[static_cast<std::size_t>(lo - 1)];
            value = static_cast<u64>(static_cast<i64>(changes[static_cast<std::size_t>(idx)].v));
        }
        out.push_back(value);
    }
    return out;
}

// ---------------------------------------------------------------------------
// Oracle: identical in behaviour to the published reference (double loop).
// ---------------------------------------------------------------------------
static Out solve_naive(const std::vector<Change>& changes,
                       const std::vector<std::pair<int, int>>& queries) {
    Out out;
    out.reserve(queries.size());
    for (const auto& q : queries) {
        int best = -1, val = 0;
        for (const auto& x : changes)
            if (x.cell == q.first && x.t >= best && x.t <= q.second) {
                best = x.t;
                val = x.v;
            }
        out.push_back(static_cast<u64>(static_cast<i64>(val)));
    }
    return out;
}

// ---------------------------------------------------------------------------
// Workload generator: mirrors N05.cpp exactly.
// ---------------------------------------------------------------------------
struct Workload {
    int cells;
    std::vector<Change> changes;
    std::vector<std::pair<int, int>> queries;
};

static Workload make_workload(int kind, unsigned seed) {
    Input rng(seed);
    const int n = kind ? 28000 : 70, f = kind ? 4200 : 12;
    Workload wl{f, {}, {}};
    for (int i = 0; i < n; ++i)
        wl.changes.push_back({rng.take(f), rng.take(n / (kind == 2 ? 8 : 3)), rng.take(1000) - 500});
    for (int i = 0; i < (kind ? 14000 : 90); ++i)
        wl.queries.emplace_back(rng.take(f), rng.take(n / 3));
    return wl;
}

static auto make_work(int kind, unsigned seed) {
    const Workload wl = make_workload(kind, seed);
    return [wl](bool /*fast*/) {
        return solve_fast(wl.changes, wl.queries, wl.cells);
    };
}

template <class Test>
static int bench(int argc, char** argv, Test test) {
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
        for (std::size_t i = 0; i < (std::string(argv[4]) == "all" ? expected.size() : std::min<std::size_t>(expected.size(), 12)); ++i)
            std::cout << static_cast<i64>(expected[i]) << ' ';
        std::cout << '\n';
    }
    return 0;
}

// ---------------------------------------------------------------------------
// Self-check: randomized + targeted comparison of fast vs oracle.
// ---------------------------------------------------------------------------
static int self_check() {
    std::mt19937 rng(0xC0FFEEu);
    int cases = 0;
    for (int iter = 0; iter < 4000; ++iter) {
        const int cells = 1 + static_cast<int>(rng() % 5u);
        const int n = static_cast<int>(rng() % 60u);
        const int tmax = 1 + static_cast<int>(rng() % 8u);  // tiny => many duplicate instants
        std::vector<Change> changes;
        for (int i = 0; i < n; ++i)
            changes.push_back({static_cast<int>(rng() % cells), static_cast<int>(rng() % tmax),
                               static_cast<int>(rng() % 2000u) - 1000});
        const int qn = static_cast<int>(rng() % 60u);
        std::vector<std::pair<int, int>> queries;
        for (int i = 0; i < qn; ++i)
            queries.emplace_back(static_cast<int>(rng() % cells),
                                 static_cast<int>(rng() % (tmax + 3u)));
        const Out fast = solve_fast(changes, queries, cells);
        const Out naive = solve_naive(changes, queries);
        if (fast != naive) {
            std::cerr << "FAIL random case " << iter << ": fast/naive mismatch\n";
            for (std::size_t i = 0; i < fast.size(); ++i)
                if (fast[i] != naive[i])
                    std::cerr << "  query " << queries[i].first << ',' << queries[i].second
                              << " fast=" << static_cast<i64>(fast[i])
                              << " naive=" << static_cast<i64>(naive[i]) << '\n';
            return 1;
        }
        ++cases;
    }

    struct Targeted {
        const char* name;
        std::vector<Change> changes;
        std::vector<std::pair<int, int>> queries;
        std::vector<i64> expect;
    };
    const std::vector<Targeted> targeted = {
        {"same instant, later log wins",
         {{0, 5, 10}, {0, 5, 20}, {0, 7, -3}, {1, 2, 99}},
         {{0, 5}, {0, 4}, {0, 6}, {0, 7}, {0, 8}, {1, 1}, {1, 2}, {2, 5}, {0, 0}},
         {20, 0, 20, -3, -3, 0, 99, 0, 0}},
        {"out-of-order log",
         {{0, 7, -3}, {0, 5, 10}, {0, 5, 20}},
         {{0, 6}, {0, 7}, {0, 4}},
         {20, -3, 0}},
        {"triple duplicate interleaved",
         {{0, 3, 1}, {0, 5, 2}, {0, 5, 3}, {0, 4, 9}, {0, 5, 4}},
         {{0, 3}, {0, 4}, {0, 5}, {0, 2}},
         {1, 9, 4, 0}},
        {"empty log",
         {},
         {{0, 0}, {3, 9}},
         {0, 0}},
        {"out-of-range ids fall back safely",
         {{0, 5, 7}, {9, 5, 11}, {-2, 5, 13}, {3, 1, -4}},
         {{0, 5}, {1, 5}, {9, 5}, {-2, 5}, {3, 1}, {0, 4}},
         {7, 0, 11, 13, -4, 0}},
    };
    for (const auto& tc : targeted) {
        const Out got = solve_fast(tc.changes, tc.queries, 4);
        Out want;
        for (i64 v : tc.expect) want.push_back(static_cast<u64>(v));
        if (got != want) {
            std::cerr << "FAIL targeted case: " << tc.name << '\n';
            for (std::size_t i = 0; i < got.size(); ++i)
                std::cerr << "  query " << tc.queries[i].first << ',' << tc.queries[i].second
                          << " got=" << static_cast<i64>(got[i])
                          << " want=" << static_cast<i64>(want[i]) << '\n';
            return 1;
        }
        ++cases;
    }

    std::cout << "self-check: " << cases << " cases OK\n";
    return 0;
}

// Dump "cells\nn_changes\nchanges...\nqueries..." for an external oracle.
static int dump_workload(int kind, unsigned seed) {
    const Workload wl = make_workload(kind, seed);
    std::cout << wl.cells << ' ' << wl.changes.size() << ' ' << wl.queries.size() << '\n';
    for (const auto& c : wl.changes) std::cout << c.cell << ' ' << c.t << ' ' << c.v << '\n';
    for (const auto& q : wl.queries) std::cout << q.first << ' ' << q.second << '\n';
    return 0;
}

// Read a workload from stdin (same format as --dump) and print every answer.
static int solve_stdin() {
    int cells = 0, n = 0, q = 0;
    if (!(std::cin >> cells >> n >> q)) return 2;
    std::vector<Change> changes(static_cast<std::size_t>(n));
    for (auto& c : changes) std::cin >> c.cell >> c.t >> c.v;
    std::vector<std::pair<int, int>> queries(static_cast<std::size_t>(q));
    for (auto& x : queries) std::cin >> x.first >> x.second;
    const Out out = solve_fast(changes, queries, cells);
    for (std::size_t i = 0; i < out.size(); ++i) {
        std::cout << static_cast<i64>(out[i]);
        std::cout << (i + 1 == out.size() ? '\n' : ' ');
    }
    if (out.empty()) std::cout << '\n';
    return 0;
}

int main(int argc, char** argv) {
    if (argc > 1 && std::string(argv[1]) == "--check") return self_check();
    if (argc > 1 && std::string(argv[1]) == "--solve") return solve_stdin();
    if (argc > 2 && std::string(argv[1]) == "--dump") {
        const int kind = std::atoi(argv[2]);
        const unsigned seed = argc > 3 ? std::strtoul(argv[3], nullptr, 10) : 17;
        return dump_workload(kind, seed);
    }
    return bench(argc, argv, make_work);
}

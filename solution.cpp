// Fast equivalent of the public reference N09.cpp.
//
// The reference runs one Dijkstra per station (96 runs over the 120x120 grid)
// and keeps, per cell, the best (distance, station) pair and the best pair
// whose station belongs to a different fault group.
//
// Key observation: the answer per cell is
//   preferred = min over stations            (d_i(x), i)
//   backup    = min over stations of other groups (d_i(x), i)
// so the stations can be folded into their fault groups (at most 9).  For each
// group g a single multi-source Dijkstra from all stations of g yields the
// best (distance, min station id) of that group at every cell.  The overall
// best and the best from another group are then the top two entries with
// distinct group ids, which are combined as the groups are processed.
//
// The multi-source Dijkstra uses a bucket (Dial) queue, because all node
// entry costs are in 1..4.  The minimum station id among shortest paths is
// resolved in the same sweep: every edge has weight >= 1, so all predecessors
// of a cell at distance d have distance < d and are already finalised when the
// cell is popped.
//
// The CLI/benchmark wrapper is byte-for-byte the reference one so the program
// can be swapped in directly.

#include <algorithm>
#include <array>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <limits>
#include <random>
#include <string>
#include <tuple>
#include <utility>
#include <vector>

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
int bench(int argc, char** argv, Test test) {
    const int variant = argc > 1 ? std::atoi(argv[1]) : 0;
    const unsigned seed = argc > 2 ? std::strtoul(argv[2], nullptr, 10) : 17;
    const int repeats = argc > 3 ? std::atoi(argv[3]) : 3;
    const bool print_results = argc > 4 && std::string(argv[4]) == "values";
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
        for (std::size_t i = 0; i < std::min<std::size_t>(expected.size(),12); ++i)
            std::cout << static_cast<i64>(expected[i]) << ' ';
        std::cout << '\n';
    }
    return 0;
}

auto make_work(int kind, unsigned seed) {
    Input rng(seed);
    const int side = kind ? 120 : 12, n = side * side, m = kind ? 96 : 8;
    VI toll(n), source(m), group(m);
    for (int& v : toll) v = rng.take(9) == 0 ? -1 : 1 + rng.take(4);
    for (int i = 0; i < m; ++i) {
        source[i] = i % 6 == 1 ? source[i - 1] : rng.take(n);
        group[i] = rng.take(9);
        toll[source[i]] = 1;
    }

    // Stations grouped by fault group.  Co-located stations of the same group
    // collapse to the smallest station id at that cell.
    std::array<std::vector<std::pair<int, int>>, 9> gsrc;
    for (int i = 0; i < m; ++i) gsrc[group[i]].push_back({source[i], i});
    std::array<bool, 9> used{};
    for (int g = 0; g < 9; ++g) {
        auto& v = gsrc[g];
        if (v.empty()) continue;
        used[g] = true;
        std::sort(v.begin(), v.end());
        std::vector<std::pair<int, int>> merged;
        merged.reserve(v.size());
        for (const auto& p : v) {
            if (!merged.empty() && merged.back().first == p.first) {
                if (p.second < merged.back().second) merged.back().second = p.second;
            } else {
                merged.push_back(p);
            }
        }
        v.swap(merged);
    }

    return [=](bool) -> Out {
        constexpr int INF = 1000000000;
        const int maxD = 4 * n + 8;

        std::vector<int> d(n), did(n);
        std::vector<char> done(n);
        std::vector<int> bhead(maxD + 1, -1);
        std::vector<int> nxt, enode;
        nxt.reserve(static_cast<std::size_t>(n) * 4 + 16);
        enode.reserve(static_cast<std::size_t>(n) * 4 + 16);

        // best / second-best (distance, station id) per cell; second must come
        // from a different fault group than best.
        std::vector<int> bd(n, INF), bi(n, -1), sd(n, INF), si(n, -1);

        for (int g = 0; g < 9; ++g) {
            if (!used[g]) continue;

            std::fill(d.begin(), d.end(), INF);
            std::fill(done.begin(), done.end(), 0);
            std::fill(bhead.begin(), bhead.end(), -1);
            nxt.clear();
            enode.clear();

            auto push = [&](int x, int nd) {
                enode.push_back(x);
                nxt.push_back(bhead[nd]);
                bhead[nd] = static_cast<int>(enode.size()) - 1;
            };
            for (const auto& p : gsrc[g]) {
                d[p.first] = 0;
                did[p.first] = p.second;
                push(p.first, 0);
            }

            int cur = 0;
            while (true) {
                while (cur <= maxD && bhead[cur] < 0) ++cur;
                if (cur > maxD) break;
                const int first = bhead[cur];
                bhead[cur] = -1;
                for (int ei = first; ei != -1; ei = nxt[ei]) {
                    const int x = enode[ei];
                    if (done[x] || d[x] != cur) continue;
                    done[x] = 1;
                    const int cx = x % side, cy = x / side;
                    const int t = toll[x];

                    if (cur > 0) {
                        // All predecessors have smaller distance and are final.
                        int bid = INF;
                        if (cx > 0)      { int p = x - 1;    if (d[p] + t == cur && did[p] < bid) bid = did[p]; }
                        if (cx + 1 < side){ int p = x + 1;   if (d[p] + t == cur && did[p] < bid) bid = did[p]; }
                        if (cy > 0)      { int p = x - side; if (d[p] + t == cur && did[p] < bid) bid = did[p]; }
                        if (cy + 1 < side){ int p = x + side;if (d[p] + t == cur && did[p] < bid) bid = did[p]; }
                        did[x] = bid;
                    }

                    if (cx > 0) {
                        const int y = x - 1, w = toll[y];
                        if (w > 0) { const int nd = cur + w; if (nd < d[y]) { d[y] = nd; push(y, nd); } }
                    }
                    if (cx + 1 < side) {
                        const int y = x + 1, w = toll[y];
                        if (w > 0) { const int nd = cur + w; if (nd < d[y]) { d[y] = nd; push(y, nd); } }
                    }
                    if (cy > 0) {
                        const int y = x - side, w = toll[y];
                        if (w > 0) { const int nd = cur + w; if (nd < d[y]) { d[y] = nd; push(y, nd); } }
                    }
                    if (cy + 1 < side) {
                        const int y = x + side, w = toll[y];
                        if (w > 0) { const int nd = cur + w; if (nd < d[y]) { d[y] = nd; push(y, nd); } }
                    }
                }
            }

            for (int x = 0; x < n; ++x) {
                const int cd = d[x];
                if (cd >= INF) continue;
                const int ci = did[x];
                if (cd < bd[x] || (cd == bd[x] && ci < bi[x])) {
                    sd[x] = bd[x]; si[x] = bi[x];
                    bd[x] = cd;    bi[x] = ci;
                } else if (cd < sd[x] || (cd == sd[x] && ci < si[x])) {
                    sd[x] = cd; si[x] = ci;
                }
            }
        }

        Out out;
        out.reserve(static_cast<std::size_t>(n) * 4);
        for (int x = 0; x < n; ++x) {
            out.push_back(bi[x]);
            out.push_back(bi[x] < 0 ? -1 : bd[x]);
            out.push_back(si[x]);
            out.push_back(si[x] < 0 ? -1 : sd[x]);
        }
        return out;
    };
}

int main(int argc, char** argv) { return bench(argc, argv, make_work); }

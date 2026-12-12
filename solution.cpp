// Fast reference-compatible solution for the weighted interval scheduling
// "best schedule containing each window + number of optimal id-sets" problem.
//
// Interface (identical to the published benchmark N27.cpp):
//   solution [variant] [seed] [repeats] [mode]
//     variant : 0 -> n = 40, 1 -> n = 17000 (generated data)
//     mode    : "values" prints the first 12 answers, "dump" prints all of them
//   solution --stdin [mode]
//     stdin   : n, then n lines "a b gain" (half-open window [a, b), id = line index)
//
// Output header matches N27.cpp: "<count> <fingerprint> <median_ms>".

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <random>
#include <string>
#include <tuple>
#include <vector>

using i64 = int64_t;
using u64 = uint64_t;
using Out = std::vector<u64>;

static const int MOD = 1000000007;

struct Window {
    int a, b, g, id;
};

struct Input {
    std::mt19937 g;
    explicit Input(unsigned seed) : g(seed) {}
    int take(int limit) { return static_cast<int>(g() % limit); }
};

// Best value / number of optimal subsets among all windows of `w`.
struct Side {
    std::vector<i64> best;
    std::vector<int> ways;
};

// Windows are compatible iff one half-open interval ends no later than the
// other one starts (b <= c or d <= a), so endpoints that touch are compatible
// and several windows may share the same end instant.
static Side sweep(const std::vector<Window>& w) {
    const int n = static_cast<int>(w.size());
    std::vector<int> order(n);
    for (int i = 0; i < n; ++i) order[i] = i;
    std::sort(order.begin(), order.end(), [&](int x, int y) {
        return std::tie(w[x].b, w[x].id) < std::tie(w[y].b, w[y].id);
    });

    std::vector<int> ends(n);
    std::vector<i64> prefBest(n + 1, 0);
    std::vector<int> prefWays(n + 1, 1);

    for (int pos = 0; pos < n; ++pos) {
        const Window& z = w[order[pos]];
        ends[pos] = z.b;
        const int q = static_cast<int>(
            std::upper_bound(ends.begin(), ends.begin() + pos, z.a) - ends.begin());
        const i64 skip = prefBest[pos];
        const i64 take = prefBest[q] + z.g;
        prefBest[pos + 1] = std::max(skip, take);
        i64 ways = 0;
        if (skip == prefBest[pos + 1]) ways += prefWays[pos];
        if (take == prefBest[pos + 1]) ways += prefWays[q];
        prefWays[pos + 1] = static_cast<int>(ways % MOD);
    }

    Side res;
    res.best.assign(n, 0);
    res.ways.assign(n, 1);
    for (int pos = 0; pos < n; ++pos) {
        const Window& z = w[order[pos]];
        const int q = static_cast<int>(
            std::upper_bound(ends.begin(), ends.begin() + pos, z.a) - ends.begin());
        res.best[z.id] = prefBest[q];
        res.ways[z.id] = prefWays[q];
    }
    return res;
}

static Out solve(const std::vector<Window>& w) {
    const int n = static_cast<int>(w.size());
    const Side left = sweep(w);

    std::vector<Window> mirrored(n);
    for (int i = 0; i < n; ++i)
        mirrored[i] = Window{-w[i].b, -w[i].a, w[i].g, w[i].id};
    const Side right = sweep(mirrored);

    Out out;
    out.reserve(static_cast<std::size_t>(2) * n);
    for (int i = 0; i < n; ++i) {
        out.push_back(static_cast<u64>(left.best[i] + w[i].g + right.best[i]));
        out.push_back(static_cast<u64>(static_cast<i64>(left.ways[i]) * right.ways[i] % MOD));
    }
    return out;
}

static u64 fingerprint(const Out& values) {
    u64 h = 0x1f123bb5ULL;
    for (const auto value : values)
        h ^= value + 0x9e3779b97f4a7c15ULL + (h << 6) + (h >> 2);
    return h;
}

static void emit(const Out& values, const char* mode, double median_ms) {
    std::cout << values.size() << ' ' << fingerprint(values) << ' ' << median_ms << '\n';
    if (std::strcmp(mode, "values") == 0) {
        for (std::size_t i = 0; i < std::min<std::size_t>(values.size(), 12); ++i)
            std::cout << static_cast<i64>(values[i]) << ' ';
        std::cout << '\n';
    } else if (std::strcmp(mode, "dump") == 0) {
        for (std::size_t i = 0; i < values.size(); ++i)
            std::cout << static_cast<i64>(values[i]) << (i + 1 == values.size() ? '\n' : ' ');
    }
}

static std::vector<Window> generate(int kind, unsigned seed) {
    Input rng(seed);
    const int n = kind ? 17000 : 40;
    std::vector<Window> w;
    w.reserve(n);
    for (int i = 0; i < n; ++i) {
        const int a = rng.take(kind ? 3570 : 27);
        const int d = 1 + rng.take(91);
        w.push_back(Window{a, a + d, i % 4 ? int(rng.take(15)) - 6 : 0, i});
    }
    return w;
}

int main(int argc, char** argv) {
    if (argc > 1 && std::strcmp(argv[1], "--stdin") == 0) {
        const char* mode = argc > 2 ? argv[2] : "quiet";
        int n = 0;
        if (!(std::cin >> n) || n < 0) return 2;
        std::vector<Window> w;
        w.reserve(n);
        for (int i = 0; i < n; ++i) {
            int a, b, g;
            if (!(std::cin >> a >> b >> g)) return 2;
            w.push_back(Window{a, b, g, i});
        }
        emit(solve(w), mode, 0.0);
        return 0;
    }

    const int variant = argc > 1 ? std::atoi(argv[1]) : 0;
    const unsigned seed = argc > 2 ? std::strtoul(argv[2], nullptr, 10) : 17;
    const int repeats = argc > 3 ? std::atoi(argv[3]) : 3;
    const char* mode = argc > 4 ? argv[4] : "quiet";

    const auto work = generate(variant, seed);
    using Clock = std::chrono::steady_clock;
    std::vector<double> times;
    Out expected;
    for (int i = 0; i < repeats; ++i) {
        const auto start = Clock::now();
        auto result = solve(work);
        const auto stop = Clock::now();
        times.push_back(std::chrono::duration<double, std::milli>(stop - start).count());
        if (i == 0) expected = std::move(result);
        else if (result != expected) return 41;
    }
    std::sort(times.begin(), times.end());
    emit(expected, mode, times[repeats / 2]);
    return 0;
}

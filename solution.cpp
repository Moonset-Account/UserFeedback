#include <algorithm>
#include <cstdint>
#include <cstdlib>
#include <chrono>
#include <iostream>
#include <random>
#include <string>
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
    const int cap = kind ? 26000 : 170, m = kind ? 80 : 12;
    struct Choice { int w, v, n; };
    std::vector<Choice> choices;
    for (int i = 0; i < m; ++i)
        choices.push_back({1 + rng.take(kind == 2 ? 110 : 180),
                           rng.take(100) - 23,
                           kind ? 1 + rng.take(120) : 1 + rng.take(7)});
    return [=](bool /*fast*/) {
        const int missing = -1000000000;
        VI best(cap + 1, missing);
        best[0] = 0;

        // Monotone-queue bounded knapsack.
        // For each item (w, v, n), split capacities by residue r mod w:
        //   next[r + k*w] = max over j in [k-n, k] of best[r + j*w] + (k-j)*v
        //                 = k*v + max over j in [k-n, k] of (best[r + j*w] - j*v)
        // A monotonic deque over the key best[r+j*w]-j*v gives O(cap) per item.
        VI qidx(cap + 1);
        VI qkey(cap + 1);
        for (const auto& ch : choices) {
            const int w = ch.w, v = ch.v, n = ch.n;
            VI next(best);  // j = 0 (take zero copies) keeps previous values
            for (int r = 0; r < w && r <= cap; ++r) {
                int head = 0, tail = 0;  // queue: [head, tail)
                int k = 0;
                for (int c = r; c <= cap; c += w, ++k) {
                    // Insert state j = k (reachability taken from best, the previous layer)
                    if (best[c] != missing) {
                        const int key = best[c] - k * v;
                        while (head < tail && qkey[tail - 1] <= key) --tail;
                        qidx[tail] = k;
                        qkey[tail] = key;
                        ++tail;
                    }
                    // Drop states that can no longer reach k with at most n copies
                    while (head < tail && qidx[head] < k - n) ++head;
                    if (head < tail) {
                        const int cand = qkey[head] + k * v;
                        if (cand > next[c]) next[c] = cand;
                    }
                }
            }
            best.swap(next);
        }
        return Out(best.begin(), best.end());
    };
}

int main(int argc, char** argv) { return bench(argc, argv, make_work); }

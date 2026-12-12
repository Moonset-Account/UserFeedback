// Independent cross-check: naive bounded-knapsack DP vs monotone-queue DP
// on randomized and handcrafted small cases (including negative values,
// unreachable capacities, zero-value items and boundary weights/counts).
#include <algorithm>
#include <array>
#include <cstdint>
#include <iostream>
#include <random>
#include <vector>

using VI = std::vector<int>;

static const int MISSING = -1000000000;

static VI naive(int cap, const std::vector<std::array<int, 3>>& choices) {
    VI best(cap + 1, MISSING);
    best[0] = 0;
    for (auto ch : choices) {
        int w = ch[0], v = ch[1], n = ch[2];
        VI next(best);
        for (int c = 0; c <= cap; ++c) {
            if (best[c] == MISSING) continue;
            for (int j = 1; j <= n && c + j * w <= cap; ++j)
                next[c + j * w] = std::max(next[c + j * w], best[c] + j * v);
        }
        best.swap(next);
    }
    return best;
}

static VI monotone(int cap, const std::vector<std::array<int, 3>>& choices) {
    VI best(cap + 1, MISSING);
    best[0] = 0;
    VI qidx(cap + 1), qkey(cap + 1);
    for (auto ch : choices) {
        int w = ch[0], v = ch[1], n = ch[2];
        VI next(best);
        for (int r = 0; r < w && r <= cap; ++r) {
            int head = 0, tail = 0, k = 0;
            for (int c = r; c <= cap; c += w, ++k) {
                if (best[c] != MISSING) {
                    int key = best[c] - k * v;
                    while (head < tail && qkey[tail - 1] <= key) --tail;
                    qidx[tail] = k;
                    qkey[tail] = key;
                    ++tail;
                }
                while (head < tail && qidx[head] < k - n) ++head;
                if (head < tail) {
                    int cand = qkey[head] + k * v;
                    if (cand > next[c]) next[c] = cand;
                }
            }
        }
        best.swap(next);
    }
    return best;
}

int main() {
    int cases = 0;
    // Handcrafted edge cases: {weight, value, count}
    std::vector<std::vector<std::array<int, 3>>> hand = {
        {},                                   // no item types
        {{1, -5, 3}},                         // only negative value
        {{1, 0, 5}},                          // zero value
        {{3, 7, 2}},                          // unreachable costs remain missing
        {{200, 1, 2}},                        // every weight exceeds cap
        {{1, 10, 200}},                       // count larger than cap
        {{1, -3, 5}, {2, 4, 3}, {3, -1, 2}}, // mixed signs
        {{5, 0, 1}, {5, 0, 1}},               // duplicate zero-value types
        {{2, 1, 0}},                          // zero count
        {{1, 100, 1}, {1, -100, 1}},          // canceling types
    };
    std::mt19937 rng(20261212);
    for (int cap : {0, 1, 5, 17, 50, 170}) {
        for (const auto& h : hand) {
            auto a = naive(cap, h), b = monotone(cap, h);
            ++cases;
            if (a != b) {
                std::cerr << "HAND MISMATCH cap=" << cap << " case=" << cases << '\n';
                return 1;
            }
        }
        for (int t = 0; t < 200; ++t) {
            int m = 1 + rng() % 8;
            std::vector<std::array<int, 3>> ch;
            for (int i = 0; i < m; ++i)
                ch.push_back({1 + (int)(rng() % 20),
                              (int)(rng() % 41) - 20,
                              (int)(rng() % 10)});
            auto a = naive(cap, ch), b = monotone(cap, ch);
            ++cases;
            if (a != b) {
                std::cerr << "RANDOM MISMATCH cap=" << cap << " case=" << cases << '\n';
                return 1;
            }
        }
    }
    std::cout << "DP_CHECK_OK cases=" << cases << '\n';
    return 0;
}

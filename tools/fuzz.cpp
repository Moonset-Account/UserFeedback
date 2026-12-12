// Adversarial differential test: builds workloads directly (bypassing the
// mt19937 stream) that hammer the cases the reference is sensitive to:
//   - stamps whose box starts outside the grid or crosses the far edge,
//   - repeated replacement of the same slot, including negative values,
//   - degenerate (zero-area) rectangles,
//   - reads immediately after each replacement, in arrival order.
// Both solvers must agree on every reading.
#include <cstdio>
#include <cstdlib>
#include <random>

#include "../common.hpp"

namespace {

int failures = 0;

void check_case(const char* name, const n01fast::Work& w) {
    const auto slow = n01fast::solve_slow(w);
    const auto fast = n01fast::solve_fast(w);
    if (slow.size() != fast.size()) {
        std::printf("FAIL %s: size %zu vs %zu\n", name, slow.size(), fast.size());
        ++failures;
        return;
    }
    for (std::size_t i = 0; i < slow.size(); ++i) {
        if (slow[i] != fast[i]) {
            std::printf("FAIL %s: reading %zu: ref %lld fast %lld\n", name, i,
                        static_cast<long long>(static_cast<n01fast::i64>(slow[i])),
                        static_cast<long long>(static_cast<n01fast::i64>(fast[i])));
            ++failures;
            return;
        }
    }
}

// Random rectangles with coordinates in [-margin, side + margin).
n01fast::Work random_work(unsigned seed, int side, int slots, int rounds, int per,
                          int margin, int max_w, int value_lo, int value_hi) {
    std::mt19937 g(seed);
    auto pick = [&](int hi) { return static_cast<int>(g() % static_cast<unsigned>(hi)); };
    n01fast::Work w{side, slots, per, {}};    w.rounds.resize(rounds);
    for (int i = 0; i < rounds; ++i) {
        n01fast::Round& r = w.rounds[i];
        r.slot = pick(slots);
        const int x = pick(side + 2 * margin) - margin;
        const int y = pick(side + 2 * margin) - margin;
        r.rect.x = x;
        r.rect.y = y;
        r.rect.X = x + pick(max_w + 1);
        r.rect.Y = y + pick(max_w + 1);
        r.rect.value = value_lo + pick(value_hi - value_lo + 1);
        r.at.resize(per);
        for (int j = 0; j < per; ++j) r.at[j] = {pick(side), pick(side)};
    }
    return w;
}

}  // namespace

int main() {
    // 1) Same-shape workloads as the real one, several seeds, including the
    //    published smoke variant.
    for (unsigned seed = 0; seed < 12; ++seed) {
        check_case("generated-small", n01fast::make_work(0, seed));
        check_case("generated-large", n01fast::make_work(1, seed));
    }

    // 2) Stamps that always straddle the left/top edge, always extend past the
    //    right/bottom edge, and always come with negative values.
    for (int mode = 0; mode < 4; ++mode) {
        for (unsigned seed = 0; seed < 8; ++seed) {
            n01fast::Work w{64, 8, 24, {}};
            w.rounds.resize(500);
            std::mt19937 g(seed + 1000u * mode);
            auto pick = [&](int hi) { return static_cast<int>(g() % static_cast<unsigned>(hi)); };
            for (auto& r : w.rounds) {
                r.slot = pick(w.slots);
                int x, y, X, Y;
                switch (mode) {
                    case 0:  // starts left/top of the grid
                        x = -pick(40); y = -pick(40);
                        X = x + pick(60); Y = y + pick(60);
                        break;
                    case 1:  // extends past right/bottom
                        x = pick(64); y = pick(64);
                        X = x + 64 + pick(40); Y = y + 64 + pick(40);
                        break;
                    case 2:  // fully outside on both sides
                        x = -pick(40) - 1; y = 64 + pick(20);
                        X = x + pick(80); Y = y + pick(30);
                        break;
                    default:  // zero area / inverted ranges
                        x = pick(80) - 8; y = pick(80) - 8;
                        X = pick(2) ? x : x - pick(10);
                        Y = pick(2) ? y : y - pick(10);
                        break;
                }
                r.rect = n01fast::Rect{x, y, X, Y, -40 + pick(81)};
                // Force negative values half of the time to exercise
                // "old contribution was negative" removal.
                if (pick(2)) r.rect.value = -pick(41);
                r.at.resize(24);
                for (auto& p : r.at) p = {pick(64), pick(64)};
            }
            check_case("edge-modes", w);
        }
    }

    // 3) A single slot replaced on every round: nothing may accumulate, each
    //    read must equal exactly the value of the current rectangle.
    for (unsigned seed = 0; seed < 6; ++seed) {
        std::mt19937 g(seed + 77);
        auto pick = [&](int hi) { return static_cast<int>(g() % static_cast<unsigned>(hi)); };
        n01fast::Work w{32, 1, 8, {}};
        w.rounds.resize(400);
        for (auto& r : w.rounds) {
            r.slot = 0;
            const int x = pick(48) - 8, y = pick(48) - 8;
            r.rect = n01fast::Rect{x, y, x + pick(33), y + pick(33), pick(81) - 40};
            r.at.resize(8);
            for (auto& p : r.at) p = {pick(32), pick(32)};
        }
        check_case("single-slot-churn", w);
    }

    // 4) Small random fuzz, many seeds and shapes.
    for (unsigned seed = 0; seed < 40; ++seed) {
        const int side = 1 + static_cast<int>(seed % 33);
        const int slots = 1 + static_cast<int>(seed % 7);
        const int rounds = 50 + static_cast<int>(seed * 13 % 400);
        const int margin = static_cast<int>(seed % 12);
        const int max_w = 1 + static_cast<int>(seed * 7 % 50);
        check_case("fuzz", random_work(seed, side, slots, rounds, 6, margin, max_w, -40, 40));
    }

    // 5) Large grid, full size, many seeds, with out-of-grid stamps mixed in.
    for (unsigned seed = 0; seed < 6; ++seed)
        check_case("fuzz-320", random_work(seed + 500, 320, 640, 2400, 70, 8, 320, -40, 40));

    if (failures) {
        std::printf("%d failing cases\n", failures);
        return 1;
    }
    std::printf("all differential cases passed\n");
    return 0;
}

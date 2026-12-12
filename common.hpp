// Shared workload definition + slow (reference-style) and fast solvers.
//
// The workload is defined by the published reference material N01.cpp:
//   - a 320x320 feature grid (kind = 1) with 640 stamp slots and 2400 rounds,
//     or the 16x16 / 12 slot / 32 round smoke variant (kind = 0);
//   - every round replaces the rectangle held by one slot, then reads the sum
//     of the values of all live rectangles covering each of 70 query points
//     (4 points in the smoke variant), in arrival order.
//
// Rectangles are *not* clipped to the grid by the reference: a stamp may start
// at -8 and may extend past the right/bottom edge.  The reference tests only
// `x <= px < X`, so the correct semantics is "rectangle clipped to the grid".
#pragma once

#include <array>
#include <cstdint>
#include <random>
#include <utility>
#include <vector>

namespace n01fast {

using i64 = int64_t;
using u64 = uint64_t;
using Out = std::vector<u64>;

// Named differently from N01.cpp's `Input` so both headers can be included in
// the comparison harness without an ODR clash.
struct SeedRng {
    std::mt19937 g;
    explicit SeedRng(unsigned seed) : g(seed) {}
    int take(int limit) { return static_cast<int>(g() % limit); }
};

struct Rect {
    int x, y, X, Y, value;
};

struct Round {
    int slot;
    Rect rect;
    std::vector<std::pair<int, int>> at;
};

struct Work {
    int side;
    int slots;
    int points_per_round;
    std::vector<Round> rounds;
};

// Consumes the random stream in exactly the same order as N01.cpp so the
// generated workload is bit-for-bit identical to the reference.
inline Work make_work(int kind, unsigned seed) {
    SeedRng rng(seed);
    const int side = kind ? 320 : 16;
    const int rounds = kind ? 2400 : 32;
    const int slots = kind ? 640 : 12;
    const int per = kind ? 70 : 4;

    Work w{side, slots, per, {}};
    w.rounds.resize(rounds);
    for (int i = 0; i < rounds; ++i) {
        const int x = rng.take(side + 16) - 8;
        const int y = rng.take(side + 16) - 8;
        Round& r = w.rounds[i];
        r.slot = rng.take(slots);
        r.rect.x = x;
        r.rect.y = y;
        r.rect.X = x + rng.take(side);
        r.rect.Y = y + rng.take(side);
        r.rect.value = rng.take(81) - 40;
        r.at.resize(per);
        for (int j = 0; j < per; ++j)
            r.at[j] = {rng.take(side), rng.take(side)};
    }
    return w;
}

inline bool covers(const Rect& r, int x, int y) {
    return r.x <= x && x < r.X && r.y <= y && y < r.Y;
}

// Straightforward reference-style evaluation: one containment test per live
// slot per query.  Same results and same asymptotic behaviour as N01.cpp.
inline Out solve_slow(const Work& w) {
    std::vector<Rect> live(w.slots, Rect{0, 0, 0, 0, 0});
    Out out;
    out.reserve(static_cast<size_t>(w.rounds.size()) * w.points_per_round);
    for (const Round& r : w.rounds) {
        live[r.slot] = r.rect;
        for (const auto& p : r.at) {
            int sum = 0;
            for (const Rect& s : live)
                if (covers(s, p.first, p.second)) sum += s.value;
            out.push_back(static_cast<u64>(static_cast<i64>(sum)));
        }
    }
    return out;
}

// 2D Fenwick tree over the difference array of the grid.
//   rectangle add  -> 4 point updates, O(log^2 side)
//   point query    -> one prefix sum,  O(log^2 side)
// Fenwick index chains are precomputed per coordinate, which keeps the inner
// loops branch-light (the tree for side=320 is ~415 KB).
class Fenwick2D {
public:
    void init(int side) {
        M_ = side + 1;     // difference-array coordinates are 0..side
        stride_ = M_ + 1;  // Fenwick indices are 1..M_
        tree_.assign(static_cast<size_t>(stride_) * stride_, 0);
        qchain_.resize(M_ + 1);
        uchain_.resize(M_ + 1);
        qlen_.assign(M_ + 1, 0);
        ulen_.assign(M_ + 1, 0);
        for (int x = 0; x <= side; ++x) {
            int i = x + 1, k = 0;
            while (i > 0) { qchain_[x][k++] = i; i -= i & -i; }
            qlen_[x] = k;
            i = x + 1;
            k = 0;
            while (i <= M_) { uchain_[x][k++] = i; i += i & -i; }
            ulen_[x] = k;
        }
    }

    inline void point_add(int x, int y, int v) {
        const int* cx = uchain_[x].data();
        const int nx = ulen_[x];
        const int* cy = uchain_[y].data();
        const int ny = ulen_[y];
        for (int a = 0; a < nx; ++a) {
            int* base = tree_.data() + static_cast<size_t>(cx[a]) * stride_;
            for (int b = 0; b < ny; ++b) base[cy[b]] += v;
        }
    }

    // Adds v on [x1, x2) x [y1, y2); coordinates must already be clipped.
    inline void rect_add(int x1, int y1, int x2, int y2, int v) {
        if (x1 >= x2 || y1 >= y2 || v == 0) return;
        point_add(x1, y1, v);
        point_add(x2, y1, -v);
        point_add(x1, y2, -v);
        point_add(x2, y2, v);
    }

    inline int query(int x, int y) const {
        const int* cx = qchain_[x].data();
        const int nx = qlen_[x];
        const int* cy = qchain_[y].data();
        const int ny = qlen_[y];
        const int* tree = tree_.data();
        int s0 = 0, s1 = 0, s2 = 0, s3 = 0;
        int a = 0;
        for (; a + 4 <= nx; a += 4) {
            const int* b0 = tree + static_cast<size_t>(cx[a]) * stride_;
            const int* b1 = tree + static_cast<size_t>(cx[a + 1]) * stride_;
            const int* b2 = tree + static_cast<size_t>(cx[a + 2]) * stride_;
            const int* b3 = tree + static_cast<size_t>(cx[a + 3]) * stride_;
            for (int b = 0; b < ny; ++b) {
                const int c = cy[b];
                s0 += b0[c]; s1 += b1[c]; s2 += b2[c]; s3 += b3[c];
            }
        }
        for (; a < nx; ++a) {
            const int* b0 = tree + static_cast<size_t>(cx[a]) * stride_;
            for (int b = 0; b < ny; ++b) s0 += b0[cy[b]];
        }
        return (s0 + s1) + (s2 + s3);
    }

private:
    int M_ = 0;
    int stride_ = 0;
    std::vector<int> tree_;
    std::vector<std::array<int, 13>> qchain_;  // <= log2(321)+1 entries
    std::vector<std::array<int, 13>> uchain_;
    std::vector<int> qlen_;
    std::vector<int> ulen_;
};

// Fast solver: each live rectangle lives in the difference Fenwick tree.  A
// replacement removes exactly the footprint that was added, so nothing stale
// can survive - not even for a new rectangle crossing the grid edge or a
// negative old contribution.
inline Out solve_fast(const Work& w) {
    Fenwick2D tree;
    tree.init(w.side);
    const int side = w.side;

    auto clipped_add = [&](const Rect& r, int sign) {
        const int x1 = r.x < 0 ? 0 : r.x;
        const int y1 = r.y < 0 ? 0 : r.y;
        const int x2 = r.X > side ? side : r.X;
        const int y2 = r.Y > side ? side : r.Y;
        tree.rect_add(x1, y1, x2, y2, sign * r.value);
    };

    std::vector<Rect> live(w.slots, Rect{0, 0, 0, 0, 0});
    Out out;
    out.reserve(static_cast<size_t>(w.rounds.size()) * w.points_per_round);
    for (const Round& r : w.rounds) {
        clipped_add(live[r.slot], -1);
        live[r.slot] = r.rect;
        clipped_add(r.rect, +1);
        for (const auto& p : r.at)
            out.push_back(static_cast<u64>(static_cast<i64>(tree.query(p.first, p.second))));
    }
    return out;
}

inline u64 fingerprint(const Out& values) {
    u64 fp = 0x1f123bb5ULL;
    for (const auto v : values)
        fp ^= v + 0x9e3779b97f4a7c15ULL + (fp << 6) + (fp >> 2);
    return fp;
}

}  // namespace n01fast

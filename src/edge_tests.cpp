#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <random>
#include <vector>

#include "solver.h"

using VI = std::vector<int>;
using Out = std::vector<u64>;

// Direct transcription of the reference per-start walk, used as ground truth.
static Out brute_force(const VI& next) {
    const int n = static_cast<int>(next.size());
    Out out;
    out.reserve(2 * static_cast<size_t>(n));
    VI marks(n, -1), depth(n, 0);
    for (int s = 0; s < n; ++s) {
        int x = s, len = 0;
        while (x >= 0 && marks[x] != s) {
            marks[x] = s;
            depth[x] = len++;
            x = next[x];
        }
        out.push_back(x < 0 ? static_cast<u64>(len) : static_cast<u64>(depth[x]));
        out.push_back(x < 0 ? 0ULL : static_cast<u64>(len - depth[x]));
    }
    return out;
}

static int failures = 0;

static void check(const VI& next, const char* name) {
    const Out got = solve(next);
    const Out want = brute_force(next);
    if (got != want) {
        ++failures;
        std::cerr << "FAIL: " << name << " (n=" << next.size() << ")\n";
        for (size_t i = 0; i < got.size() && i < want.size(); ++i) {
            if (got[i] != want[i]) {
                std::cerr << "  index " << i << ": got " << got[i] << " want " << want[i]
                          << '\n';
                break;
            }
        }
    } else {
        std::cout << "ok: " << name << " (n=" << next.size() << ")\n";
    }
}

static void check_expect(const VI& next, int s, u64 want_noncyc, u64 want_cycle,
                         const char* name) {
    const Out got = solve(next);
    const size_t b = 2 * static_cast<size_t>(s);
    if (got[b] != want_noncyc || got[b + 1] != want_cycle) {
        ++failures;
        std::cerr << "FAIL: " << name << " node " << s << ": got (" << got[b] << ','
                  << got[b + 1] << ") want (" << want_noncyc << ',' << want_cycle << ")\n";
    } else {
        std::cout << "ok: " << name << " node " << s << " -> (" << want_noncyc << ','
                  << want_cycle << ")\n";
    }
}

int main() {
    // n = 1, direct exit: one step counts, cycle length zero.
    check({-1}, "single exit");

    // n = 1, self loop: zero non-cyclic steps, cycle length one.
    check({0}, "single self loop");

    // Two-node mutual cycle.
    check({1, 0}, "two-node cycle");

    // Chain 0->1->2->exit.
    check({1, 2, -1}, "chain to exit");

    // Tail feeding a self loop: 0->1->2, 2->2.
    check({1, 2, 2}, "tail into self loop");

    // Long tail into a 4-cycle: 0..5 chain, 6->7->8->9->6.
    check({1, 2, 3, 4, 5, 6, 7, 8, 9, 6}, "long tail into 4-cycle");

    // All self loops.
    {
        VI next(50);
        for (int i = 0; i < 50; ++i) next[i] = i;
        check(next, "all self loops");
    }

    // Disjoint cycles: pairs (0,1),(2,3),...
    {
        VI next(20);
        for (int i = 0; i < 20; i += 2) {
            next[i] = i + 1;
            next[i + 1] = i;
        }
        check(next, "disjoint 2-cycles");
    }

    // Large functional graph with long chains, random successors >= own
    // index so structure stays acyclic apart from forced cycles/exits.
    {
        std::mt19937 rng(42);
        const int n = 5000;
        VI next(n);
        for (int i = 0; i < n; ++i) {
            if (i % 97 == 0) next[i] = -1;
            else if (i % 251 == 0) next[i] = i;
            else if (i == n - 1) next[i] = i;
            else next[i] = i + 1 + static_cast<int>(rng() % (n - i - 1));
        }
        check(next, "large random monotone graph");
    }

    // Random fuzz against the brute-force semantics.
    {
        std::mt19937 rng(12345);
        for (int t = 0; t < 200; ++t) {
            const int n = 1 + static_cast<int>(rng() % 200);
            VI next(n);
            for (int i = 0; i < n; ++i) {
                const int r = static_cast<int>(rng() % 10);
                if (r == 0) next[i] = -1;
                else next[i] = static_cast<int>(rng() % n);
            }
            check(next, "fuzz");
        }
    }

    // Full-scale structure (46k): a long chain merges into a cycle far away.
    {
        const int n = 46000;
        VI next(n);
        for (int i = 0; i < n - 4; ++i) next[i] = i + 1;
        // last four nodes form a cycle n-4 -> n-3 -> n-2 -> n-1 -> n-4,
        // and the chain tip n-5 joins at n-4.
        next[n - 4] = n - 3;
        next[n - 3] = n - 2;
        next[n - 2] = n - 1;
        next[n - 1] = n - 4;
        check_expect(next, 0, static_cast<u64>(n - 4), 4, "46k chain into cycle");
        check_expect(next, n - 5, 1, 4, "46k chain tip");
        check_expect(next, n - 4, 0, 4, "46k cycle member");
        // Also compare against brute force on the same shape at smaller size.
        VI small(460);
        for (int i = 0; i < 456; ++i) small[i] = i + 1;
        small[456] = 457;
        small[457] = 458;
        small[458] = 459;
        small[459] = 456;
        check(small, "scaled chain into cycle vs brute force");
    }

    // Full-scale all-self-loop stress (mirrors variant 2 nodes with i%433==0).
    {
        const int n = 46000;
        VI next(n);
        for (int i = 0; i < n; ++i) next[i] = (i % 433 == 0) ? i : i - 1 < 0 ? 0 : i - 1;
        // Exits inserted like the reference generator, plus one forced cycle.
        for (int i = 0; i < n; ++i) {
            if (i % 719 == 0) next[i] = -1;
        }
        check(next, "46k self loops with exits");
    }

    if (failures) {
        std::cerr << failures << " edge test(s) failed\n";
        return 1;
    }
    std::cout << "all edge tests passed\n";
    return 0;
}

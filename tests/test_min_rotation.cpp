// Correctness tests for fastrot::earliest_min_rotation.
//
// Every randomized/structured case is checked against the exact brute
// force rule used by the published N11.cpp reference (strictly-less
// update from best=0 -> earliest offset wins ties).

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <random>
#include <string>
#include <utility>
#include <vector>

#include "../src/min_rotation.h"

namespace {

int g_checks = 0;

void check_one(const std::string& s, const char* tag) {
    const int got = fastrot::earliest_min_rotation(s);
    const int want = fastrot::brute_earliest_min_rotation(s);
    ++g_checks;
    if (got != want) {
        std::fprintf(stderr,
                     "MISMATCH [%s] len=%zu got=%d want=%d\n  s=",
                     tag, s.size(), got, want);
        for (char c : s) {
            const unsigned char uc = static_cast<unsigned char>(c);
            if (uc >= 0x20 && uc < 0x7f) std::fputc(c, stderr);
            else std::fprintf(stderr, "\\x%02x", uc);
        }
        std::fputc('\n', stderr);
        std::exit(2);
    }
    // Independent tie rule: the returned rotation must equal the brute
    // minimum and no earlier offset may produce the same rotation.
    if (!s.empty()) {
        const int n = static_cast<int>(s.size());
        const std::string d = s + s;
        if (d.compare(static_cast<std::size_t>(got), n, d,
                      static_cast<std::size_t>(want), n) != 0) {
            std::fprintf(stderr, "INTERNAL: returned rotation differs\n");
            std::exit(3);
        }
        for (int t = 0; t < got; ++t) {
            if (d.compare(static_cast<std::size_t>(t), n, d,
                         static_cast<std::size_t>(got), n) == 0) {
                std::fprintf(stderr,
                             "TIE RULE VIOLATION: earlier offset %d equals "
                             "returned %d\n", t, got);
                std::exit(4);
            }
        }
    }
}

void check_fixed() {
    std::vector<std::pair<std::string, int>> cases;
    auto add = [&](std::string s, int want) {
        cases.emplace_back(std::move(s), want);
    };
    add("", 0);
    add("a", 0);
    add("z", 0);
    add("ab", 0);
    add("ba", 1);
    add("aa", 0);
    add("aaa", 0);
    add("aaaa", 0);
    add("abab", 0);
    add("baba", 1);
    add("ababab", 0);
    add("bababa", 1);
    add("abcabc", 0);
    add("cabcab", 1);
    add("cba", 2);
    add("abc", 0);
    add("cab", 1);
    add("abba", 3);
    add("baab", 1);
    add("aabbaabb", 0);
    add("baabbaab", 1);
    add("bbbbbbbbbbbb", 0);
    add("bbbbbbbba", 8);   // unique smallest byte 'a' sits at offset 8
    add("abbbbbbbb", 0);   // smallest byte 'a' sits at offset 0
    add("aaaaaaaaab", 0);  // long run of 'a' starts at 0
    add("dabc", 1);        // 'd' at 0, smallest run starts at 1
    add("edcba", 4);       // unique smallest 'a' at offset 4
    add(std::string(1300, 'a'), 0);  // fully uniform table: every tie -> 0
    add("d" + std::string(1299, 'a'), 1);
    add(std::string(1299, 'a') + "d", 0);
    {
        std::string ab;
        for (int k = 0; k < 650; ++k) ab += "ab";  // 1300 chars
        add(ab, 0);
    }
    {
        std::string ba;
        for (int k = 0; k < 650; ++k) ba += "ba";  // 1300 chars
        add(ba, 1);
    }
    // Sparse larger markers ('d','e') inside a long run of 'a'.
    {
        std::string s(1300, 'a');
        s[0] = 'd';
        s[650] = 'e';
        s[1299] = 'd';
        add(s, fastrot::brute_earliest_min_rotation(s));
    }
    {
        std::string s(1300, 'a');
        s[100] = 'd';
        s[200] = 'e';
        s[300] = 'd';
        s[1299] = 'e';
        add(s, fastrot::brute_earliest_min_rotation(s));
    }
    for (const auto& [s, want] : cases) {
        const int got = fastrot::earliest_min_rotation(s);
        const int oracle = fastrot::brute_earliest_min_rotation(s);
        ++g_checks;
        if (got != want || got != oracle) {
            std::fprintf(stderr,
                         "FIXED FAIL len=%zu got=%d want=%d oracle=%d\n",
                         s.size(), got, want, oracle);
            std::exit(5);
        }
    }
}

void check_random(std::mt19937& rng, int rounds) {
    std::uniform_int_distribution<int> len_dist(0, 64);
    for (int r = 0; r < rounds; ++r) {
        const int len = len_dist(rng);
        std::string s(static_cast<std::size_t>(len), 'a');
        const int mode = r % 4;
        if (mode == 0) {
            // Small alphabet over ASCII letters: forces many ties.
            std::uniform_int_distribution<int> alpha(1, 3);
            const int a = alpha(rng);
            for (char& c : s) c = static_cast<char>('a' + rng() % a);
        } else if (mode == 1) {
            // Alphabet a..e, matching the task's marker vocabulary.
            for (char& c : s) c = static_cast<char>('a' + rng() % 5);
        } else if (mode == 2) {
            // Arbitrary bytes incl. high values (unsigned ordering).
            for (char& c : s)
                c = static_cast<char>(static_cast<unsigned>(rng() % 256));
        } else {
            // Sparse markers inside long runs of one value.
            const char base = static_cast<char>('a' + rng() % 3);
            s.assign(static_cast<std::size_t>(len), base);
            const int marks = rng() % (len + 1);
            for (int m = 0; m < marks && len > 0; ++m) {
                s[rng() % static_cast<unsigned>(len)] =
                    static_cast<char>('d' + rng() % 2);
            }
        }
        check_one(s, "random");
    }
}

void check_structured(std::mt19937& rng) {
    for (int pat_len = 1; pat_len <= 10; ++pat_len) {
        for (int alpha = 1; alpha <= 3; ++alpha) {
            std::string pat(static_cast<std::size_t>(pat_len), 'a');
            for (char& c : pat)
                c = static_cast<char>('a' + rng() % alpha);
            for (int rep = 1; rep <= 24; ++rep) {
                std::string s;
                s.reserve(static_cast<std::size_t>(pat_len * rep));
                for (int k = 0; k < rep; ++k) s += pat;
                // Occasionally truncate to a non-multiple length.
                if (rng() % 3 == 0 && !s.empty())
                    s.resize(static_cast<std::size_t>(1 + rng() % s.size()));
                // Occasionally mutate a few positions.
                const int muts = rng() % 4;
                for (int m = 0; m < muts && !s.empty(); ++m)
                    s[rng() % static_cast<unsigned>(s.size())] =
                        static_cast<char>('a' + rng() % (alpha + 2));
                check_one(s, "structured");
            }
        }
    }
}

// Replicate N11.cpp's dataset generator and check every full-size row
// against the brute oracle.
// Exhaustively enumerate every string of length 1..max_len over an
// alphabet of size alpha.  This covers every possible periodic/tie
// structure at these lengths, not just random samples.
void check_exhaustive(int alpha, int max_len) {
    for (int len = 1; len <= max_len; ++len) {
        const long long total = [&] {
            long long t = 1;
            for (int k = 0; k < len; ++k) t *= alpha;
            return t;
        }();
        for (long long code = 0; code < total; ++code) {
            std::string s(static_cast<std::size_t>(len), 'a');
            long long x = code;
            for (int pos = len - 1; pos >= 0; --pos) {
                s[static_cast<std::size_t>(pos)] =
                    static_cast<char>('a' + x % alpha);
                x /= alpha;
            }
            check_one(s, "exhaustive");
        }
    }
}

void check_fullscale() {
    for (int kind : {0, 1, 2}) {
        for (unsigned seed : {17u, 1u, 42u, 20261212u}) {
            std::mt19937 g(seed);
            auto take = [&](int limit) { return static_cast<int>(g() % limit); };
            const int n = kind ? 500 : 10;
            const int w = kind ? 1300 : 25;
            for (int i = 0; i < n; ++i) {
                std::string line(static_cast<std::size_t>(w),
                                 static_cast<char>('a' + take(3)));
                if (i % 11 != 0) {
                    const int changes = kind == 2 ? 6 : 2;
                    for (int j = 0; j < changes; ++j)
                        line[take(w)] = static_cast<char>('d' + take(2));
                }
                check_one(line, "fullscale");
            }
        }
    }
}

}  // namespace

int main() {
    check_fixed();
    // All strings over tiny alphabets (exhaustive tie-structure coverage).
    check_exhaustive(2, 16);  // 131070 strings
    check_exhaustive(3, 10);  //  88572 strings
    check_exhaustive(4, 8);   //  87380 strings
    std::mt19937 rng(0x5EED1234u);
    check_structured(rng);
    check_random(rng, 200000);
    check_fullscale();
    std::printf("TEST_OK checks=%d (fixed + exhaustive 307022 + structured "
                "+ 200000 random + fullscale)\n",
                g_checks);
    return 0;
}

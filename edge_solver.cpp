// Stdin-driven solver used only by verify.py for edge-case checking.
// It shares the exact lookup code (seg_lookup.hpp) with solution.cpp.
//
// Input tokens (whitespace separated):
//   n
//   len[0] value[0]
//   ...
//   len[n-1] value[n-1]
//   q
//   x[0] ... x[q-1]
// Output: one answer per query on its own line (signed, 1001 when out of range).
#include <cstddef>
#include <iostream>
#include <vector>

#include "seg_lookup.hpp"

int main() {
    std::ios::sync_with_stdio(false);
    std::cin.tie(nullptr);

    std::size_t n = 0;
    if (!(std::cin >> n)) return 1;

    std::vector<segl::i64> len(n), value(n);
    for (std::size_t i = 0; i < n; ++i) {
        if (!(std::cin >> len[i] >> value[i])) return 1;
    }

    std::size_t q = 0;
    if (!(std::cin >> q)) return 1;

    segl::Lookup lookup;
    lookup.build(len.data(), value.data(), n);

    for (std::size_t i = 0; i < q; ++i) {
        segl::i64 x = 0;
        if (!(std::cin >> x)) return 1;
        std::cout << lookup.find(x) << '\n';
    }
    return 0;
}

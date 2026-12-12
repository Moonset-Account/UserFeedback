// Dumps *all* readings produced by the optimized solver in common.hpp.
#include <cstdio>
#include <cstdlib>

#include "../common.hpp"

int main(int argc, char** argv) {
    const int kind = argc > 1 ? std::atoi(argv[1]) : 1;
    const unsigned seed = argc > 2 ? std::strtoul(argv[2], nullptr, 10) : 17;
    const n01fast::Work work = n01fast::make_work(kind, seed);
    const n01fast::Out values = n01fast::solve_fast(work);
    std::printf("%zu\n", values.size());
    for (std::size_t i = 0; i < values.size(); ++i)
        std::printf("%lld\n", static_cast<long long>(static_cast<n01fast::i64>(values[i])));
    return 0;
}

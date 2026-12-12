// Dumps *all* readings produced by the published reference N01.cpp.
// N01.cpp is included verbatim (its main renamed) so this tool observes exactly
// the reference implementation, not a re-implementation of it.
#define main n01_reference_main
#include "../N01.cpp"
#undef main

#include <cstdio>
#include <cstdlib>
#include <cstdint>

int main(int argc, char** argv) {
    const int kind = argc > 1 ? std::atoi(argv[1]) : 1;
    const unsigned seed = argc > 2 ? std::strtoul(argv[2], nullptr, 10) : 17;
    const auto work = make_work(kind, seed);
    const Out values = work(false);
    std::printf("%zu\n", values.size());
    for (std::size_t i = 0; i < values.size(); ++i)
        std::printf("%lld\n", static_cast<long long>(static_cast<i64>(values[i])));
    return 0;
}

// Generates the exact bit packets produced by the reference N29.cpp.
//
// usage: generator <kind> <seed> <output>
//   kind 0 -> 90 symbols, v in [0,10]
//   kind 1 -> 2,500,000 symbols, v in [0,10]  (mixed long and 1-bit codes)
//   kind 2 -> 2,500,000 symbols, v in [0,9]
//
// output layout (little endian):
//   uint64_t bits; uint8_t packet[ceil(bits/8)];
// Padding bits of the last byte are zero and excluded by `bits`.

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <random>
#include <vector>

int main(int argc, char** argv) {
    if (argc != 4) {
        std::fprintf(stderr, "usage: generator <kind> <seed> <output>\n");
        return 2;
    }
    const int kind = std::atoi(argv[1]);
    const unsigned seed = static_cast<unsigned>(std::strtoul(argv[2], nullptr, 10));
    const int n = kind ? 2500000 : 90;

    std::mt19937 rng(seed);
    std::vector<uint8_t> packet;
    uint64_t word = 0;
    int length = 0;
    uint64_t bits = 0;
    for (int i = 0; i < n; ++i) {
        const int v = static_cast<int>(rng() % (kind == 2 ? 10u : 11u));
        for (int j = 0; j <= v; ++j) {
            word = (word << 1) | (j == v);
            ++length;
            ++bits;
            if (length == 8) {
                packet.push_back(static_cast<uint8_t>(word));
                word = 0;
                length = 0;
            }
        }
    }
    if (length) packet.push_back(static_cast<uint8_t>(word << (8 - length)));

    FILE* f = std::fopen(argv[3], "wb");
    if (!f) { std::fprintf(stderr, "cannot open %s\n", argv[3]); return 2; }
    uint8_t hdr[8];
    for (int i = 0; i < 8; ++i) hdr[i] = static_cast<uint8_t>(bits >> (8 * i));
    std::fwrite(hdr, 1, 8, f);
    std::fwrite(packet.data(), 1, packet.size(), f);
    std::fclose(f);
    return 0;
}

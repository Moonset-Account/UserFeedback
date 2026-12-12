// Fast decoder for unary-coded bit streams.
//
// Stream format (packed, MSB-first inside every byte):
//   - Each symbol is a run of zero bits followed by a one bit; the symbol
//     value is the number of zeros before the one.
//   - The final byte may contain padding bits which are NOT part of the
//     stream; the number of valid bits is given separately.
//
// Input file layout (little endian):
//   uint64_t bits      - number of valid bits in the stream
//   uint8_t  packet[]  - ceil(bits/8) packed bytes (padding bits = 0)
//
// Output: one uint64_t little-endian value per decoded symbol, in order.

#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <string>
#include <vector>

namespace {

uint64_t load_le64(const uint8_t* p) {
    uint64_t v = 0;
    for (int i = 0; i < 8; ++i) v |= uint64_t(p[i]) << (8 * i);
    return v;
}

void put_le64(FILE* f, uint64_t v) {
    uint8_t b[8];
    for (int i = 0; i < 8; ++i) b[i] = uint8_t(v >> (8 * i));
    std::fwrite(b, 1, 8, f);
}

// Decode `bits` valid bits from `data` (at least ceil(bits/8) readable bytes)
// and append the run lengths of the 1-bits, in stream order.
//
// Stream bytes are packed MSB-first. A little-endian 64-bit load of 8 stream
// bytes leaves the first stream byte in the low byte. Byte-swapping moves it
// to the high byte, so stream bit 0 lands in bit 63 and __builtin_clzll()
// reads each 1-bit's offset inside the window in stream order. Consuming a
// 1-bit via a left shift brings the next stream bit back to the most
// significant position. Shift amounts are always below 64 (the lz==63 case
// is handled explicitly), so there is no undefined behavior.
//
// `zeros` accumulates the zero run across window boundaries: a fully empty
// window adds 64, and within a window clz measures only the local gap.
void decode_packet(const uint8_t* data, uint64_t bits, std::vector<uint64_t>& out) {
    uint64_t zeros = 0;  // zero bits accumulated since the previous 1-bit

    const uint64_t full_words = bits >> 6;
    const uint64_t rem_bits   = bits & 63;

    for (uint64_t w = 0; w < full_words; ++w) {
        uint64_t x = __builtin_bswap64(load_le64(data + (w << 3)));
        if (x == 0) {
            zeros += 64;
            continue;
        }
        int consumed = 0;  // stream bits of this window already processed
        while (x != 0) {
            const int lz = __builtin_clzll(x);
            out.push_back(zeros + static_cast<uint64_t>(lz));
            zeros = 0;
            consumed += lz + 1;
            if (lz == 63) {
                x = 0;  // sole set bit at bit 0; avoid shifting by 64
            } else {
                x <<= (lz + 1);
            }
        }
        // Remaining bits of the window are all zeros and continue the run
        // that the next window (or the tail) may eventually terminate.
        zeros += static_cast<uint64_t>(64 - consumed);
    }

    if (rem_bits != 0) {
        // Load tail bytes at little-endian byte positions into a zeroed
        // 64-bit word, then byte-swap: the first tail byte reaches the high
        // byte and stream bit 0 reaches bit 63, identical to the full-word
        // window. Padding bits occupy the lowest positions and are zero, so
        // the lz >= rem_bits guard stops them from terminating a symbol.
        uint64_t raw = 0;
        const uint8_t* tail = data + (full_words << 3);
        const uint64_t tail_bytes = (rem_bits + 7) >> 3;
        for (uint64_t i = 0; i < tail_bytes; ++i) {
            raw |= uint64_t(tail[i]) << (8 * i);
        }
        uint64_t x = __builtin_bswap64(raw);
        uint64_t consumed = 0;  // valid tail bits already handled
        while (x != 0) {
            const int lz = __builtin_clzll(x);
            if (consumed + static_cast<uint64_t>(lz) >= rem_bits) break;
            out.push_back(zeros + static_cast<uint64_t>(lz));
            zeros = 0;
            consumed += static_cast<uint64_t>(lz) + 1;
            if (lz == 63) {
                x = 0;
            } else {
                x <<= (lz + 1);
            }
        }
    }
    // Trailing zeros without a terminating 1-bit form no symbol and are
    // discarded (same semantics as the reference bit-at-a-time loop).
}

int read_file(const char* path, std::vector<uint8_t>& buf) {
    FILE* f = std::fopen(path, "rb");
    if (!f) return -1;
    if (std::fseek(f, 0, SEEK_END) != 0) { std::fclose(f); return -1; }
    long sz = std::ftell(f);
    if (sz < 0) { std::fclose(f); return -1; }
    std::rewind(f);
    buf.resize(static_cast<size_t>(sz));
    size_t got = std::fread(buf.data(), 1, buf.size(), f);
    std::fclose(f);
    buf.resize(got);
    return 0;
}

uint64_t hash_mix(const std::vector<uint64_t>& v) {
    uint64_t h = 0x1f123bb5ULL;
    for (uint64_t x : v) {
        h ^= x + 0x9e3779b97f4a7c15ULL + (h << 6) + (h >> 2);
    }
    return h;
}

void usage() {
    std::fprintf(stderr,
        "usage:\n"
        "  decoder decode <input> <output>   decode stream to u64le values\n"
        "  decoder bench  <input> [repeats]  timed decode, prints stats\n");
}

}  // namespace

int main(int argc, char** argv) {
    if (argc < 3) { usage(); return 2; }
    const std::string mode = argv[1];
    const char* in_path = argv[2];

    std::vector<uint8_t> buf;
    if (read_file(in_path, buf) != 0) {
        std::fprintf(stderr, "cannot read %s\n", in_path);
        return 2;
    }
    if (buf.size() < 8) {
        std::fprintf(stderr, "input too short\n");
        return 2;
    }
    const uint64_t bits = load_le64(buf.data());
    const uint8_t* packet = buf.data() + 8;
    if (buf.size() - 8 < (bits + 7) / 8) {
        std::fprintf(stderr, "truncated packet for %llu bits\n",
                     static_cast<unsigned long long>(bits));
        return 2;
    }

    if (mode == "decode") {
        if (argc < 4) { usage(); return 2; }
        std::vector<uint64_t> out;
        if (bits > 0) out.reserve(static_cast<size_t>(bits / 2 + 16));
        decode_packet(packet, bits, out);
        FILE* f = std::fopen(argv[3], "wb");
        if (!f) { std::fprintf(stderr, "cannot open output\n"); return 2; }
        for (uint64_t v : out) put_le64(f, v);
        std::fclose(f);
        std::fprintf(stderr, "symbols=%llu fingerprint=%llu\n",
                     static_cast<unsigned long long>(out.size()),
                     static_cast<unsigned long long>(hash_mix(out)));
        return 0;
    }

    if (mode == "bench") {
        int repeats = argc > 3 ? std::atoi(argv[3]) : 9;
        if (repeats < 1) repeats = 1;
        uint64_t check_count = 0;
        uint64_t check_hash = 0;
        double best_ms = 1e300;
        for (int i = 0; i < repeats; ++i) {
            // Re-read the input every iteration so file I/O and preparation
            // are included in the measured time.
            std::vector<uint8_t> local;
            if (read_file(in_path, local) != 0) {
                std::fprintf(stderr, "cannot read %s\n", in_path);
                return 2;
            }
            const uint64_t b = load_le64(local.data());

            std::vector<uint64_t> out;
            if (b > 0) out.reserve(static_cast<size_t>(b / 2 + 16));

            const auto t0 = std::chrono::steady_clock::now();
            decode_packet(local.data() + 8, b, out);
            const auto t1 = std::chrono::steady_clock::now();
            double ms = std::chrono::duration<double, std::milli>(t1 - t0).count();
            if (ms < best_ms) best_ms = ms;

            const uint64_t h = hash_mix(out);
            if (i == 0) {
                check_count = out.size();
                check_hash = h;
            } else if (h != check_hash || out.size() != check_count) {
                std::fprintf(stderr, "non-deterministic results\n");
                return 41;
            }
        }
        std::printf("symbols=%llu fingerprint=%llu best_ms=%.4f repeats=%d\n",
                    static_cast<unsigned long long>(check_count),
                    static_cast<unsigned long long>(check_hash),
                    best_ms, repeats);
        return 0;
    }

    usage();
    return 2;
}

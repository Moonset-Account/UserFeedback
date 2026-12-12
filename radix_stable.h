// Stable LSD radix sort for quantized records.
//
// A record is (int32_t score, uint32_t id).  The result encoding is
//   (uint64_t(uint32_t(score)) << 32) | id
// exactly as the reference material emits it.  The order is *stable* on the
// score: records with equal score keep their arrival order, and the id rides
// along untouched in the low 32 bits, so every score stays paired with the
// input row it came from.
//
// Each record is packed into one 64-bit word
//   (uint32_t(score) ^ 0x80000000) << 32 | id
// so an unsigned comparison of the high 32 bits is the signed comparison of the
// score (the sign bit is flipped, which maps signed order onto unsigned order).
// Two stable 16-bit LSD passes over that high word sort by score; the low word
// is never inspected, so ties keep their input order for free.  XOR-ing the sign
// mask back in during the last pass yields the reference encoding.
//
// The huge pile-up on a few negative scores (and the small negative band in
// variant 2) is exactly the case radix handles best: the digit histograms absorb
// skew natively, so dense value clusters cost no more than sparse ones.
#pragma once

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <utility>
#include <vector>

namespace radix {

using u64 = std::uint64_t;
using u32 = std::uint32_t;
using i32 = std::int32_t;

// Bit 63 of a packed word: turns the biased-score high word back into the
// reference encoding (uint32_t(score)) while leaving the id bits untouched.
inline constexpr u64 kSignBias = u64(0x80000000u) << 32;

// Below this size, clearing the 64K-entry digit histograms costs more than a
// comparison sort; the ordering produced is identical either way.
inline constexpr std::size_t kSmallThreshold = 4096;

// Reusable scratch storage, so repeated timed runs do not pay for allocation of
// the transient buffers.  The result vector belongs to the caller.
struct Scratch {
    std::vector<u64> buf0;   // packed words / second-pass output
    std::vector<u32> hist0;  // digit counts for the low 16 bits of the score
    std::vector<u32> hist1;  // digit counts for the high 16 bits of the score

    void ensure(std::size_t n) {
        if (buf0.size() < n) buf0.resize(n);
        if (hist0.size() < 65536) { hist0.resize(65536); hist1.resize(65536); }
    }
};

// Turn digit counts into exclusive prefix sums (stable scatter offsets).
inline void counts_to_offsets(u32* hist) {
    u32 sum = 0;
    for (int d = 0; d < 65536; ++d) {
        const u32 c = hist[d];
        hist[d] = sum;
        sum += c;
    }
}

// Write the reference-encoded result for `in` into out[0..n).  `out` must
// already hold at least n elements.
inline void sort_records_into(const std::pair<i32, u32>* in, std::size_t n, u64* out,
                              Scratch& s) {
    if (n == 0) return;

    if (n < kSmallThreshold) {
        // Few records: a stable score sort is faster than clearing two 64K
        // histograms, and it preserves arrival order for equal scores the same
        // way the radix passes do.
        std::vector<std::pair<i32, u32>> rows(in, in + n);
        std::stable_sort(rows.begin(), rows.end(),
                         [](const auto& x, const auto& y) { return x.first < y.first; });
        for (std::size_t i = 0; i < n; ++i)
            out[i] = (u64(u32(rows[i].first)) << 32) | rows[i].second;
        return;
    }

    s.ensure(n);
    u64* a = s.buf0.data();
    u32* h0 = s.hist0.data();   // low 16 bits of the biased score
    u32* h1 = s.hist1.data();   // high 16 bits of the biased score

    // ---- pack and tally both score digits in a single read pass ------------
    std::memset(h0, 0, std::size_t(65536) * sizeof(u32));
    std::memset(h1, 0, std::size_t(65536) * sizeof(u32));
    for (std::size_t i = 0; i < n; ++i) {
        const u64 v = (u64(u32(in[i].first) ^ 0x80000000u) << 32) | in[i].second;
        a[i] = v;
        ++h0[(v >> 32) & 0xFFFFu];
        ++h1[(v >> 48) & 0xFFFFu];
    }

    // ---- pass 1: stable scatter by the low 16 bits into `out` -------------
    counts_to_offsets(h0);
    for (std::size_t i = 0; i < n; ++i) {
        const u64 v = a[i];
        out[h0[(v >> 32) & 0xFFFFu]++] = v;
    }

    // ---- pass 2: stable scatter by the high 16 bits into `a`, encoding -----
    counts_to_offsets(h1);
    for (std::size_t i = 0; i < n; ++i) {
        const u64 v = out[i];
        a[h1[(v >> 48) & 0xFFFFu]++] = v ^ kSignBias;
    }
    std::memcpy(out, a, n * sizeof(u64));
}

// Convenience wrapper: resize `out` to in.size() and fill it.
inline void sort_records(const std::vector<std::pair<i32, u32>>& in,
                         std::vector<u64>& out, Scratch& s) {
    out.resize(in.size());
    sort_records_into(in.data(), in.size(), out.data(), s);
}

}  // namespace radix

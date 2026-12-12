// Dev-only microbenchmark: compare rotation solver variants on the
// exact N11 dataset shapes. Not part of the verified deliverable.
#include <chrono>
#include <cstdint>
#include <iostream>
#include <random>
#include <string>
#include <vector>

#include "../src/min_rotation.h"

using Clock = std::chrono::steady_clock;

static std::vector<std::string> make_rows(int kind, unsigned seed) {
    std::mt19937 g(seed);
    auto take = [&](int limit) { return static_cast<int>(g() % limit); };
    const int n = kind ? 500 : 10, w = kind ? 1300 : 25;
    std::vector<std::string> rows;
    for (int i = 0; i < n; ++i) {
        std::string line(w, 'a' + take(3));
        if (i % 11 != 0) {
            const int changes = kind == 2 ? 6 : 2;
            for (int j = 0; j < changes; ++j) line[take(w)] = 'd' + take(2);
        }
        rows.push_back(line);
    }
    return rows;
}

// Variant A: current header function (two-pointer modulo + KMP).
static int var_current(const std::string& s) {
    return fastrot::earliest_min_rotation(s);
}

// Variant B: classic two-pointer, modulo indexing, return min(i,j).
static int var_tp_mod(const std::string& s) {
    const int n = (int)s.size();
    if (n <= 1) return 0;
    int i = 0, j = 1, k = 0;
    while (i < n && j < n && k < n) {
        unsigned char a = (unsigned char)s[(i + k) % n];
        unsigned char b = (unsigned char)s[(j + k) % n];
        if (a == b) ++k;
        else if (a > b) { i = i + k + 1; if (i == j) ++i; k = 0; }
        else { j = j + k + 1; if (i == j) ++j; k = 0; }
    }
    if (i >= n) return j;
    if (j >= n) return i;
    return std::min(i, j);
}

// Variant C: two-pointer on doubled string, no modulo, return min.
static int var_tp_dbl(const std::string& s) {
    const int n = (int)s.size();
    if (n <= 1) return 0;
    const std::string d = s + s;
    int i = 0, j = 1, k = 0;
    while (i < n && j < n && k < n) {
        unsigned char a = (unsigned char)d[i + k];
        unsigned char b = (unsigned char)d[j + k];
        if (a == b) ++k;
        else if (a > b) { i = i + k + 1; if (i == j) ++i; k = 0; }
        else { j = j + k + 1; if (i == j) ++j; k = 0; }
    }
    if (i >= n) return j;
    if (j >= n) return i;
    return std::min(i, j);
}

// Variant D: Booth on doubled string + KMP earliest tie (no modulo).
static int var_booth_kmp(const std::string& s) {
    const int n = (int)s.size();
    if (n <= 1) return 0;
    std::string d = s + s;
    std::vector<int> f(2 * n, -1);
    int k = 0;
    for (int j = 1; j < 2 * n; ++j) {
        int i = f[j - k - 1];
        while (i != -1 && d[j] != d[k + i + 1]) {
            if (d[j] < d[k + i + 1]) k = j - i - 1;
            i = f[i];
        }
        if (i == -1 && d[j] != d[k + i + 1]) {
            if (d[j] < d[k]) k = j;
            f[j - k] = -1;
        } else {
            f[j - k] = i + 1;
        }
    }
    int p = (k < n ? k : k - n);
    // KMP first occurrence of rotation p in d.
    std::string pat = d.substr(p, n);
    std::vector<int> pi(n, 0);
    for (int q = 1; q < n; ++q) {
        int b = pi[q - 1];
        while (b > 0 && pat[q] != pat[b]) b = pi[b - 1];
        if (pat[q] == pat[b]) ++b;
        pi[q] = b;
    }
    int m = 0;
    for (int pos = 0; pos < 2 * n; ++pos) {
        while (m > 0 && d[pos] != pat[m]) m = pi[m - 1];
        if (d[pos] == pat[m]) ++m;
        if (m == n) {
            int st = pos - n + 1;
            if (st < n) return st;
            m = pi[m - 1];
        }
    }
    return p;
}

template <class F>
static double time_batch(const std::vector<std::string>& rows, F fn, int iters,
                         std::vector<int>* sink) {
    volatile int acc = 0;
    auto t0 = Clock::now();
    for (int it = 0; it < iters; ++it)
        for (const auto& r : rows) acc += fn(r);
    auto t1 = Clock::now();
    if (sink) sink->push_back(static_cast<int>(acc));
    return std::chrono::duration<double, std::milli>(t1 - t0).count() / iters;
}

int main() {
    for (int kind : {1, 2}) {
        auto rows = make_rows(kind, 17);
        std::vector<int> sink;
        // Correctness cross-check of variants vs oracle on this dataset.
        int mism = 0;
        for (const auto& r : rows) {
            int w = fastrot::brute_earliest_min_rotation(r);
            if (var_current(r) != w || var_tp_mod(r) != w ||
                var_tp_dbl(r) != w || var_booth_kmp(r) != w) {
                ++mism;
                std::cout << "MISMATCH row len=" << r.size()
                          << " oracle=" << w
                          << " cur=" << var_current(r)
                          << " tpm=" << var_tp_mod(r)
                          << " tpd=" << var_tp_dbl(r)
                          << " bk=" << var_booth_kmp(r) << "\n";
            }
        }
        std::cout << "kind=" << kind << " rows=" << rows.size()
                  << " mismatches=" << mism << "\n";
        const int iters = 20;
        std::cout << "  current      : " << time_batch(rows, var_current, iters, &sink) << " ms/batch\n";
        std::cout << "  tp_modulo    : " << time_batch(rows, var_tp_mod, iters, &sink) << " ms/batch\n";
        std::cout << "  tp_doubled   : " << time_batch(rows, var_tp_dbl, iters, &sink) << " ms/batch\n";
        std::cout << "  booth_kmp    : " << time_batch(rows, var_booth_kmp, iters, &sink) << " ms/batch\n";
        std::cout << "  brute_oracle : " << time_batch(rows, fastrot::brute_earliest_min_rotation, iters, &sink) << " ms/batch\n";
        std::cout << "  sink=" << sink.size() << "\n";
    }
    return 0;
}

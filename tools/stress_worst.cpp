// Dev-only adversarial full-batch stress: 500 tables x 1300 chars with
// tie-heavy / long-run shapes called out in the task statement.
#include <chrono>
#include <iostream>
#include <string>
#include <vector>

#include "../src/min_rotation.h"

using Clock = std::chrono::steady_clock;

static double batch_ms(const std::vector<std::string>& rows, int iters) {
    volatile int acc = 0;
    auto t0 = Clock::now();
    for (int it = 0; it < iters; ++it)
        for (const auto& r : rows) acc += fastrot::earliest_min_rotation(r);
    auto t1 = Clock::now();
    (void)acc;
    return std::chrono::duration<double, std::milli>(t1 - t0).count() / iters;
}

int main() {
    const int N = 500, W = 1300;
    struct Shape { const char* name; std::vector<std::string> rows; };
    std::vector<Shape> shapes;

    {
        std::vector<std::string> rows(N, std::string(W, 'a'));  // all identical
        shapes.push_back({"all-equal 'a'", std::move(rows)});
    }
    {
        std::string ab, ba;
        for (int k = 0; k < W / 2; ++k) { ab += "ab"; ba += "ba"; }
        std::vector<std::string> rows;
        for (int i = 0; i < N; ++i) rows.push_back(i % 2 ? ba : ab);
        shapes.push_back({"periodic ab/ba (dense ties)", std::move(rows)});
    }
    {
        std::vector<std::string> rows;
        for (int i = 0; i < N; ++i) {
            std::string s(W, static_cast<char>('a' + i % 3));
            s[0] = static_cast<char>('d' + i % 2);
            s[650] = static_cast<char>('e' + i % 2);
            s[W - 1] = 'd';
            rows.push_back(s);
        }
        shapes.push_back({"long runs + 3 sparse markers", std::move(rows)});
    }
    {
        std::vector<std::string> rows;
        for (int i = 0; i < N; ++i) {
            std::string s(W, 'a');
            for (int p = 0; p < W; p += 37) s[p] = static_cast<char>('b' + (p % 3));
            rows.push_back(s);
        }
        shapes.push_back({"regular markers every 37", std::move(rows)});
    }

    for (auto& sh : shapes) {
        // Correctness against the brute oracle on every row of the batch.
        int bad = 0;
        for (const auto& r : sh.rows) {
            if (fastrot::earliest_min_rotation(r) !=
                fastrot::brute_earliest_min_rotation(r))
                ++bad;
        }
        double ms = batch_ms(sh.rows, 10);
        std::cout << sh.name << ": oracle_mismatches=" << bad
                  << " fast_batch=" << ms << " ms (limit ref/10 ~ 3.4-4.7 ms)\n";
    }
    return 0;
}

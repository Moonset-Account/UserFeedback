// solution.cpp — 与随题参考 N03.cpp 相同的出题/计时框架，
// 但请求处理改用并查集“后继空槽”结构：
//   find(x) 返回 >= x 的最小空槽编号（n 为“无”哨兵）。
//   占用槽 s 时将其并入 s+1：parent[s] = find(s+1)。
// 每次请求均摊近 O(1)，输出序列与参考实现逐值一致。
#include <algorithm>
#include <array>
#include <cassert>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <deque>
#include <iostream>
#include <limits>
#include <map>
#include <numeric>
#include <queue>
#include <random>
#include <set>
#include <string>
#include <tuple>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

using i64 = int64_t;
using u64 = uint64_t;
using VI = std::vector<int>;
using VL = std::vector<i64>;
using Out = std::vector<u64>;

struct Input {
    std::mt19937 g;
    explicit Input(unsigned seed) : g(seed) {}
    int take(int limit) { return static_cast<int>(g() % limit); }
};

template <class Test>
int bench(int argc, char** argv, Test test) {
    const int variant = argc > 1 ? std::atoi(argv[1]) : 0;
    const unsigned seed = argc > 2 ? std::strtoul(argv[2], nullptr, 10) : 17;
    const int repeats = argc > 3 ? std::atoi(argv[3]) : 3;
    const bool print_results = argc > 4 && (std::string(argv[4]) == "values" || std::string(argv[4]) == "all");
    const auto work = test(variant, seed);
    using Clock = std::chrono::steady_clock;
    std::vector<double> slow_ms, fast_ms;
    Out expected;
    for (int i = 0; i < repeats; ++i) {
        const auto start = Clock::now();
        auto result = work(false);
        const auto stop = Clock::now();
        slow_ms.push_back(std::chrono::duration<double, std::milli>(stop-start).count());
        if (i == 0) expected = std::move(result);
        else if (result != expected) return 41;
    }
    std::sort(slow_ms.begin(),slow_ms.end());
    std::sort(fast_ms.begin(),fast_ms.end());
    u64 fingerprint = 0x1f123bb5ULL;
    for (const auto value : expected) {
        fingerprint ^= value + 0x9e3779b97f4a7c15ULL + (fingerprint << 6) + (fingerprint >> 2);
    }
    std::cout << expected.size() << ' ' << fingerprint << ' ' << slow_ms[repeats/2];
    if (!fast_ms.empty()) std::cout << ' ' << fast_ms[repeats/2];
    std::cout << '\n';
    if (print_results) {
        for (std::size_t i = 0; i < (std::string(argv[4]) == "all" ? expected.size() : std::min<std::size_t>(expected.size(),12)); ++i)
            std::cout << static_cast<i64>(expected[i]) << ' ';
        std::cout << '\n';
    }
    return 0;
}
auto make_work(int kind,unsigned seed){
    Input rng(seed);
    const int n=kind?75000:50;
    std::vector<std::pair<int,int>> offers;
    for(int i=0;i<n+n/10;++i){
        const int first=(i%5==0)?rng.take(n):rng.take(std::max(1,n/20));
        offers.emplace_back(first,i%13==0?std::min(n,first+rng.take(23)):n);
    }
    if(kind==2)std::reverse(offers.begin(),offers.end());
    return [=](bool fast){
        Out out;
        out.reserve(offers.size());
        // 并查集后继结构：parent[x]==x 表示 x 空；否则指向下一候选。
        // 哨兵 n 表示“右侧没有空槽”。
        std::vector<int> parent(n+1);
        std::iota(parent.begin(),parent.end(),0);
        const auto find=[&](int x){
            int r=x;
            while(parent[r]!=r)r=parent[r];
            while(parent[x]!=r){const int p=parent[x];parent[x]=r;x=p;}
            return r;
        };
        for(auto [a,b]:offers){
            const int s=find(a);
            if(s<b){parent[s]=find(s+1);out.push_back(static_cast<u64>(s));}
            else out.push_back(static_cast<u64>(-1));
        }
        return out;
    };
}

int main(int argc,char** argv){return bench(argc,argv,make_work);}

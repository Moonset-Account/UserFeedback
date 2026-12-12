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
    const bool print_results = argc > 4 && std::string(argv[4]) == "values";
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
        for (std::size_t i = 0; i < std::min<std::size_t>(expected.size(),12); ++i)
            std::cout << static_cast<i64>(expected[i]) << ' ';
        std::cout << '\n';
    }
    return 0;
}

auto make_work(int kind,unsigned seed){
 Input rng(seed);const int n=kind?17000:40;
 struct Window{int a,b,g,id;};std::vector<Window> w;
 for(int i=0;i<n;++i){int a=rng.take(kind?3570:27),d=1+rng.take(91);w.push_back({a,a+d,i%4?int(rng.take(15))-6:0,i});}
 return [=](bool fast){
  const int mod=1000000007;
  auto sweep=[&](std::vector<Window> rows){
   std::sort(rows.begin(),rows.end(),[](auto a,auto b){return std::tie(a.b,a.id)<std::tie(b.b,b.id);});
   VI ends,score(n+1),ways(n+1,1);std::vector<std::pair<int,int>> prior(n);
   for(int i=0;i<n;++i){
    auto [a,b,g,id]=rows[i];int j=0;
    for(int k=0;k<i;++k)if(ends[k]<=a)j=k+1;
    prior[id]={score[j],ways[j]};int take=score[j]+g;
    score[i+1]=std::max(score[i],take);
    ways[i+1]=((score[i]==score[i+1]?ways[i]:0)+(take==score[i+1]?ways[j]:0))%mod;ends.push_back(b);
   }
   return prior;
  };
  auto f=sweep(w);auto mirrored=w;for(auto& z:mirrored){int a=z.a;z.a=-z.b;z.b=-a;}
  auto r=sweep(mirrored);Out out;
  for(auto z:w){out.push_back(f[z.id].first+z.g+r[z.id].first);out.push_back(i64(f[z.id].second)*r[z.id].second%mod);}return out;
 };
}

int main(int argc,char** argv){return bench(argc,argv,make_work);}

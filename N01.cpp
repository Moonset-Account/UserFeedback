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
 Input rng(seed);const int side=kind?320:16, rounds=kind?2400:32, slots=kind?640:12;
 struct Stamp{int x,y,X,Y,value;};struct Step{int slot;Stamp rect;std::vector<std::pair<int,int>> at;};
 std::vector<Step> steps;
 for(int i=0;i<rounds;++i){
  int x=rng.take(side+16)-8,y=rng.take(side+16)-8;
  Step s{rng.take(slots),{x,y,x+rng.take(side),y+rng.take(side),rng.take(81)-40},{}};
  for(int j=0;j<(kind?70:4);++j)s.at.emplace_back(rng.take(side),rng.take(side));steps.push_back(s);
 }
 return [=](bool fast){
  std::vector<Stamp> live(slots);Out out;
  for(const auto& s:steps){
   live[s.slot]=s.rect;
   for(auto [x,y]:s.at){
    int sum=0;for(auto r:live)if(r.x<=x&&x<r.X&&r.y<=y&&y<r.Y)sum+=r.value;
    out.push_back(sum);
   }
  }
  return out;
 };
}

int main(int argc,char** argv){return bench(argc,argv,make_work);}

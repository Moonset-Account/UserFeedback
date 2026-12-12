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
 Input rng(seed);const int side=kind?120:12,n=side*side,m=kind?96:8;
 VI toll(n),source(m),group(m);for(int& v:toll)v=rng.take(9)==0?-1:1+rng.take(4);
 for(int i=0;i<m;++i){source[i]=i%6==1?source[i-1]:rng.take(n);group[i]=rng.take(9);toll[source[i]]=1;}
 return [=](bool fast){
  using T=std::tuple<int,int,int>;using Pair=std::pair<int,int>;const Pair no{1000000000,-1};
  std::vector<std::array<Pair,2>> best(n,{no,no});
  auto neighbors=[&](int x,auto visit){for(int y:{x-1,x+1,x-side,x+side})if(y>=0&&y<n&&toll[y]>0&&(std::abs(y-x)!=1||y/side==x/side))visit(y);};
  auto offer=[&](int x,Pair z){
   auto &v=best[x];for(int i=0;i<2;++i)if(v[i].second>=0&&group[v[i].second]==group[z.second]){
    if(v[i]<=z)return false;v[i]=z;if(i&&v[1]<v[0])std::swap(v[0],v[1]);return true;
   }
   if(z>=v[1])return false;v[1]=z;if(v[1]<v[0])std::swap(v[0],v[1]);return true;
  };
  for(int i=0;i<m;++i){
   VI d(n,no.first);std::priority_queue<Pair,std::vector<Pair>,std::greater<Pair>> q;
   q.emplace(0,source[i]);d[source[i]]=0;
   while(!q.empty()){
    int v,x;std::tie(v,x)=q.top();q.pop();if(d[x]!=v)continue;
    neighbors(x,[&](int y){if(v+toll[y]<d[y]){d[y]=v+toll[y];q.emplace(d[y],y);}});
   }
   for(int x=0;x<n;++x)if(d[x]!=no.first)offer(x,{d[x],i});
  }
  Out out;for(auto v:best)for(auto [d,id]:v){out.push_back(id);out.push_back(id<0?-1:d);}return out;
 };
}

int main(int argc,char** argv){return bench(argc,argv,make_work);}

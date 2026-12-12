# 循环量化表 — 最小字典序旋转（含并列取最前偏移）

题目要求：对每张表（长度 `w` 的字节序列）求字典序最小的循环旋转起始偏移；
若多个旋转完全相同（周期表、全相同表），返回原表中最靠前的偏移量。
数据规模：一批 500 张表、每张 1300 位；大段同值中只有零星标记，
全表相同也属合法输入。所有偏移必须逐项精确，整批耗时不得超过同机随题
基准 `N11.cpp` 耗时的 1/10。

## 运行核验

```bash
/usr/local/bin/python3 verify.py
```

`verify.py` 只使用本机工作区与本机进程，仅依赖 Python 3 标准库和本机
C++ 编译器（`clang++` 或 `g++`，可用 `CXX` 覆盖）。它会：

1. 编译未改动的随题参考 `N11.cpp`（`build/ref_bench`）、项目实现
   （`build/fast_bench`）与正确性测试（`build/test_min_rotation`）。
2. 运行 51 万余项正确性检查：固定边界、对字母表大小 2/3/4 的全部短串
   穷举（覆盖所有周期/并列结构）、20 万组随机对拍（含任意字节与高字节）、
   结构化周期串、以及 `N11.cpp` 同构的 500×1300 全规模数据。
3. 在 10 组 `(kind, seed)` 上以相同 CLI 和 `all` 输出逐张比对参考与
   快速实现的数量、指纹（fingerprint）和全部偏移。
4. 用与参考相同的计时方法（每轮 21 次取中位数、3 个试验再取中位）
   执行性能闸门：`fast_ms <= ref_ms / 10`（即加速比 ≥ 10×）。
5. 打印全部观测值并写入 `build/verify_report.json`；任一检查失败或
   性能不达标时以非零退出码结束。

最近一次本机观测（Apple clang 15，macOS x86_64）：

| 形态 | 参考中位耗时 | 快速实现中位耗时 | 加速比 | 闸门 (ref/10) |
|---|---|---|---|---|
| 500×1300，2 标记 (kind=1, seed=17) | 46.8 ms | 1.52 ms | 30.8× | 4.68 ms |
| 500×1300，6 标记 (kind=2, seed=17) | 34.6 ms | 1.38 ms | 25.1× | 3.46 ms |
| 同形态 seed=42 | 35.5–46.4 ms | 1.39–1.48 ms | 25.5–31.4× | 3.55–4.64 ms |

10/10 配置指纹与全部 500 个偏移逐项一致；测试套件 `TEST_OK checks=511816`。

## 目录

- `N11.cpp` — 随题发布的公开参考材料（朴素 O(n²) 比较 + 同构基准脚手架），
  按要求原样保留，未修改。
- `src/min_rotation.h` — 项目实现：O(n) 双指针消去（最小表示法），
  在 `s+s` 上直接索引以避免取模；循环匹配满 n 字节时两个候选旋转相同，
  返回 `min(i,j)`，天然给出并列中的最前偏移。字节按无符号比较，与
  `std::string::compare`/`memcmp` 语义一致。
- `src/fast_bench.cpp` — 与 `N11.cpp` 完全相同的生成器、CLI 与输出协议，
  仅把求解器换成 `fastrot::earliest_min_rotation`，便于逐字段对拍和同法计时。
- `tests/test_min_rotation.cpp` — 边界/穷举/随机/全规模对拍测试，
  预言机就是 `N11.cpp` 中“`best=0`、仅严格更小才更新”的朴素规则。
- `tools/probe_algo.cpp` — 开发期算法变体微基准（不被 verify.py 构建）。
- `verify.py` — 本地核验入口。
- `build/` — 编译产物与 `verify_report.json`（可删除后由 verify.py 重建）。

## 单独使用实现

```cpp
#include "src/min_rotation.h"
std::string table = ...;                 // 任意字节序列
int offset = fastrot::earliest_min_rotation(table);
```

返回值即字典序最小旋转的最前偏移；长度 0/1 返回 0。

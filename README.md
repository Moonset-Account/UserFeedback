# 简化设备树地址翻译模块（`address_translation`）

设备探针拿到一棵简化设备树后，需要回答：**一段寄存器字节区间，沿设备树每层
声明的单元宽度与 `ranges` 窗口逐层翻译后，究竟落在根总线的哪些字节上；哪些
部分确定、未映射、未知或存在歧义。**

本仓库用 Python 3.11（仅标准库）实现该地址翻译模块，并附带完整的本地合成
数据测试。模块不联网、不读取凭据、不安装依赖、不触碰工作区之外的资源。

## 目录结构

```
address_translation.py        # 地址翻译模块（编解码 + 设备树模型 + 翻译引擎）
tests/
  test_codec.py               # 大端 u32 单元编解码、from_dict 按层声明单元数解码
  test_translation.py         # 语义/边界/交错/优先级测试 + 逐字节预言机差分测试
scripts/
  synthetic_demo.py            # 关键合成场景的可运行演示（python3 scripts/synthetic_demo.py）
  bench_windows.py            # 大量首尾相接窗口的规模基准（python3 scripts/bench_windows.py）
README.md                     # 本文件
```

## 运行方法

环境：Python 3.11.6（开发与实测版本；代码使用 `from __future__ import
annotations` 与内建泛型，3.10+ 应亦可运行）。无第三方依赖。

```bash
# 题面指定的测试命令（在本仓库根目录执行）
python3 -m unittest discover -s tests -v

# 可选：运行合成场景演示
python3 scripts/synthetic_demo.py

# 可选：隔离模式复跑（不读取用户 site-packages / 环境变量）
python3 -I -m unittest discover -s tests
```

最近一次实测（macOS Darwin 27.0.0 / Python 3.11.6）：

```
Ran 36 tests in 0.121s

OK
```

（含一个以子进程运行演示脚本的用例、以及 80 棵固定种子随机树的逐字节
差分；单独复跑通常在 0.1–0.3s 之间。）
`python3 -I -m unittest discover -s tests` 同样为 `Ran 36 tests ... OK`；
`python3 -m py_compile` 对模块、测试文件与脚本全部通过。

规模基准（`scripts/bench_windows.py`，单层 N 个首尾相接窗口、请求覆盖全部
窗口，本机实测）：N=1,000 约 0.015s；N=5,000 约 0.074s；N=20,000 约 0.32s。
引擎通过端点二分归属与区间归组避免了“段数×窗口数/叶子数”的两两扫描，耗时
与边界件数及实际候选路径成员数同阶，与请求字节数完全无关。

## 语义模型（与题面逐条对应）

* 树中每个节点是一个映射层，声明 `address_cells`（本层子地址的大端 u32
  单元数）与 `size_cells`（长度的单元数）。
* 每个窗口是三元组 `(child, parent, length)`，全部为**左闭右开**区间：
  子空间 `[child, child+length)` 经仿射平移 `x -> x + (parent - child)`
  映射到父空间 `[parent, parent+length)`（长度不变）。
* **长度为 0 的窗口不提供路径**（也不产生有效切分）。
* 某层 `ranges` 为 `[]`（空窗口表）表示**恒等映射**；`ranges` 键缺失或为
  `None`（缺失表）表示**映射未知**，经过该层的候选路线记为“未决路径”。
* 窗口可首尾相接；请求跨窗口时，引擎在所有相关边界处切分，输出若干段，根上
  对应若干区间。
* 同一段的多条候选链若沿整条祖先链得到**相同根地址**（总平移量相同），合并
  为一个确定解释，但所有链保留在 `RootPath.routes` 中。
* 分类优先级（对每个公共切分原子段，按收集到的全部候选路线判定）：
  1. 存在 **≥2 条已确定且根地址不同**的路径 → `AMBIGUOUS`（歧义），保留
     全部不同根路径与完整链；
  2. 否则只要存在到达缺失表的**未决路径** → `UNKNOWN`（未知）；
  3. 否则存在能到根的路径 → `DETERMINED`（确定；同根多链已合并）；
  4. 所有路线都在某个具体层落入无窗口覆盖的空隙、**没有能到根的路径** →
     `UNMAPPED`（未映射）。
* 算法只处理区间端点（排序、集合、整数算术与递归分支），**绝不逐字节展开**，
  坐标使用 Python 任意精度整数，可处理长度远大于内存的稀疏窗口（测试覆盖
  `2^120` 级坐标与 `2^100` 长度）。

### 输出分段的粒度

`translate()` 返回的 `Segment` 列表：

* 按**所有相关窗口边界与候选路径端点**做公共切分，段间首尾相接、恰好覆盖
  输入请求；
* 相邻原子段若完整翻译情形（状态、根平移量、候选链、止步原因）完全相同，
  会合并为最大连续段；因此单个窗口内的请求只返回一段，跨窗口/覆盖关系变化
  处必然切开。
* 跨首尾相接窗口且各窗口链不同时，即使根映射连续，也会保留为带各自完整链
  的边界段（这正是“请求跨窗口可在根上变成若干段”的直接表达）；若需要按
  状态标签得到粗粒度“最大连续状态段”，使用 `maximal_status_runs()`。

## 公开 API

### 编解码

```python
from address_translation import cells_to_int, decode_cells, int_to_cells, encode_cells

cells_to_int([0x00000001, 0x00000000, 0x12345678])
# -> (1 << 64) | 0x12345678：依次拼接大端 u32 单元

decode_cells(b"\x00\x00\x00\x00\x00\x00\x10\x00", 2)  # 按声明 2 单元解码 -> 0x1000
int_to_cells(0x123456789ABCDEF0, 2)                    # -> [0x12345678, 0x9ABCDEF0]
encode_cells(0x10000000, 2)                             # -> b'\x00\x00\x00\x00\x10\x00\x00\x00'
```

### 直接构造树（推荐用于程序化调用）

```python
from address_translation import DeviceTree, Node, Window, translate, Status

root = Node("root", address_cells=2, size_cells=2)
pbus = Node("pbus", address_cells=1, size_cells=1, parent=root, ranges=[
    Window(child=0x100000, parent=0xF00000, length=0x10000, index=0),
    Window(child=0x200000, parent=0xF01000, length=0x2000,  index=1),
])
soc = Node("soc", address_cells=1, size_cells=1, parent=pbus, ranges=[
    Window(child=0x000000, parent=0x100000, length=0x10000, index=0),
    Window(child=0x1000,  parent=0x200000, length=0x2000,  index=1),
])
tree = DeviceTree({"root": root, "pbus": pbus, "soc": soc}, root_name="root")

segments = translate(tree, start="soc", address=0x1000, size=0x1000)
seg = segments[0]
seg.status                 # Status.DETERMINED
seg.root_start, seg.root_end   # (0xF01000, 0xF02000)
len(seg.paths)             # 1：两条链在根层汇合，合并为一个 RootPath
len(seg.paths[0].routes)   # 2：soc#0->pbus#0 与 soc#1->pbus#1 两条链都保留
```

`Node.ranges` 三态：`None`（默认，缺失表→未知）、`[]`（空表→恒等）、
`list[Window]`（具体窗口表）。`Window` 是冻结数据类，`offset == parent -
child`，`child_end/parent_end` 为右开端点。

### 从类设备树字典构造（原始大端单元）

```python
spec = {
    "root": {"address_cells": 2, "size_cells": 2},
    "soc": {
        "parent": "root",
        "address_cells": 2,          # 子地址用 2 个 u32 单元
        "size_cells": 1,             # 长度用 1 个 u32 单元
        "ranges": [
            # 每条目 = [child, parent, length]；坐标可写 int、u32 单元列表
            # 或 4*n 字节的大端 bytes。父地址按父节点(root)的 address_cells 解码。
            {"child": [0x0, 0x1000],
             "parent": b"\x00\x00\x00\x00\x10\x00\x00\x00",  # 0x1000_0000
             "length": [0x00100000]},
        ],
        # "ranges" 省略或为 None => 缺失表(未知)；"ranges": [] => 恒等
    },
}
tree = DeviceTree.from_dict(spec)

# 原始查询单元按 start 层声明的单元数解码：
segments = translate_raw(tree, "soc",
                         address_cells=[0x0, 0x1000],  # 2 个地址单元
                         size_cells=[0x1000])          # 1 个长度单元
```

字典条目也接受 `[child, parent, length]` 三元组（元素为 int / 单元列表 /
bytes）或键名为 `child|child_address|child_addr`、
`parent|parent_address|parent_addr`、`length|size|len` 的映射。单元数量与声明
不一致会抛出 `ValueError`。

### 返回值类型

* `Segment(start, end, status, root_start, root_end, paths, undecided, dead)`：
  输入坐标空间中的左闭右开段；`status` 为 `Status` 枚举（`"determined" /
  "unmapped" / "unknown" / "ambiguous"`，`str` 枚举，可直接与字符串比较）。
  * 确定：`root_start/root_end` 为合并后的根区间，`paths` 恰有一个
    `RootPath`；
  * 歧义：`root_start/root_end` 为 `None`，`paths` 含 ≥2 个根地址不同的
    `RootPath`；
  * 未知：`undecided: tuple[StopReason, ...]` 记录止步的缺失表层；
  * 未映射：`dead: tuple[StopReason, ...]` 记录无覆盖窗口的层。
* `RootPath(root_start, root_end, routes)`：一个不同的根解释；`routes` 是
  汇合到该根区间的全部候选链（`Route(steps, offset)`，`PathStep` 记录节点
  名、步骤类型 `window|identity|missing|unmapped`、窗口序号与窗口坐标）。
* `maximal_status_runs(segments) -> list[StatusRun]`：把相邻同状态段合并为
  最大状态连续段，`StatusRun.segments` 保留内部边界段。

异常：`address/size` 类型错误或为负抛 `TypeError/ValueError`；`size == 0`
返回 `[]`；未知节点名抛 `KeyError`；父链无法到达根或存在环抛 `ValueError`。

## 验证范围（全部基于本地合成数据与实际执行）

测试套件共 **36 个用例，全部通过**（`python3 -m unittest discover -s tests
-v`，0.12s 左右；隔离模式同样通过）。覆盖：

1. **正常映射**：单窗口内部、请求恰等于窗口 span、左闭右开边界（含最后一个
   字节）、多单元大端拼接（1/2/3/4 单元往返、`bytes` 解码、父层与子层单元
   宽度不同）、`from_dict` 原始单元端到端翻译。
2. **三种表状态**：`[]` 恒等（含两层恒等叠加）、缺失/`None` 未知、非空表
   空隙未映射；非空表仅含零长度窗口按“不提供路径”处理为未映射；零长度
   窗口与真实窗口并存时被忽略。
3. **边界与交错**：首尾相接窗口跨请求切成 4 个根段并逐段断言根坐标；
   1000 个首尾相接窗口的计数与耗时；重叠窗口完全重叠区判歧义并保留两条
   路径；请求跨过重叠起点时先确定后歧义；`[0xF00,0x2000)` 跨相邻窗口且
   右端对齐边界的归属。
4. **题面指定的汇合保留用例**：`test_sub_layer_conflict_converges_at_root_and_merges`
   构造 soc 层两个重叠窗口把同一请求送到 pbus 层两个不同到达区，pbus 用
   互补平移使两条链在根层得到同一 `[0xF01000,0xF02000)`：断言输出为单个
   确定段、一个合并 `RootPath`、内含两条完整链。另有“两条同根链合并 + 第三
   条分歧”的三路径用例，断言歧义下两个根解释及其路由数。
5. **优先级**：白盒调用分类器枚举五种候选组合（歧义+未决→歧义；确定+
   未决→未知；未决+未映射→未知；同根双链→确定合并；仅未映射）；端到端
   构造“一条分支在中层落空、另一条到达缺失表”的混合树，断言报未知并分别
   记录 `dead`/`undecided`。
6. **稀疏/超大**：长度 `2^100` 的请求与 `2^120` 级窗口坐标；跨过超大窗口
   右边界（`edge = 2^120 + 2^100`）切出“确定 + 未映射”两段并核对根坐标；
   测试在秒级完成，证明无逐字节展开。
7. **不变量与差分预言机**：每个场景都断言段列表首尾相接、无空隙/重叠、
   恰好覆盖请求；`test_oracle_*` 系列在 6 棵手工构造的小型合成树上用**独立
   的逐字节路径枚举预言机**对每个整数字节比对状态、根地址集合与路径数（覆盖
   单层重叠/相邻/空隙/零窗口、两层互补汇合、三层含中间恒等、缺失表混合等），
   区间引擎与预言机完全一致；`TestRandomizedOracleDifferential` 再用固定种子
   生成 80 棵 1–3 层随机树（表状态在具体窗口/空表/缺失/全零间抽取，窗口
   随机重叠或留空）并逐字节差分。另有 `TestSegmentMerge` 直接验证相邻等签名
   段的合并与根区间延伸、以及不同平移量不合并。
8. **演示脚本**：`scripts/synthetic_demo.py` 作为测试子进程被
   `test_synthetic_demo_script_runs` 实际运行，断言退出码 0 且输出
   `SMOKE OK`；其真实输出摘录见下。`scripts/bench_windows.py` 提供窗口数
   规模基准（结果见“运行方法”一节）。

演示脚本实测输出（节选）：

```
=== 汇合用例（子层冲突 -> 根层同一地址，应合并为确定） ===
  [0x1000, 0x2000) 确定(determined) root=[0xf01000, 0xf02000) paths=1 routes-per-path=[2]
      chain: soc:window#0 -> pbus:window#0
      chain: soc:window#1 -> pbus:window#1
=== 分歧用例（根地址确实不同，应报歧义并保留两条路径） ===
  [0x1000, 0x2000) 歧义(ambiguous) paths=2
      RootPath [0x200000, 0x201000) chain: soc:window#1 -> pbus:window#1
      RootPath [0xf01000, 0xf02000) chain: soc:window#0 -> pbus:window#0
=== 首尾相接窗口，请求 [0x500,0x3500) 跨 4 窗 ===
  4 个确定段，根区间依次 [0x100500,0x101000)、[0x101000,0x102000)、
  [0x102000,0x103000)、[0x103000,0x103500)
=== 稀疏超大窗口 length=2^100 ===
  [0x10, 0x20) 确定 root=[0x8000...0010, 0x8000...0020)（任意精度整数直接运算）
SMOKE OK
```

### 验证边界（如实说明）

* 输入树采用 Python 字典/对象形式表达简化设备树（单元为 `int` 或大端
  u32 单元列表/字节串）；**未实现真实 DTB 二进制 `.dtb` 解析**，也未接入
  真实设备或总线。
* 所有数据均为本地合成数据；性能数字（如千窗口、`2^100` 长度）仅反映本机
  合成场景，不代表真实设备树规模下的基准。
* 重叠窗口在极端情况下（每层大量互相重叠且深度大）候选链数可能组合爆炸；
  引擎保留全部路径以满足歧义语义，测试中的重叠规模均为小规模受控构造。

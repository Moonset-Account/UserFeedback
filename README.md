# staticdir —— 归档库静态对象目录

基于 **3-均匀超图剥离（peeling）+ 环核旁表** 的最小完美静态目录实现。给定一组唯一
对象键、偏移、有限候选种子和“键 + 种子 → 三组顶点”的规则，构建一个只含恰好
`n` 个结果槽（`n` = 键数）的静态目录，支持一次定位与原键核对查询，并可落盘后
重新装载。

## 算法概述

1. **建边**：对候选种子 `s`，规则把每个键映成一条三元边 `(v0, v1, v2)`。
2. **剥离**：反复删除含度一顶点的边，记录删除顺序与每条边的枢轴顶点（触发剥离
   的度一顶点）。一条边同时带多个度一顶点时，枢轴之外的度一顶点在正向阶段固定
   为 0，保证逆序阶段每条边只有一个未知量。
3. **逆序赋值**：按剥离顺序的逆序给顶点赋 `g` 值，使每条被剥离边的三个顶点值
   之和模 `n` 等于该键的目标槽位。
4. **环核旁表**：剥离后仍存活的边构成 2-核（每个顶点度 ≥ 2，典型为环），无法
   参与 `g` 和定位，直接登记进有容量上限 `side_capacity` 的旁表，占用槽数组末尾
   的 `core_size` 个槽。主表槽 + 旁表槽互斥且合计恰好 `n`。
5. **选种**：在有限种子序列中选择环核（旁表）最小的可行种子，并列时保留先出现
   的种子；所有种子的环核都超过容量时抛 `NoFeasibleSeedError`，**不触碰磁盘上的
   旧目录**。
6. **查询防线**：环核键先查旁表（按原键二分），其余键算 `g` 和取模得槽；两条路径
   都核对槽中存储的原键，未收录键纵然算中已有槽也返回 `MissingKeyError`。

## 目录结构

```
staticdir/
  __init__.py    公开 API 汇总
  graph.py       超图剥离（含枢轴记录）与逆序 g 值赋值
  hashing.py     内置三分区 SplitMix64 规则（可随磁盘格式重建）
  builder.py     多种子尝试、旁表选优、槽位划分、目录构建
  persist.py     内存目录、原键核对查询、二进制磁盘格式与原子写入
tests/
  test_graph.py      剥离/赋值单元测试（度一、环核、多度一顶点、边界）
  test_builder.py    选种、容量、槽守恒、无解保留、查询防线、参数校验
  test_datasets.py   题面指定的两组数据的全部断言
  test_persist.py    磁盘往返、损坏文件、原子替换、确定性
  test_fuzz.py       随机稀疏/稠密图、交错组件、边界规模的不变量测试
  test_hashing.py    哈希规则性质
  data/              两组合成数据集（JSON）
```

## 公开 API

```python
from staticdir import (
    # 数据结构
    DirectoryEntry,        # DirectoryEntry(key: bytes, offset: int)
    BuildResult,           # .directory / .seed / .core_size / .side_capacity
    DirectorySlot,         # .key / .offset
    Directory,             # .lookup() / .slot_of() / .offset_of() / .verify()
    MissingKeyError,       # 未收录键（含算中槽但原键不符）
    NoFeasibleSeedError,   # 所有种子都超过旁表容量

    # 构建与持久化
    build_directory,       # (entries, vertex_count, seeds, rule, side_capacity)
    save_directory,        # 原子写入：临时文件 + os.replace
    load_directory,        # 重新装载并自动重建内置哈希规则

    # 图算法与规则
    peel_hypergraph,       # 基础剥离，返回 (removal_order, core)
    peel_with_pivots,      # 带枢轴/预固定顶点的剥离
    assign_g_values,       # 逆序赋值
    make_tripartite_rule,  # 内置三分区规则工厂
)
```

### 典型用法

```python
from staticdir import (
    DirectoryEntry, build_directory, make_tripartite_rule,
    save_directory, load_directory, MissingKeyError,
)

entries = [DirectoryEntry(b"obj-a", 0), DirectoryEntry(b"obj-b", 4096)]
rule = make_tripartite_rule(vertex_count=9)
result = build_directory(
    entries,
    vertex_count=9,
    seeds=range(32),
    rule=rule,
    side_capacity=1,          # 旁表最多放 1 个环核键
)
print(result.seed, result.core_size)

save_directory("catalog.sdir", result.directory)
directory = load_directory("catalog.sdir")
directory.offset_of(b"obj-a")          # 0
try:
    directory.slot_of(b"not-archived")
except MissingKeyError:
    pass                               # 未收录键一律缺失
```

## 磁盘格式

所有整数小端序：

| 区域 | 内容 |
|---|---|
| 文件头 32B | `b'SDIR'` magic、version、rule_id、`n`、顶点数 `m`、seed、`core_size`、保留字段 |
| g 表 | `m` 个 uint32，`0xFFFFFFFF` 表示未赋值 |
| 槽区 | `n` 条：uint16 键长 + 原键 + uint64 偏移 |
| 旁表区 | `core_size` 条：uint16 键长 + 原键 + uint32 槽号（键按字典序排列） |

装载时校验 magic、版本、尾部多余字节，并执行 `Directory.verify()` 全量不变量检查。

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

仅依赖 Python 3.11 标准库，无需安装任何第三方依赖。

## 验证范围

实测覆盖（54 个用例，全部通过）：

- **图算法**：单边剥离、共享顶点边链、Pasch 最小 2-核（4 边 6 顶点全度 2）、
  平行边对核、一条边带多个度一顶点时的枢轴/预固定、未触及顶点保持哨兵、
  任意目标槽下逆序赋值的 g 和正确性。
- **题面两组数据**（`tests/data/`）：
  - `cyclic_two_components.json`：两个互不相交 Pasch，8 键全部成环（核 8），
    删任一键仍保留另一个环（核 4），容量 7 时构建失败；
  - `one_key_from_peelable.json`：一个 Pasch 核 + 两条叶子边，整体核 4，
    删环上任一键即完全剥离（核 0），只删叶子键环核保留，容量 3 时失败。
- **构建**：最小旁表种子胜出、并列保留先出现种子、主表+旁表恰好占 `n` 槽、
  无解抛错且旧目录文件字节不变、重复键/空种子/越界偏移/负容量等参数校验。
- **查询防线**：收录键全部命中且偏移正确；5000 个三顶点均已赋值、必然算中合法
  槽的未收录探针键全部因原键不符返回缺失；空目录查询返回缺失。
- **持久化**：磁盘往返后 g 表/种子/旁表/偏移完全一致，长键（1000B）与 64 位
  偏移边界，magic 错误/截断/尾部多余字节被拒绝，写入失败保留旧文件，同状态输出
  字节确定。
- **随机不变量**：稀疏（边/顶点 < 1）与稠密（边/顶点 ≈ 0.6–0.8）两种密度、
  Pasch + 平行边对 + 树边交错组件、单键边界、大量未触及顶点等场景下，槽守恒、
  g 和定向、旁表自洽与缺失键防线全部成立。

## 设计边界与限制

- 对象键必须是非空 `bytes` 且唯一，长度 ≤ 65535；偏移为无符号 64 位整数。
- 内置规则把顶点空间均分为三个分区，因此三个顶点天然互异；自定义规则也必须
  返回互异且落在 `[0, vertex_count)` 内的顶点，否则构建期校验报错。
- 持久化只支持内置三分区规则（rule_id = 0）；测试中的固定规则仅用于内存态的
  确定性场景。
- 本模块只实现题面规定的防御性目录判断，不含任何对外探测或攻击逻辑。

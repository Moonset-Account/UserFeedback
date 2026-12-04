# 假名分配库（pseudonym_allocator）

向外部研发发布虚构设备地址时，在**固定位宽地址**之间建立一对一假名映射，
替换具体值的同时完整保留任意两地址的最长公共二进制前缀（LCP）长度，
便于排查按前缀分区的问题。纯 Python 标准库实现，无第三方依赖。

## 解决的问题

输入：

- `width`：地址固定位宽（验收包含 32 位地址、少量实际记录的情形）；
- `new_addresses`：本次需要分配假名的新增地址；
- `forbidden_prefixes`：禁用的目标前缀，命中即整棵目标子树不可用；
- `fixed_mapping`：上次已公开的固定映射，本次不能漂移。

输出满足全部约束的一对一映射：

1. **前缀关系保持**：任意两源地址的 LCP 长度等于其目标地址的 LCP 长度；
2. **禁用前缀**：目标地址不得落入任何禁用目标前缀（含其整棵子树）；
3. **固定项不漂移**：固定映射原样保留，且必须与前缀关系相容；
4. **字典序最小**：多个可行解时，取源地址升序下目标值序列最小的一组；
5. **冲突定位**：无可用映射时，返回冲突所在的源前缀与原因，而不是抛异常。

## 公开 API

```python
from pseudonym_allocator import (
    allocate,            # 主入口
    Prefix,              # (value, length) 定长二进制前缀值对象
    Conflict,            # 失败结果：source_prefix / reason / detail
    AllocationResult,    # 结果对象
    ConflictReason,      # 冲突原因常量
    parse_prefix,        # 前缀文本/元组归一化
    format_prefix,       # 前缀格式化为 "bits/length"
    lcp_length,          # 两地址的最长公共二进制前缀长度
)
```

### `allocate(width, new_addresses, forbidden_prefixes=(), fixed_mapping=None)`

- 地址接受 `int` 或等宽 `0/1` 字符串；
- 禁用前缀接受 `Prefix`、`(value, length)` 元组、`"1010/8"` 或裸二进制串；
- 返回 `AllocationResult`：
  - 成功：`success=True`，`mapping` 仅含本次新增地址（保持输入去重后的顺序），
    `full_assignment` 含固定项与新增项的完整一对一映射；
  - 失败：`success=False`，`conflict.source_prefix` 为冲突源前缀
    （`Prefix(0, 0)` 表示根），`conflict.reason` 取值：
    - `forbidden_target`：固定目标或贪心路径落入禁用目标子树；
    - `duplicate_target`：两个固定源被钉到同一目标；
    - `pinned_lcp_mismatch`：固定项之间目标 LCP 与源 LCP 不一致；
    - `structural_conflict`：Trie 注入无可行解（禁用导致容量不足）。
- 调用方参数错误（越界、位宽非法、前缀格式错误）抛 `ValueError`/`TypeError`。

### 示例

```python
result = allocate(
    width=3,
    new_addresses=[0b000, 0b001, 0b010],
    forbidden_prefixes=[Prefix(0, 1)],   # 禁用 0** 整棵左子树
)
assert result.success
# {0: 4, 1: 5, 2: 6}  —— 双叉根左右整体对调，源 0* 整体进入目标 1*
print(result.full_assignment)

pinned = allocate(
    width=4,
    new_addresses=[0b0010, 0b0011],
    fixed_mapping={0b0001: 0b1010},      # 固定项不漂移
)
```

## 算法概要

1. **源 Trie**：把全部源地址（固定项 + 新增项）建成保留每一比特深度的二进制
   Trie，不压缩单叉路径——字典序贪心必须在每个深度独立选边。
2. **禁用自动机**：禁用前缀构成一棵小 Trie，转成确定型自动机；特殊状态
   `FREE` 表示当前目标路径已不可能再命中任何禁用前缀。
3. **结构嵌入**：每个 Trie 节点把非空子节点注入目标的两个子节点——
   - 单叉节点：可自由选目标 0 侧或 1 侧；
   - 双叉节点：只能恒等（左→0、右→1）或左右两个源分支整体对调；
   - 含固定项的分支被固定目标的对应比特强制选边。
4. **记忆化可行性**：`feasible(源节点, 自动机状态)` 自底向上判定子树能否嵌入，
   状态数只随禁用前缀数量增长，与 32 位地址空间无关。
5. **字典序贪心构造**：按源侧升序枚举注入候选（恒等优先于对调、0 侧优先于
   1 侧），首个可行候选即保证源地址升序下目标序列字典序最小；目标前缀严格
   按各子节点实际分到的**目标侧**累积。
6. **冲突定位**：不可行时沿同一套贪心/固定路径下钻，返回首个无法放置的
   最深源前缀。

复杂度：节点数为 O(记录数 × 位宽)，可行性记忆化状态为
O(节点数 × 禁用前缀 Trie 状态数)；32 位、200 条记录、含禁前缀时实测约 18ms。

## 运行方法

```bash
python3 -m unittest discover -s tests -v
```

额外的随机化暴力交叉验证（默认不随单测运行）：

```bash
python3 -I scripts/random_crosscheck.py
```

## 验证范围

`tests/test_pseudonym_allocator.py` 共 34 个用例，覆盖：

- **正常场景**：无约束字典序最小解、单叉自由选边、禁用半棵树触发根级
  左右整体对调、单叶禁用后重新分配、`mapping` 只含新增地址；
- **固定映射**：固定项不漂移且约束同 Trie 邻居、固定目标命中禁用、
  固定项 LCP 不匹配、重复固定目标、新增地址与固定源同名时不重复输出；
- **边界**：空输入、位宽 1、全部叶子禁用的根冲突、嵌套禁用前缀
  （短前缀覆盖长前缀）、重复新增地址去重、全部为固定项、字符串地址/前缀、
  越界与非法格式抛错、结果真值判断；
- **冲突定位**：根/子树根容量不足、固定叶被禁用时定位到叶子、
  全部深度-2 子树封死后对调也无解；
- **交错场景**：固定项与新增地址混在同一 Trie 子树、二次分配保持稳定；
- **32 位稀疏场景**：少量记录常规分配、`/8` 禁前缀 + 固定钉、
  固定目标冲突定位、40/200 条记录的性能与 LCP/禁用不变量；
- **暴力交叉验证**：对 width=2（60 组）、width=3（40 组 + 1 个确定性硬实例）
  穷举所有合法排列，断言库解与独立暴力参考解完全一致（含无解判定与
  字典序最小性）；`scripts/random_crosscheck.py` 另跑 200 组 width=4
  随机实例，零分歧。

所有断言均基于本地合成数据的实际执行结果，未访问任何真实目标或外部服务。

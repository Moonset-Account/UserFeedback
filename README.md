# replay_oram —— 可重放的定长桶二叉树读写模块

按题面实现的一个**确定性、可重放**的桶二叉树读写模块（Path-ORAM 式访问协议的
教学化实现）：定长块放在固定容量桶中，桶排成二叉树；每次请求读完整条根→叶
路径，把真正访问的块重分配到外部**输入随机带**的下一片叶子，再把暂存块按
“最深允许桶优先、同深度按块号排序”回写；空槽用等长填充块占满；查询不存在的
块也走磁带指定的诱饵路径；暂存区确实放不下时，数据、位置表、磁带游标整体
回滚，同一输入重放得到相同失败点。

- 语言：Python 3.11.6（仅使用标准库，无第三方依赖、不联网）
- 测试：`python3 -m unittest discover -s tests -v`（当前 **54 个用例全部通过**）
- 合成演示：`python3 demo.py`

---

## 1. 目录结构

```
workspace/
├── replay_oram/            # 公开包
│   ├── __init__.py         # 公开 API 导出
│   ├── errors.py           # ReplayORAMError / TapeExhaustedError / StashCapacityError
│   ├── model.py            # Block / BucketOp / ClientAnswer / RequestResult / 地址公式
│   ├── tape.py             # RandomTape（输入随机带 + 游标）
│   ├── storage.py          # BucketStorage（桶树 + 物理地址 + 只增审计日志）
│   └── engine.py           # ReplayORAM（请求协议、回写、快照回滚、不变量校验）
├── tests/                  # tests/test_01 .. test_09，共 54 个 unittest 用例
└── demo.py                 # 本地合成数据端到端演示（正常/诱饵/回滚/交错重放）
```

---

## 2. 运行方法

```bash
# 在本工作区根目录执行（Python 3.11.6 验证）
python3 -m unittest discover -s tests -v     # 运行全部测试
python3 -m unittest discover -s tests        # 简洁输出
python3 demo.py                              # 运行合成数据演示，打印客户端结果与桶序列
```

无需安装任何依赖；所有数据均为本地合成字节，不读取凭据、不访问网络。

---

## 3. 公开 API

### 3.1 构造会话

```python
from replay_oram import ReplayORAM, RandomTape, make_payload, FILLER_BID

sess = ReplayORAM(
    depth=2,                 # 树深 D：根到叶有 D 条边，层数 D+1，叶子数 2**D
    bucket_capacity=2,       # 每个桶的定长槽位数 K
    block_size=16,           # 每个数据块/填充块的固定字节数
    tape=[0, 1, 2, 3, ...],  # 输入随机带：叶号序列；也可传 RandomTape(...)
    initial_blocks={0: b"...", 1: ...},  # 初始保密块 {块号: 定长 bytes}
    stash_capacity=0,        # 暂存区在请求“提交后”允许保留的真实块上限；None=不限
    filler_byte=0xA7,        # 填充块载荷填充字节
)
```

约束：`depth >= 0`、`bucket_capacity >= 1`、`block_size >= 1`；写入数据长度必须
恰好等于 `block_size`；真实块号为非负整数（`FILLER_BID = -1` 专用于填充块）。
初始批装载采用**确定性最深适配**：块号 `bid` 的初始叶为 `bid % 2**D`，按块号
升序装入其叶路径上最深的有空位桶，桶内真实块按块号升序、尾部补填充块。
装载会为每个桶产生 `phase="init_write"`、`request_id=-1` 的审计事件。

### 3.2 发起请求

```python
result = sess.read(bid)                 # 读请求
result = sess.write(bid, data_bytes)   # 写请求（data_bytes 长度必须 == block_size）

result.found          # bool：客户端是否找到该块（未知块诱饵查询为 False）
result.data           # bytes | None：客户端结果（读为块载荷；未找到为 None）
result.answer         # ClientAnswer：request_id/op/bid/found/data/path_leaf/
                      #   decoy/tape_leaves/stash_size_after
result.ops            # tuple[BucketOp, ...]：本次请求在存储端的桶读写序列
result.sequence       # (("R", address), ("W", address), ...) 紧凑序列
result.describe_storage()              # 可读的逐操作文本
```

批量脚本与结果：

```python
run = sess.run_script([
    ("read", 0),
    ("write", 2, b"A" * 16),
    ScriptStep("read", 404),            # 也可用 ScriptStep 对象
])
run.ok                  # 是否没有发生 StashCapacityError
run.results             # list[RequestResult]（失败前已完成的步骤）
run.failure             # StashCapacityError | None
run.failure_index       # 失败步骤下标 | None
run.client_values()     # 每步客户端 payload 列表
```

### 3.3 存储端视角与客户端状态

```python
sess.storage.events          # list[BucketOp]：存储端完整、只增的桶操作审计序列
sess.storage.compact_sequence()   # 全部操作的 (phase marker, 物理地址)
sess.storage.buckets[addr]   # list[Block]：当前桶槽镜像（恒为 K 个定长块）
sess.storage.ops_for_request(request_id)

sess.position                # dict[块号, 叶号]：客户端本地位置映射
sess.stash                   # list[Block]：客户端暂存区中的真实块
sess.tape                    # RandomTape：.leaves / .cursor / .remaining
sess.tape.cursor             # 随机带游标（回滚会恢复）
sess.fingerprint()           # 确定性全状态指纹（桶槽位+载荷、位置表、暂存、游标）
sess.assert_invariants()      # 校验唯一性/包含关系/定长/同深度块号排序，违例即 AssertionError
```

### 3.4 存储事件 `BucketOp`

| 字段 | 含义 |
|---|---|
| `seq` | 存储端全局操作序号（从 0 连续） |
| `request_id` | 所属请求；初始装载为 `-1` |
| `phase` | `"read"` / `"write"` / `"init_write"` |
| `depth` | 桶所在深度（根为 0） |
| `address` | 桶的物理地址（零基堆地址，见下） |
| `block_ids` | 槽位顺序上的块号元组；`-1` 表示等长填充块 |

`BucketOp.compact()` 返回 `("R"|"W"|"I", address)`；`describe()` 返回一行可读
描述。

### 3.5 物理寻址

树用零基堆数组表示：地址 `a` 的子节点为 `2a+1`、`2a+2`；深度 `d` 上、叶号
`leaf`（`0 <= leaf < 2**D`）对应的桶地址为

```
addr(d, leaf) = (2**d - 1) + (leaf >> (D - d))
```

根→叶路径由 `path_addresses(leaf, D)` 给出，例如 `D=2, leaf=3` → `[0, 2, 6]`；
`D=3, leaf=5` → `[0, 2, 5, 12]`。

### 3.6 异常

```python
from replay_oram import (
    ReplayORAMError,        # 所有模块异常基类
    TapeExhaustedError,     # 随机带已耗尽仍需消费叶
    StashCapacityError,     # 最大回写后暂存仍超过容量（请求已整体回滚）
)
# StashCapacityError 属性：request_id, bid, capacity, remaining,
#                         ops（本次尝试的 BucketOp 列表）, tape_cursor
```

---

## 4. 协议语义（实现与题面条款的对应）

每次 `read/write` 请求在一个快照事务中执行：

1. **选路径叶并读完整路径**
   - 已知块：读 `position[bid]` 当前映射叶的根→叶路径（读顺序 root→leaf），
     对路径上每个桶记录一次 `read` 事件并取回全部 K 个定长槽。
   - 未知块（客户端位置表中没有）：消费磁带下一片作为**诱饵叶**，读其完整
     路径；客户端结果 `found=False, data=None`，不建立位置映射。
2. **合并暂存并访问目标**：路径桶中的真实块（`bid != -1`）进入暂存区；填充块
   只作为桶内等长衬垫，不占用暂存。目标块在“路径扫入块 + 既有暂存”中定位；
   写请求替换其定长载荷（不可变 `Block` 被新对象替换）。
3. **重分配**：已知块在读完路径、完成访问后消费磁带下一片 `q`，置
   `position[bid] = q`（与题面“先读路径，再把真正访问的块分给磁带下一叶”的
   顺序一致）。新叶立即参与下一步回写的可放置性判断。
4. **最深优先回写**：按深度 `D → 0`（leaf→root）依次重写路径上的桶。对路径桶
   `P[d]`，候选为暂存中满足“`position[b]` 所在叶位于 `P[d]` 子树内”的真实块
   （等价于 `bucket_address(D, position[b.bid], d) == P[d]`）；候选按块号
   升序排序，取前 K 个依次放入槽位，剩余槽位放共享的等长填充块，并记录
   `write` 事件。因此每个块都被放到当前回写路径上**它允许到达的最深桶**；
   同深度桶内槽位严格按块号升序、填充块居尾。被较深桶因容量挤下的块会在
   更浅的祖先桶继续尝试（经典 Path-ORAM 驱逐级联）。
5. **容量提交与原子回滚**：回写结束后若 `len(stash) > stash_capacity`，抛出
   `StashCapacityError`。执行器在请求前已对桶镜像（深拷贝槽列表）、位置表、
   暂存列表、磁带游标做快照；异常时全部恢复到请求前。存储端事件日志是
   **append-only 审计**，失败尝试实际发生的桶读写仍保留在 `storage.events`
   和异常的 `.ops` 中（模拟“存储端已记录物理地址操作”），但逻辑数据状态
   回到请求前。

### 磁带消耗约定（题面未逐字规定的细节，此处显式固定）

引擎自身不使用任何随机源；所有叶选择只来自磁带，因此同输入必然同轨迹。

| 请求类型 | 读路径所用叶 | 每请求磁带消耗 | 位置表变化 |
|---|---|---|---|
| `read/write` 已知块 | `position[bid]`（旧映射） | 1 片：访问后的新叶 `q` | `position[bid] = q` |
| `read` 未知块（诱饵查询） | 磁带下一片 `d`（诱饵路径） | 1 片 `d` | 不变；返回未找到 |
| `write` 未知块（新建块，扩展能力） | 磁带下一片 `d` | 1 片 `d` | 新块入暂存，`position[bid] = d` |

磁带长度不足或叶号越界会抛 `TapeExhaustedError` / `ValueError`，同样触发
快照回滚。

### 可重放失败点

失败是纯确定性的：回滚后游标回到请求前，因此**同会话重试同一请求**会以相同
磁带叶、相同路径、相同候选顺序再次得到同一 `remaining` 与同一桶序列；用相同
构造参数、相同磁带、相同脚本在**全新会话**重放，也会在同一下标失败且失败
桶序列逐元组相同（见 `tests/test_07_rollback.py` 与 `demo.py` 场景 3）。

---

## 5. 验证范围（本地合成数据，均已实际执行）

命令 `python3 -m unittest discover -s tests -v` 在
**Python 3.11.6 (macOS, /usr/local/bin/python3)** 下实际结果：

```
Ran 54 tests in 0.036s

OK
```

54 个用例 / 9 个文件，全部为本地合成数据，覆盖：

| 测试文件 | 用例数 | 验证内容 |
|---|---:|---|
| `tests/test_01_primitives.py` | 13 | 定长合成载荷、堆地址/路径公式与边界、`depth_of_address` 逆映射、磁带顺序/游标/耗尽/非法值、存储桶填充与事件记录、构造参数校验 |
| `tests/test_02_basic_rw.py` | 7 | 初始装载镜像与位置表、6 个块逐一读回、写后读一致且不影响其他块、`RequestResult` 双视图形状、每请求 `D+1` 读 + `D+1` 写且地址互为逆序、错误长度拒绝 |
| `tests/test_03_trace.py` | 3 | 手写期望值的**精确**桶序列（全局 seq、phase、depth、address、槽位块号）、初始装载审计、跨请求 request_id 与连续序号 |
| `tests/test_04_decoy.py` | 3 | 空树未知块诱饵全填充路径、诱饵消耗 1 片后已知请求正确接续磁带游标与重映射、D=3 诱饵轨迹形状与地址 |
| `tests/test_05_writeback.py` | 4 | 新叶与旧路径仅共享到深度 2 时块落入“允许的最深路径桶”、同深度槽位按块号排序、K 槽截断与向浅桶级联、回写考虑整个暂存区而非仅路径块 |
| `tests/test_06_replay.py` | 3 | 含读/写/未命中/新建的固定脚本两次全新重放：客户端答案、逐请求序列、含序号的完整存储审计、全状态指纹完全一致；`RandomTape` 对象与列表等价 |
| `tests/test_07_rollback.py` | 6 | 手工推导的 `D=1,K=1,C=0` 两步溢出场景（精确失败 ops、回滚后桶/位置/暂存/游标、审计保留）、同会话重试同失败点、全新重放同下标同序列；`D=1,K=2,C=1` 多步累积溢出（第 5 步、remaining=2）的前缀容量与重放契约 |
| `tests/test_08_interleaving.py` | 4 | 固定种子 PRNG 生成的 80/120/60 步混合负载（读/写/未命中/新建），逐步对照**时序 oracle** 校验数据与不变量，结束后整脚本重放比对完整审计与指纹；单热块 60 轮读写与诱饵交错 |
| `tests/test_09_boundaries.py` | 11 | `D=0` 单桶树根即叶、`K=1` 单槽、空批全填充、块号类型/负值、载荷长度、几何/容量参数、初始批超总槽位、磁带叶越界与耗尽的回滚、溢出错误类型、20 次混合操作后所有槽仍等长 |

每个成功请求后（交错测试中为每一步）都调用 `sess.assert_invariants()`，校验：
每个桶恒为 K 个定长块；桶内真实块号升序且无重复；每个块号在树与暂存中恰好
出现一次；桶是其块映射叶的祖先；位置表与实际存放集合一致。

`python3 demo.py` 的实测关键输出（节选，完整输出可直接运行复现）：

```
[read bid=3] 客户端结果: found=True, data==合成载荷=True
  读路径叶=3, 磁带新叶=0, 诱饵=False,
  紧凑序列=(('R', 0), ('R', 2), ('R', 6), ('W', 6), ('W', 2), ('W', 0))
    read  d=0 addr=0  slots=[·,·]
    read  d=1 addr=2  slots=[·,·]
    read  d=2 addr=6  slots=[3,·]
    write d=2 addr=6  slots=[·,·]
    write d=1 addr=2  slots=[·,·]
    write d=0 addr=0  slots=[3,·]

[read bid=99] 客户端结果: found=False, data=None
  诱饵路径叶=3 (磁带第 1 片), decoy=True, 位置表不变={0: 0}

首次运行: 失败于脚本第 1 步 (request_id=1, bid=1); 回写后剩余暂存块=1, 容量=0
  ... read addr=0 slots=[2] / read addr=2 slots=[1]
      write addr=2 slots=[·] / write addr=0 slots=[1]
回滚后状态: 游标=1, position={0: 0, 1: 1, 2: 0}, stash=[]
全新同输入重放: 同一失败点=True (index=1), 失败桶序列完全相同=True, 剩余块数=1
回滚后同会话重试同一请求: 再次失败, 序列一致=True, 指纹稳定=True

两次全新重放: 客户端逐结果一致=True
存储端完整桶序列(含序号/地址/槽号)完全一致=True
最终全状态指纹一致=True
```

---

## 6. 设计说明与安全边界

- 题面为自然语言规格，未给出树深、桶容、暂存容量等具体数值；这些均作为
  构造参数暴露，测试使用小参数合成场景以精确断言地址与序列。
- 本模块只实现题面规定的防御性访问模式隐藏与可重放事务语义，是离线模拟；
  测试与演示全部使用本地合成数据，不包含任何利用、入侵、攻击或规避载荷，
  不读取凭据、不联网、不上传材料、不安装依赖。
- 若后续需要真实存储适配，只需让 `BucketStorage` 的 `read_bucket/write_bucket`
  对应后端的按物理地址读写；协议层与审计序列无需改动。

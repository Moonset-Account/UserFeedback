# 文档密态索引 · 令牌签发规划器

文档密态索引只接受**预计算的树节点令牌**：持有节点 `u` 的令牌即可解密 `u`
子树下的全部叶子。本模块在给定树、逐叶授权、上一次会话带回的旧令牌和当前
到期时刻后，求出一个满足全部安全约束的签发方案，并按以下顺序优化：

1. **换代节点数最少**（先撤权）；
2. 在最少换代的前提下，**新签令牌数最少**。

输出包含可对每一片叶子独立复核的授权表。仅使用 Python 3.11 标准库，无任何
第三方依赖，可完全离线运行。

## 目录结构

```
planner/
  __init__.py    # 公共 API
  common.py      # PlannerError 与时间归一化（数值 epoch / ISO-8601）
  tree.py        # 树模型、三种输入布局解析、子树叶子与祖先预计算
  planner.py     # 规划主流程、内置不变量复核
  cli.py         # 命令行入口
tests/
  test_planner.py# unittest 离线测试（含独立暴力最优性对照）
examples/
  request.json   # 示例请求
```

## 运行方式

库调用：

```python
from planner import plan

result = plan({
    "now": 1000,
    "tree": {"nodes": [{"id": "r", "parent": None}, ...]},
    "authorized_leaves": ["leaf1", "leaf2"],
    "old_tokens": [
        {"token_id": "t1", "node": "r", "expires_at": 2000}
    ],
})
payload = result.to_dict()
```

命令行：

```bash
python -m planner.cli examples/request.json out.json
cat examples/request.json | python -m planner.cli -
```

运行测试（不需要联网，不需要安装依赖）：

```bash
python -m unittest discover -s tests -v
```

## 输入格式

| 字段 | 说明 |
| --- | --- |
| `tree` | 必填。支持三种等价布局：`{"nodes": [{"id", "parent"}]}`、`{"root", "children": {父: [子]}}`、`{"parents": {节点: 父}}` |
| `authorized_leaves` | 获准叶 id 列表；缺省为空（任何令牌都会越界） |
| `old_tokens` | 旧令牌列表，每项含 `node`、`expires_at`，可选 `token_id`（缺省自动编号 `old-k`） |
| `now` | 当前时刻。数值按 POSIX epoch 解释；字符串按 ISO-8601 解释，尾部 `Z` 视为 UTC，无时区字符串按 UTC 处理。缺省为 `0` |

到期判定：`expires_at <= now` 即过期（未过期要求**严格大于**当前时刻）。
非法输入（多根、悬空父引用、环、重复 id、令牌指向不存在的节点等）抛出
`planner.PlannerError`。

## 形式化模型与算法

### 1. 旧令牌三分类

对节点 `v` 上的旧令牌，记 `L(v)` 为 `v` 子树的叶子集合，`A` 为获准叶集合。

- **过期令牌**：`expires_at <= now`。直接死亡，不覆盖任何叶子，也**不需要
  换代**（它已不能被接受），但仍出现在审计报告里。
- **未过期且安全**：`L(v) ⊆ A`。默认可复用。
- **未过期且越界**：`L(v) \ A ≠ ∅`。撤权后仍能打开未获准叶，必须通过节点
  换代使其失效。

### 2. 换代集合（第一目标：最小化）

换代只允许放在**本身持有未过期越界令牌的节点**上。在干净节点上换代不会
失效任何越界令牌，只会无谓地连累健康令牌，因此任何最优方案都不需要它。

记未过期越界令牌所在节点集合为 `U`。在节点 `u` 换代，会使 `u` 子树内
（含 `u` 自身）依赖该代密钥的全部旧令牌失效，即失效所有节点落在 `u`
子树中的旧令牌。因此问题等价于：用最少的 `U` 中节点，使 `U` 中每个节点
都落在某个换代节点的子树内。其唯一最小解就是 `U` 中的**最浅（topmost）
节点集合**——不含任何 `U` 中严格祖先的节点。嵌套的越界令牌因此只需换代
最上层那一个；互不相交的越界分支则各自换代。

换代后，落在任一换代节点子树内的**安全**旧令牌同样失效（题目要求的连带
失效）；子树之外的安全旧令牌不受影响，继续复用。

### 3. 新签令牌（第二目标：最小化）

称节点 `v` 为**安全节点**，若 `L(v) ⊆ A`。安全节点构成若干以"极大安全
节点"为根的连通块：极大安全节点的父节点不是安全节点（或它就是根）。
极大安全节点把获准叶集合划分成互不相交的区域，任何覆盖该区域内叶子的
节点令牌都必须位于该区域内部，故每个仍有未覆盖叶子的极大安全节点**至少**
需要一个新令牌；在该节点本身签发一个令牌即可覆盖整区，因此**恰好一个**
即最优，新签总数因此最小。

可复用旧令牌已经免费覆盖的叶子不再重复签发：若某极大安全节点的子树叶
已全部被复用令牌覆盖，则跳过该节点。因此新令牌 id（`new-k`）按前序遍历
中的极大安全节点位置编号，跳过被完全覆盖的节点时编号可能不连续，属正常
现象；令牌总数与最优性不受影响。

### 4. 密钥代次（generation）

所有旧令牌默认属于第 `0` 代。一次换代把对应节点及其子树依赖路径推进到
第 `1` 代：新令牌的 `generation` 为 `1`，当且仅当它所在节点到根的路径
经过某个换代节点；否则为 `0`。输出同时给出每个换代节点的
`from_generation` / `to_generation` 以及被该换代失效的令牌清单。

### 5. 逐叶授权表

对树中的**每一片叶子**输出一行：

| 字段 | 含义 |
| --- | --- |
| `leaf` / `authorized` | 叶子 id 与是否获准 |
| `covered_by_old` | 当前仍有效的复用旧令牌（必然只覆盖获准叶） |
| `covered_by_new` | 本次新签令牌 |
| `blocked_expired` | 曾覆盖该叶但已过期的旧令牌 |
| `blocked_rotated` | 曾覆盖该叶但因换代失效的旧令牌（含越界令牌与被连带失效的安全令牌） |

复核者无需信任规划器：对每一行检查
`authorized ⇔ (covered_by_old ∪ covered_by_new 非空)`，再对照
`old_token_report` 中每个令牌的 `covered_leaves` 即可逐叶独立验证。

## 输出结构

```json
{
  "summary": {
    "rotations": 1,
    "new_tokens": 1,
    "reused_tokens": 1,
    "authorized_leaf_count": 4
  },
  "rotations": [
    {
      "node": "a1",
      "from_generation": 0,
      "to_generation": 1,
      "invalidates_tokens": ["t-a1"]
    }
  ],
  "new_tokens": [
    {"token_id": "new-1", "node": "a11", "generation": 1, "covers": ["a11"]}
  ],
  "reused_tokens": [
    {"token_id": "t-b1", "node": "b1", "generation": 0, ...}
  ],
  "old_token_report": [
    {"token_id": "t-a1", "safe": false, "expired": false,
     "reusable": false, "invalidated_by": "a1", ...}
  ],
  "leaf_authorization": [
    {"leaf": "a11", "authorized": true,
     "covered_by_old": [], "covered_by_new": ["new-1"],
     "blocked_expired": [], "blocked_rotated": ["t-a1"]}
  ]
}
```

## 内置与测试级安全保证

`planner.plan()` 在返回前执行独立复核（`_verify`），任何违背都会抛出
`PlannerError`：

- 每个生效令牌（复用或新签）的覆盖集合是获准叶集合的子集——**不会多
  开放一个未获准叶**；
- 每片获准叶至少被一个生效令牌覆盖；
- 每个未过期越界令牌都恰好被某个换代节点失效；
- 过期令牌不触发换代，复用令牌不被标记为失效。

测试层面，`tests/test_planner.py` 除手构场景外，还包含一个与实现完全
独立的**暴力求解器**：它枚举所有换代子集、独立计算最少新签数，在 60 个
固定随机种子生成的小树上逐例核对规划器返回的 `(换代数, 新签数)` 字典序
最优性，同时复核逐叶授权表。

## 设计边界与假设

- 规划器只处理静态快照输入（树、授权、旧令牌、当前时刻），不模拟时间
  流逝后的会话状态。
- 树为单根有根树；输入被严格校验，多根、环、悬空引用一律拒绝。
- 所有遍历均为迭代实现，深树不受 Python 递归深度限制。
- 本实现仅含防御性访问控制逻辑与本地合成测试数据，不包含任何攻击、
  利用或规避检测代码。

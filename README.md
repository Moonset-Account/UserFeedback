# 在线强制对齐内核（Online Forced Alignment Kernel）

纯 Python 标准库实现的流式（在线）强制对齐内核。客户端在已知转写词元的前提下，
逐分片送入“每帧 × 各标签整数分数”，内核维护带全部同分最优路径的 Viterbi 格，
并只发布**此后不会改变的最长帧归属前缀**（稳定前缀）。支持分片重送幂等、
检查点恢复、终态同价分歧单列，以及与整段枚举的逐项对照。

- 运行环境：Python 3.11.6（仅使用标准库，无第三方依赖、无联网）
- 测试命令（在本仓库根目录执行）：

```bash
python3 -m unittest discover -s tests -v
```

最近一次实测：`Ran 33 tests ... OK`（4 个 `test_*.py` 模块，另有独立枚举预言机
`tests/oracle_ref.py`）。

---

## 1. 题面语义与实现对应

### 1.1 状态格

转写 `tokens = [t_0, ..., t_{n-1}]`，空白标签为 `blank`。状态序列固定为

```
[B0, t0, B1, t1, B2, ..., t_{n-1}, Bn]
```

共 `2n+1` 个状态，状态编号即数组下标：词元 `k` 永远是状态 `2k+1`，
其前后空白分别是 `2k` 与 `2k+2`。**两个连续同字词元即使标签/分数列相同，
也保留两个不同状态编号**（如 `["早","早"]` 的两个“早”是状态 `1` 与 `3`）。

### 1.2 每帧转移

相邻两帧之间，路径可以：

1. **停留**：`p -> p`；
2. **前进一格**：`p -> p+1`；
3. **跳过空白**：从词元 `k-1`（状态 `2k-1`）+2 跳到词元 `k`（状态 `2k+1`），
   当且仅当 `tokens[k] != tokens[k-1]`。

因此两个连续同字词（如同字连写 `["早","早"]`）的 `1 -> 3` 跳边被禁止，
路径必须显式经过中间空白状态 `2`（至少占一帧）。

### 1.3 同分最优路径与稳定前缀发布

每处理完 `f` 帧（全局帧索引 `0..f-1`）：

1. 做整数精确的 Viterbi DP，`best[t][p]` 与 `preds[t][p]`（所有并列最大的
   前驱状态）共同构成“全部同分最高路径”的 DAG，不使用浮点。
2. 计算每个状态 `p` 到两个合法终态（末词 `2n-1`、末空白 `2n`）的最短所需
   帧数 `dist[p]`（按转移图反向 DP，含同词禁跳约束）。
3. 题面要求每个请求给出总帧数 `T`，剩余 `T-f` 帧内走不到终点的当前状态
   （`dist[p] > T-f`）**不进入共识集合**，不能继续阻挡发布。
4. 对每个仍可抵达终点的当前状态，保留其全部同分最高路径；在最优 DAG 上反向
   标记这些候选所覆盖的节点，得到每一帧在“所有候选历史的并集”中可能归属的
   状态集合。发布长度 `L` 为从第 0 帧起连续“每帧只有唯一状态”的最长前缀；
   第 `L` 帧即为第一个跨路径分歧帧。状态编号粒度保证同标签不同词位置不会被
   合并。该前缀随帧到达单调不减（新增最优路径的旧前缀必落在旧候选并集内）。
5. 每次发布以“事件增量”记录新锁定的帧区间 `[old_L, L)`，区间两两不交、
   连续覆盖已锁定前缀，因此任何帧只会被发布一次。

### 1.4 流结束与同价分歧

`finish()` 要求 `T` 帧连续前缀到齐，只取两个合法终态
`(末词状态 2n-1, 末空白状态 2n)`：

- `best_score = max(两个终态的最优分)`；
- 所有达到 `best_score` 的终态构成 `winning_terminals`；两个终态同价时
  `terminal_tie=True`；
- 在**全局最优完整路径集合**上计算共同前缀 `committed_frames`，并把每个存在
  分歧的帧列为 `TiePoint(frame, alternatives=[StateAlternative(...)])`，
  即“单列同价分歧”；
- 同时给出最优路径总数（DAG 计数，任意精度整数）、一条规范最优路径
  `best_path` 与每个词元在该路径上的帧区间 `token_spans`。

注意区分两个视图：流式 `Publication` 的共识覆盖“所有仍 viable 的当前状态各自
最优历史”（在线保守承诺，可能偏短）；`FinalAlignment` 是流末在两个合法终态中
取全局最优后的权威结果与全部分歧。测试对两者分别用独立预言机核对。

### 1.5 分片重送与检查点恢复

- `feed_frames(frames, start=..., shard_id=...)`：`start` 是该分片首帧的全局
  下标；按全局帧下标去重（已处理的帧逐帧跳过），`shard_id` 命中已见分片则
  整体 no-op 并返回 `duplicate=True`。
- `checkpoint()` 返回 JSON 安全的纯字典（帧分数、词元、空白、标签、总帧数、
  已见分片、已发布游标、发布事件）；`restore(cp)` / `restore_json(text)` /
  `write_checkpoint(path)` / `read_checkpoint(path)` 可重建内核。恢复后重送
  旧分片不会产生新事件，继续送新分片得到的事件流与“不间断运行”逐字节一致
  （测试中做了完整对照）。

---

## 2. 公开 API

包名 `online_forced_align`，主要导出：

| 名称 | 说明 |
| --- | --- |
| `OnlineForcedAligner(tokens, blank, total_frames, labels=None)` | 在线内核。`tokens` 为词元标签序列（可为字符串/整数等可哈希 JSON 标量）；`blank` 为空白标签；`total_frames=T`；`labels` 为分数列顺序，缺省时按 `[blank, *tokens]` 去重构造。 |
| `aligner.feed_frames(frames, *, start=None, shard_id=None) -> Publication` | 送入一个分片；每帧可为 `{label: int}` 映射或与 `labels` 对齐的整数序列。返回当前稳定前缀发布。 |
| `aligner.push(frame, frame_index=None, shard_id=None) -> Publication` | 单帧便捷入口。 |
| `aligner.current_publication() -> Publication` | 不追加事件地重算当前发布（恢复后轮询用）。 |
| `aligner.finish() -> FinalAlignment` | 流末权威对齐与同价分歧；帧未到齐抛 `IncompleteStreamError`。 |
| `aligner.checkpoint() / restore(cp) / checkpoint_json() / restore_json(s) / write_checkpoint(path) / read_checkpoint(path)` | 检查点与恢复。 |
| `aligner.events` / `aligner.announced_frames()` / `aligner.published_assignments()` | 发布事件日志、已发布帧数、帧→归属映射（重复帧会显式报错）。 |
| `Publication` | `committed_frames`、`locked_states`（每锁定帧的状态号）、`locked_assignments`、`token_locks`（每个词元的锁定帧 `frames/start_frame/end_frame/run_open`）、`candidate_states`、`first_divergent_frame`、`newly_locked_frames`、`duplicate` 等。 |
| `FinalAlignment` | `best_score`、`terminal_scores`、`winning_terminals`、`terminal_tie`、`committed_frames`、`tie_points`、`optimal_path_count`、`best_path`、`token_spans`。 |
| `align_full(tokens, frames, blank, labels=None) -> FinalAlignment` | 一次性喂入整段的便捷函数。 |
| `build_states / skip_legal / legal_successors / legal_predecessors / terminal_state_ids / shortest_distances / normalize_frame / forward_dp / compute_consensus / enumerate_all_paths` | 图与 DP 的低层/参考工具。`enumerate_all_paths` 是指数级暴力枚举，仅供小样本核对。 |

### 最小示例

```python
from online_forced_align import OnlineForcedAligner

tokens = ["你", "好"]
blank = "<blank>"
labels = ["<blank>", "你", "好"]          # 分数列顺序
T = 6

aligner = OnlineForcedAligner(tokens, blank, T, labels=labels)

# 分片可以是 dict 帧，也可以是按 labels 对齐的整数序列；start 为全局帧下标
pub = aligner.feed_frames(
    [{"<blank>": 0, "你": 1, "好": 0},
     {"<blank>": 0, "你": 5, "好": 0}],
    start=0, shard_id="shard-0",
)
print(pub.committed_frames, pub.locked_states)

pub = aligner.feed_frames(
    [[1, 4, 1], [0, 0, 6], [1, 0, 5], [3, 0, 0]],
    start=2, shard_id="shard-1",
)

final = aligner.finish()
print(final.best_score, final.best_path)          # 24 (1,1,1,3,3,4)
print(final.terminal_tie, final.tie_points)       # False ()
print([(s.token_index, s.frames) for s in final.token_spans])
# [(0, (0, 1, 2)), (1, (3, 4))]
```

检查点恢复 + 重送：

```python
cp = aligner.checkpoint()                 # JSON-safe dict
restored = OnlineForcedAligner.restore(cp)
restored.feed_frames(old_shard, start=0, shard_id="shard-0")  # 重复，no-op
```

---

## 3. 测试与验证范围

测试位于 `tests/`，运行：

```bash
python3 -m unittest discover -s tests -v
```

- `tests/test_graph_rules.py`：状态格插入位置、同词双编号、跳边合法/禁止、
  最短所需帧数（同词链 `[3,2,1,0,0]` vs 异词可跳 `[2,1,1,0,0]`）、
  总帧数低于最小值拒绝、dict/序列帧等价、宽度/缺标签/浮点分数防御。
- `tests/test_streaming_oracle.py`：核心交叉验证。`tests/oracle_ref.py` 是
  **不导入内核**、直接按题面重写的暴力枚举预言机（枚举全部合法路径与全部同分
  路径）。包含：
  - **题面指定样例**：`tokens=["早","早"]`、`blank="<B>"`、`T=6`，
    分数矩阵
    `[[0,5],[0,4],[3,3],[4,2],[1,6],[2,1]]`。第 2 帧在“停在第一个‘早’
    （状态 1）”与“进入中间空白（状态 2）”之间平分；逐帧单帧分片的锁定长度
    实测序列为 `[0,0,0,1,2,2]`，每一步的候选状态集与锁定前缀均与预言机一致；
    整段枚举得到最优分 `24`、恰好两条全局最优路径
    `(1,1,2,2,3,4)` 与 `(1,1,1,2,3,4)`，中段分歧点为 frame 2 的状态
    `{1,2}`，且两条路径都不含被禁止的 `1->3` 同词跳空。
  - **终态同价**：`["x"]` 与 `[[0,3],[0,3],[3,3]]`，末词状态 1 与末空白
    状态 2 同价 `9`，`terminal_tie=True`，分歧帧为 frame 2，两条最优路径
    `(1,1,1)`、`(1,1,2)` 与枚举一致。
  - **可达性剪枝**：`["a","b"]`、`T=4`，前 3 帧把状态 0（始终停在首空白，
    累计 200 分）推成高分但 `dist[0]=2 > 剩余 1 帧`；内核在 `f=3` 的候选集
    为 `(1,2,3,4)` 并锁定 frame 0=状态 1（`L=1`）；对照未剪枝共识 `L=0`
    （frame 0 可能为状态 0 或 1），证明该死状态不再阻挡发布；续送末帧后
    最终结果与整段枚举一致。
  - **16 个确定性随机合成用例**（固定种子 `20261202`，词元池含重复同词、
    负分/小整数分、dict 与序列两种帧、单帧与随机粗分片交错）：每个分片边界
    都核对锁定长度、候选集、锁定状态前缀；流末核对最优分、获胜终态、最优路径
    数、全局共同前缀、所有分歧帧与规范路径归属。该批用例特征实测：4 例含相邻
    同词、2 例终态同价、4 例存在平分帧、8 例使用 dict 帧、9 例为单帧分片，
    单例最多 5 条并列最优路径。
- `tests/test_dedup_checkpoint.py`：已知 `shard_id` 重送 no-op；按全局下标
  的分片/重叠重送逐帧去重；检查点字典与 JSON 文件往返；“检查点后重送最后
  分片”和“检查点后重送在途分片”两种恢复流程的事件流与不间断运行完全一致，
  事件区间连续不交、每帧仅发布一次；恢复后完成的 `FinalAlignment` 与枚举
  一致；非法检查点格式/JSON 报错；整数标签的 JSON 安全往返。
- `tests/test_public_api.py`：README 示例端到端、`align_full`、未到齐调用
  `finish()` 抛错、枚举工具、`TokenLock` 同词位置编号。

实测结果（本工作区，Python 3.11.6）：

```
$ python3 -m unittest discover -s tests -v
...
Ran 33 tests in 0.026s

OK
```

### 验证边界（如实说明）

- 全部数据为本地合成整数分数，未使用真实声学模型/音频，未访问网络或任何真实
  目标，未安装任何依赖。
- 交叉验证的“整段枚举”是小规模（`T ≤ 9`）参考实现，指数复杂度，仅用于
  测试与 `enumerate_all_paths` 工具；内核线上路径是 `O(T·(2n+1)·3)` 的
  DP/DAG，不做指数枚举。
- 内核实现的是题面规定的防御性对齐判断与发布协议，不包含任何声学模型、
  网络服务或攻击/利用逻辑。

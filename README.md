# 外存多带归并调度器与断电恢复回放器

用 Python 3.11.6 实现。输入是若干条**已各自有序**的小段（run）分布在最多 4 条
顺序读写带上；目标是在可行方案中按字典序最小化

1. **复制总字节数**（`copy_bytes`），再
2. **输出带装载次数**（`load_count`，即换输出带/回卷的次数）。

程序返回计划、每步之后的段目录、结果顺序，并把"全机没有空带"与
"存在空带但无法完成归并"区分为两种失败原因。回放器可以在任意字节写入、
fence 之后、commit 之后断电，并从中断处恢复，不重复同键记录。

## 公开 API

```python
from tape_merge import plan_merge, plan_tapes, Replayer, replay_until_quiescent
from tape_merge import validate_plan, brute_force_best, load
```

### `plan_merge(segments, tape_count=4, read_only=()) -> Plan`

- `segments: Sequence[Segment]`，每个 `Segment(tape, position, size, records)`：
  - `tape` 0..tape_count-1；`position` 是该带上段的顺序（必须 0..n-1 连续）；
  - `size` 为字节数（复制成本）；`records: tuple[Record, ...]` 已按
    `(key, seq)` 升序；
  - `Record(key, seq)`，`seq` 是记录在原输入中的全局序号，必须唯一，
    用作等键时的稳定次序。
- `read_only`：只能读、不能写的带号。其余带可读可写。
- 上限：至多 4 条带、至多 8 段；超限抛 `PlanError`。
- 返回 `Plan`（见下）。

### `plan_tapes(tapes, tape_count=None, read_only=()) -> Plan`

便捷封装，`tapes[t]` 是该带上的段列表，每段是 `[(key, seq), ...]`，
段字节数默认等于记录数。

### `Plan` 关键字段

| 字段 | 含义 |
| --- | --- |
| `result` | `"ok"` / `"no_empty_tape"` / `"no_plan"` |
| `detail` | 人类可读说明 |
| `infeasibility` | `Infeasibility(kind, detail, empty_tape, empty_writable)` |
| `evaluation` | `Evaluation(copy_bytes, load_count)`，字典序目标 |
| `steps` | 每个归并步：输入 `(tape, position, uid)` 列表、输出带/位置/uid、字节数、`catalog_after` 段目录 |
| `passes` | 同一条输出带上连续接收的多个合成段（一次装载） |
| `final_catalog` | 结束时仅剩的一段 |
| `result_tape` | 该段所在带（即结果带） |
| `result_records` | 结果顺序（`Record` 序列） |
| `initial_segment_count` / `final_segment_count` | 8 → 1 |
| `as_dict()` | 可直接 JSON 序列化的完整计划 |

### `Replayer(plan, root, crash_at_write=None, crash_after_fence=None, crash_after_commit=None)`

- `run()` 幂等：正常跑完返回 `ReplayResult`；注入故障时抛
  `CrashInjected`，再次调用同一个/新的 `Replayer` 即从 journal 恢复。
- `replay_until_quiescent(plan, root, faults=[...])` 依次注入多次故障，
  最后干净跑完，返回 `(ReplayResult, log)`。
- `ReplayResult` 字段：`output`、`result_seqs`、`bytes_written`、
  `duplicate_seqs`（恒为空）、`resumes`、`adopted_records`、
  `discarded_bytes`、`records_written`、`journal_final`。

### `validate_plan(plan)` / `brute_force_best(segments, tape_count, read_only)`

独立于求解器的规则复算器与穷举最优解，供测试对拍与 `verify` 子命令使用。

## 调度规则（实现所依据的语义）

0. **位置编码**：段位置是该带上的**绝对槽位**（从 0 起单调递增，读走或写下都
   占用一个槽位），而不是"当前绕带内的相对序号"。这样同一带在不同 pass 里
   写下的段不会重名，`catalog_after` 中的 `(tape, position)` 始终唯一；
   输入的 `position` 也必须按此约定给成 0..n-1。

1. **每次选空带作输出**：一个 pass 装载到一条当时为空的带；该带可连续接收
   多个合成段，换输出带必须重新装载，`load_count += 1`。
2. **至少两条输入带**：每步从 ≥2 条不同输入带各取**队首一段**稳定归并；
   `catalog_after` 反映步后每条带上剩余的段。
3. **未读完输入的带不能改为输出**：只有该带剩余段为 0（空带）时才能装载。
   因此 3 带、4 带情形下搜索会自然发现"带数不够"的不可行。
4. **只剩一段即结果**：若全机只剩一段，它所在带就是结果带，
   不再为统一出口额外抄一遍（`copy_bytes` 不包含该"最后一次"）。
5. **段写到一半断电**：写记录 → fence → 原子提交 journal（输入记录游标 +
   输出字节位置）。恢复时：
   - 已持久化的完整记录被**采纳**而非重写（fence 后、commit 前断电）；
   - 撕裂尾记录被截断回上一记录边界；
   - 从确认游标续写，任何记录都不会写两次，最终输出无重复 `seq`。

## 运行方法

```bash
# 全部单元测试（本地合成数据，无网络、不装依赖）
python3 -m unittest discover -s tests -v

# 规划
python3 -m tape_merge plan examples/basic.json
python3 -m tape_merge plan examples/multi_pass.json --json

# 独立复核：规则复算 + 穷举最优解对比
python3 -m tape_merge verify examples/multi_pass.json

# 回放，含断电注入
python3 -m tape_merge replay examples/basic.json --out var/run1
python3 -m tape_merge replay examples/basic.json --out var/run2 --crash-at-write 3
```

## 验证范围（均为本地合成数据实测）

- **最优性对拍**：`tests/test_planner.py` 对 180 个随机用例（1–8 段、
  2–4 带、含只读带、随机字节数）逐一比较 `plan_merge` 与
  `brute_force_best`，并 `validate_plan` 复算；另有 120 例（5–8 段、
  3–4 带）对拍，全部一致（开发时另行跑过 300–900 例随机对拍）。
- **边界**：
  - 单段 → 0 字节、0 装载，结果带即原带（含只读带上的单段）；
  - 全机无空带 → `no_empty_tape`；
  - 有空带但空带全为只读 → `no_plan`；
  - 有空带但只有一条带含段 → `no_plan`；
  - 有空带、唯一可写输出带且只读带段数过多 → `no_plan`；
  - 3 带放 4 段（2+2，最后两段落在同一条带）→ `no_plan`，
    同输入换 4 带可行（同一带上的两段不能互为输入，已固化断言）；
  - 超 4 带或超 8 段、越界只读带号 → `PlanError`。
- **最优性下界**：分支定界用 `sum(sizes) - max(sizes)` 作为剩余字节下界
  （允许恰好一段不做最终复制），已用 500+300 例随机对拍确认不会剪掉最优解。
- **交错情况**：同一输出带连续接收多组合成段（`passes` 中
  `len(groups) >= 2` 的用例被显式断言）；同一带多段只能逐段读；
  只读带只能做输入。
- **目标优先级**：存在"3 次装载 43 字节"与"4 次装载 39 字节"两种方案时，
  求解器选择 (39, 4)，证明先最小化字节。
- **断电恢复**：对 4 步/3 pass 的 8 段计划，`crash_at_write` 扫 1..8、
  `crash_after_fence` 扫 1..8、`crash_after_commit` 扫 1..20，逐一断言
  结果顺序等于计划且 `duplicate_seqs == ()`；另有多次故障叠加
  （3/5/8 次连续断电）与 43 个随机可行计划的随机断电点测试，全部通过。
  撕裂尾被截断、fence 后未 commit 的记录被采纳也有单独断言。
- **CLI**：`plan`（文本/JSON）、`verify`（规则+最优）、`replay`
  （正常/断电/拒绝不可行计划）均有子进程级测试。

未覆盖/说明：

- 只实现了题面规定的防御性检查；不做任何真实目标访问。
- `Plan` 的段字节数是成本模型输入，不模拟真实物理带长或回卷时间；
  装载次数的成本口径为"每次换输出带 = 1 次装载"。
- 求解器是指数搜索 + 分支定界；在声明的 4 带/8 段上限内实测最坏约
  24 ms，超出上限按契约直接拒绝。

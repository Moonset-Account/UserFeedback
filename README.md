# set_reconcile —— 双方本地调用的集合核对模块

两家机构各自持有一份名单，只想知道**自己名单里的哪些记录也出现在对方名单中**。
本仓库实现题面规定的交换幂（commutative exponentiation）集合核对协议：

- 样例给出素数 `p`、互不相同的非零标识代表值，以及双方各自与群阶 `p-1`
  互素的私有指数；
- 每方先把**本方去重后的代表值**取幂并打乱，线上只交换一份代表值
  （同一标识的多行不重复上网）；
- 收到对方批次后再取一次本方幂，回包携带该批的**一次性回执号**；
- 两个批次交叉传输、首批回包重复送达时，双方仍各自恢复自己那一批的交集，
  并在本地恢复命中标识对应的**全部原行号**；
- 双方各能看到的消息可通过 `Mailbox.views()` 单独列出；明文标识、私有指数、
  本方行号只存在于持有方的 `Party` 实例中，不进入任何线上消息。

仅使用 Python 3.11 标准库，无第三方依赖、无网络代码。

## 目录结构

```
.
├── reconcile.py              # 根目录兼容入口：import reconcile 即公开 API
├── set_reconcile/            # 公开模块（包）
│   ├── __init__.py           # 导出公开 API
│   └── protocol.py           # 协议、消息类型、Party、Mailbox、驱动
├── tests/
│   ├── test_protocol.py      # 校验、手算密码学、回执去重、视图与隐私
│   └── test_scenarios.py     # 场景矩阵、交叉/重复、边界、120 组随机属性测试
├── examples/
│   ├── demo.py               # 可复现的本地合成端到端演示
│   └── sample_transcript.json# demo 生成的双方消息转录（确定性种子）
└── README.md
```

## 运行方法

环境：macOS / Python **3.11.6**（`python3 --version` 实测），仅标准库。
在仓库根目录执行：

```bash
# 题面要求的测试命令（25 个测试方法，全部通过）
python3 -m unittest discover -s tests -v

# 端到端合成演示：打印双方可见消息清单与恢复结果，并写出 JSON 转录
python3 examples/demo.py
```

测试与演示都只使用本地合成数据与进程内传输，不访问网络、不读取凭据、
不安装任何依赖。

## 协议与消息时序

设素数为 `p`，群阶 `n = p - 1`；A 的私有指数为 `a`、B 为 `b`，满足
`gcd(a, n) = gcd(b, n) = 1`。标识 `x` 的代表值是 `1..p-1` 中互不相同的
整数；同一标识可对应多个本地行号。

| 步骤 | 方向 | 消息 | 内容（均为盲化值/标识号） |
|---|---|---|---|
| 1 | A → B | `FirstBatch(batch_id=BA, items=[xᵃ mod p] 打乱)` | A 每个去重代表值一个盲化值 |
| 1 | B → A | `FirstBatch(batch_id=BB, items=[yᵇ mod p] 打乱)` | B 每个去重代表值一个盲化值 |
| 2 | B → A? 见下 | `ReplyBatch(receipt_id=RB, ref_batch_id=BA, items=[(xᵃ)ᵇ])` | B 对 A 首批二次取幂，**顺序与 BA 对齐** |
| 2 | A → B | `ReplyBatch(receipt_id=RA, ref_batch_id=BB, items=[(yᵇ)ᵃ])` | A 对 B 首批二次取幂，**顺序与 BB 对齐** |

两个首批可交叉到达（谁先投递都行）；回包也可乱序、可重复投递。

核对（以 A 为例）：A 收到 `RB` 后，用 `a` 在模 `n` 下的逆元剥掉本方层：

```
RB[i]^(a⁻¹ mod n) = (x_i^(a·b))^(a⁻¹) ≡ x_i^b (mod p)
```

再与 B 首批中的 `y_j^b` 集合比较。因为 `gcd(b, n)=1`，映射 `v↦v^b`
是该乘法群上的置换，故 `x_i^b = y_j^b ⇔ x_i = y_j`。回包与 A 自己发出的
`BA` 按位置一一对齐（第二阶段**保留收到批次的顺序**，首批的打乱顺序与
位置→代表值映射只保存在发送方本地），命中位置即可映射回 A 的明文代表值，
再从本地 `代表值 → 行号元组` 取出全部原行号。B 侧完全对称。

**一次性回执**：每个 `ReplyBatch` 带处理方新生成的 `receipt_id`；接收方
按回执号缓存核对结果，同一回包重复送达时只核对一次，重复调用返回相同
命中并标记 `duplicate=True`。同一 `batch_id` 的首批重复到达时，
`receive_first_batch` 幂等返回同一条回包（同一回执号）。

## 双方各能看到的消息

`Mailbox` 是可脚本化的进程内传输与台账：`post` 登记信封，`deliver` /
`redeliver` 记录每一次投递尝试。`Mailbox.views()` 返回
`{机构id: PartyView}`，每个 `PartyView` 单独包含：

- `sent`：本方发出的消息（每条一个 `MessageRecord`，负载为纯数据字典）；
- `received`：本方收到的**每次投递**记录——重复送达的回包会出现两条
  `attempt=1/2`、`receipt_id` 与负载相同的记录；
- `messages`：两者合并；`format_view` / `format_views` 可直接打印清单；
- `MessageRecord.to_dict()` 给出可 JSON 序列化的结构
  （`examples/sample_transcript.json` 即此结构）。

实测演示中 A 的视图（种子 `20261203/20261204`，`p=101`，交叉+双重复）：

```
=== 机构 A 可见消息 ===
-- 本方发出 2 条 --
  [1] A -> B first_batch (batch_id=A-batch-0001-2cc39122e545e4ef; prime=101)
      items[3]=[24, 18, 8]
  [3] A -> B reply_batch (receipt_id=A-receipt-0002-456257924f6f0184; ref_batch_id=B-batch-0001-5a486531020173e0; prime=101)
      items[3]=[16, 48, 23]
-- 本方收到 3 次投递 --
  [2] B -> A first_batch (batch_id=B-batch-0001-5a486531020173e0; prime=101)
      items[3]=[52, 29, 45]
  [4] B -> A reply_batch (receipt_id=B-receipt-0002-3440b0841534f73a; ref_batch_id=A-batch-0001-2cc39122e545e4ef; prime=101)
      items[3]=[16, 48, 89]
  [4] B -> A reply_batch (...同一回执... ) items[3]=[16, 48, 89]（重复投递 attempt=2）
```

B 的视图对称（见演示完整输出与 `examples/sample_transcript.json`）。
演示核对结果：

```
A 命中代表值: (5, 11)
A 恢复的全部行号: (2001, 2002, 2003, 3001)
  A 代表值 5 -> 行号 (2001, 2002, 2003)
  A 代表值 11 -> 行号 (3001,)
B 命中代表值: (5, 11)
B 恢复的全部行号: (7, 8, 9)
  B 代表值 5 -> 行号 (7, 8)
  B 代表值 11 -> 行号 (9,)
演示自检通过：双方交集与行号均符合朴素集合交集预期。
```

## 公开 API

### `Party(party_id, prime, exponent, records, *, rng=None, token_prefix=None)`

机构本地参与方。构造时执行题面前提校验：`prime` 必须是素数（内置确定性
Miller-Rabin，64 位内确定性正确）；`exponent` 必须与 `prime-1` 互素；
代表值必须是 `1 <= v < prime` 的整数；记录支持两种形式：

```python
records = {202: [2020, 2021], 404: [4040]}     # {代表值: 行号序列}，行号也可直接写单个整数
records = [(202, 2020), (202, 2021), (404, 4040)]  # 或 (代表值, 行号) 序列
```

同一代表值的多行自动合并；`rng` 传入 `random.Random(seed)` 可让打乱与
一次性号完全可复现（默认系统熵）。

三个协议方法：

- `prepare_first_batch() -> FirstBatch`：本方代表值取幂 + 打乱，返回首批；
  位置→代表值映射保存在本对象。
- `receive_first_batch(batch: FirstBatch) -> ReplyBatch`：校验消息，对收到的
  盲化值逐元素再取本方幂（保持顺序），生成一次性回执号；首批 id 重复时
  幂等返回同一回包。
- `receive_reply(reply: ReplyBatch) -> ReconciliationResult`：按回执号去重，
  对齐位置、剥层比对，返回本地命中与全部行号；重复回执返回 `duplicate=True`
  的同结果。

只读本地状态：`party_id`、`prime`、`exponent`（私有，仅持有方）、
`records`（只读映射）、`representative_count`（去重代表数）、
`row_count`（行数）、`seen_receipt_ids`、`processed_batch_ids`。

### 消息与结果类型

- `FirstBatch(batch_id, sender, prime, items: tuple[int, ...])`
- `ReplyBatch(receipt_id, sender, ref_batch_id, prime, items: tuple[int, ...])`
- `Hit(representative, row_numbers)`；
  `ReconciliationResult(party_id, receipt_id, ref_batch_id, hits, duplicate)`，
  便捷属性 `matched_representatives`、`row_numbers`（升序去重）、
  `rows_for(representative)`。
- `message_to_dict(msg)` / `message_from_dict(dict)`：消息与 JSON 之间转换，
  便于接真实传输层；测试覆盖 JSON 往返。

### 传输与驱动

- `Mailbox()`：`post(message, *, sender, recipient) -> Envelope`、
  `deliver(envelope) -> DeliveryEvent`、`redeliver(envelope)`（重复投递）、
  `envelopes`、`events`、`delivery_count(envelope_id)`、
  `view(party_id) -> PartyView`、`views() -> dict[str, PartyView]`。
- `drive_reconciliation(party_a, party_b, *, mailbox=None,
  cross_first_batches=False, cross_replies=False,
  duplicate_replies=()) -> ReconciliationRun`：按题面时序驱动；
  `duplicate_replies` 可取 `"reply_to_a"`（B→A 的回包）、
  `"reply_to_b"`（A→B 的回包）、`"both"`。
- `reconcile(*, prime, records_a, records_b, exponent_a, exponent_b,
  party_a_id="A", party_b_id="B", rng=None, ...)`：一键构造双方并运行，
  返回 `ReconciliationRun`（含 `result_a/result_b`、`calls_a/calls_b`、
  `mailbox`、`views`）。
- 辅助：`is_prime(n)`、`normalize_records(records, prime)`、
  `format_view(view)` / `format_views(views)`。
- 异常：`ReconcileError`，下分 `InvalidParameterError`（构造参数不满足
  题面前提）与 `InvalidMessageError`（消息/关联不合法）。

### 接入真实部署

`Mailbox` 只是本地验证用的进程内传输台账；两个机构各自在本地构造 `Party`
后，把 `prepare_first_batch()` / `receive_first_batch()` 返回的消息经
`message_to_dict` + JSON 发给对方，对端用 `message_from_dict` 还原后调用
对应方法，再把回包发回；最后 `receive_reply` 即得本地结果。重复投递由
`receipt_id` 幂等吸收，乱序与交叉不影响结果（每方只依赖自己的已发批次与
收到的对方首批）。

## 验证范围与实测证据

实测命令（本工作区，Python 3.11.6）：

```bash
$ python3 --version
Python 3.11.6
$ python3 -m unittest discover -s tests -v
...
----------------------------------------------------------------------
Ran 25 tests in 0.035s

OK
```

25 个测试方法全部通过，覆盖题面要求与边界：

1. **正常多行动态**（`test_protocol` / `test_scenarios` 主场景，
   `p=2^61-1`，指数 17/23）：A 四个代表、9 行，B 四个代表、4 行；
   交集代表 `{202,404}`，A 恢复行 `(2020,2021,4040,4041,4042)`，
   B 恢复行 `(20,21,40)`，与朴素集合交集逐行一致。
2. **手算密码学**（`p=101`，`a=3,b=7`）：断言 `5^7≡52`、
   `(5^3)^7≡(5^7)^3≡16`、`3^{-1} mod 100 = 67`、`16^67≡52`，
   并逐位置断言二次幂与顺序对齐、JSON 往返后结果不变。
3. **交叉与重复交错**：
   - 16 组合矩阵（首批交叉 × 回包交叉 × 无/重复 A 回包/重复 B 回包/
     双重复）全部得到相同交集与行号，并断言调用次数与 `duplicate` 标记；
   - 手动接线用中文机构名验证“B 首批先到 A → A 先回包 → A 首批后到 B
     → B 回包 → 两个回包各重复一次”的完整时序，核对投递台账
     `attempt` 与 `delivery_count`。
4. **一次性回执**：同一回包第二次 `receive_reply` 返回相同命中且
   `duplicate=True`，`seen_receipt_ids` 每方仅一个；同一首批重复处理
   返回同一回包对象。
5. **边界**：双方空名单、仅一方空、单标识单行、全部重叠且每标识多行、
   全部不交、一个标识对应 5 行（线上仅 1 个盲化值）。
6. **随机合成属性测试**：120 组随机名单（`p=1000003`）、随机互素指数、
   随机交叉/重复开关，每组对照朴素交集与本地行映射，断言代表集合、
   聚合行号、每个 `Hit.row_numbers` 全部一致。
7. **隐私与消息分列**：
   - 结构断言线上消息字段恰好为
     `{batch_id, sender, prime, items, receipt_id, ref_batch_id}`；
   - 递归扫描全部线上负载的整数值，确认不出现任何一方的明文代表值、
     行号或私有指数（大素数下盲化残差为 61 位）；
   - 断言 A 视图收到的消息全部来自 B、B 反之，重复投递以不同 `attempt`
     同回执号出现；`format_views` 文本包含双方分节与“重复投递”标注。
8. **输入防御**：合数素数、不互素指数（如 `p=101,e=2`）、零/越界代表值、
   非法行号、素数不一致、未知 `ref_batch_id`、自发自收等均抛出
   `InvalidParameterError` / `InvalidMessageError`。
9. **可复现性**：相同种子的 `random.Random` 产出完全相同的打乱顺序与
   一次性号。

演示脚本 `python3 examples/demo.py` 实测退出码 0，内置断言通过，并写出
`examples/sample_transcript.json`（双方各 5 条视图记录：2 条发出 +
3 次收到投递）。

### 如实说明的局限

- 所有验证均为**本地合成数据 + 进程内 `Mailbox`**；按任务约束未进行任何
  真实网络传输或联网验证。
- 本模块精确实现题面描述的交换幂核对流程与防御性输入/消息校验，未引入
  题面之外的密码学加固（如哈希到群、防重放会话绑定等）；若用于真实生产
  系统，应另行评估协议的安全模型与工程加固。
- 隐私结论的实测证据是“消息结构与负载数值扫描不含敏感字段/取值”以及
  协议代数正确性；不构成对该协议的形式化安全证明。

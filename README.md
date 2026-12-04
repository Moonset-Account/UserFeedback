# 确切分数版块式投机采样解码器（Exact-Rational Block Speculative Decoder）

用 Python 3.11.6、仅依赖标准库（`fractions` / `json` / `dataclasses` /
`unittest`）实现题面要求的块解码器与小树精确概率核对入口。所有概率、随机数、
比较与权重均为 `fractions.Fraction` 精确有理数运算，不使用浮点、不联网、
不安装依赖。

## 1. 题面语义与实现对应

推理服务比较“单词元采样”与“块式投机采样”。本仓库实现题面规定的确切分数版本：

- 输入两棵小的条件词元概率树 `TokenTree(target, tables)` 与
  `TokenTree(draft, tables)`：`tables` 是
  `前缀 tuple[int, ...] -> {词元 int: Fraction 概率}`；每个节点概率非负且
  **精确求和为 1**，显式零概率条目会被保留。
- 草稿块长 `draft_len=K`、终止词 `terminator`（一个普通整数词元 id，可出现在
  分布中，也可在某些节点概率为 0）。
- 四个**按用途独立**的有理随机数带 `Tapes(draft, accept, correct, bonus)`，
  每条带是一列 `[0,1)` 的 `Fraction`  draws，各有独立游标：
  - `draft`：每个槽位按草稿分布做精确逆 CDF 提案；
  - `accept`：每次接受判定的均匀随机数 `u`；
  - `correct`：首次拒绝后从“目标 − 草稿”正残差重采；
  - `bonus`：整块 K 个草稿全部通过后，从目标树再采一个词。
- 块内逐槽交错执行：提案草稿词 `d ~ q_draft(·|c)` → 以精确比值判定
  `u <= p_target(d|c) / q_draft(d|c)`，代码写成无除法的精确不等式
  `u * q_draft <= p_target`（等号按“接受”处理，见 §5 边界约定）。
  - 接受：输出该词；若等于终止词则整段提前终止；否则进入下一槽。
  - **首次拒绝**：计算正残差 `r(t)=max(p_target(t|c)-q_draft(t|c), 0)`，
    用 `correct` 带对未归一化残差做精确逆 CDF 采一个纠正词，输出后本块结束。
  - K 个草稿全部接受且未遇终止词：用 `bonus` 带在
    `c + K 个已接受草稿` 前缀上从目标树采一个奖励词，输出后本块结束。
- 多块循环直到终止词或 `max_tokens` 硬上限；`max_tokens` 在**每次单词发射后**
  检查，不会越界。
- 输出 `DecodeResult`：`tokens`（词序，含终止词）、`visits`（实际访问的前缀
  与树/用途/槽位，按访问顺序）、`cursors`（四条带的最终游标）、
  `phase/stop_reason/blocks`。
- 状态机把每个决定拆成独立方法 `draft_next / verify_pending / correct / bonus`
  与 `step()`；`snapshot()` 得到 JSON 安全的 `Checkpoint`（含已输出词、访问
  日志、块内进度、pending/rejection 决定与**四条带游标**），`restore()` 恢复
  全部状态并把带游标回退到保存位置；也可用 `save_checkpoint/load_checkpoint`
  写 JSON 文件。因此**块中任意决定之后都能保存并精确恢复续跑**。

## 2. 目录结构

```
block_decoder/
  rational.py      # Fraction 工具：精确逆 CDF、接受不等式、正残差/残差采样
  trees.py         # TokenTree（精确条件概率树、校验、MissingPrefixError）
  tapes.py         # RationalTape / Tapes（四条独立有理带、游标、合成带/网格带）
  decoder.py       # BlockDecoder 状态机、Visit/决定事件、Checkpoint、DecodeResult、decode()
  exact_check.py   # 全分支加权的精确分布核对入口 + CLI（python -m block_decoder）
  synthetic.py     # 本地确定性合成树/合成带（complete_tree / paired_synthetic_trees）
tests/
  support.py                        # 共享的精确手工夹具与断言辅助
  test_trees_tapes_math.py          # 树/带/精确数学原语与边界
  test_decoder_hand.py              # 手算场景 + 16 个有理网格脚本 exhaustive 交叉核对
  test_checkpoint.py                # 任意决定点快照/恢复/JSON 文件/交错独立带
  test_exact_check.py               # 精确核对入口：定理等式、零分支、提前终止、CLI
  test_synthetic_integration.py     # 多块合成运行不变量、K 边界、完整终止、API 一致性
README.md
```

## 3. 运行方法

要求 Python 3.11（开发与实测版本为 **Python 3.11.6**），无第三方依赖。

```bash
# 在工作区根目录执行题面指定命令：
python3 -m unittest discover -s tests -v

# 精确概率核对入口的命令行演示（内置确定性小树）：
python3 -m block_decoder --max-len 4 --draft-len 2
python3 -m block_decoder.exact_check --max-len 3
```

实测结果（本机、本工作区，2026-12-05）：

```
Ran 46 tests in ~20s
OK
```

46 个测试全部通过、无跳过；其中包含两个子进程方式真实执行 CLI 的用例。
此外在开发复核中另跑过一轮 180 组浅树 × `K∈{1,2,3}` × `max_len∈{1..5}`
的定理扫描（0 失败，约 0.9s），以及早先一轮覆盖更大树形的扫描；那些扫描的
结论已固化为 `tests/test_exact_check.py` 中的断言。

## 4. 公开 API 速览

```python
from fractions import Fraction as F
from block_decoder import (
    TokenTree, RationalTape, Tapes, BlockDecoder, decode,
    verify_small_tree, assert_distribution_matches,
    exact_decoder_distribution, target_autoregressive_distribution,
)

# 1) 两棵小树（概率可用 Fraction / int / "1/3" 字符串）
target = TokenTree("target", {
    ():   {0: F(2, 6), 1: F(2, 6), 2: F(2, 6)},
    (0,): {0: F(2, 6), 1: F(2, 6), 2: F(2, 6)},
    (0, 1): {0: F(1, 6), 1: F(4, 6), 2: F(1, 6)},
})
draft = TokenTree("draft", {
    ():   {0: F(3, 6), 1: F(1, 6), 2: F(2, 6)},
    (0,): {0: F(2, 6), 1: F(3, 6), 2: F(1, 6)},
})

# 2) 四条用途独立的有理带（值必须在 [0,1)）
tapes = Tapes.from_values(
    draft=[F(1, 4), F(1, 2)],
    accept=[F(1, 3), F(2, 3)],   # 第二个恰好等于 2/3 比值边界 -> 接受
    correct=[],
    bonus=[F(5, 6)],             # 在 (0,1) 节点累积边界上落到终止词 2
)

# 3) 一次性运行（到终止词或 max_tokens）
result = decode(target, draft, draft_len=2, terminator=2, tapes=tapes)
print(result.tokens)      # (0, 1, 2)
print(result.prefixes)    # ((), (), (0,), (0,), (0, 1))
print(result.cursors)     # {'draft': 2, 'accept': 2, 'correct': 0, 'bonus': 1}
```

逐步决定 + 保存/恢复：

```python
dec = BlockDecoder(target, draft, draft_len=2, terminator=2, tapes=tapes)
dec.start_block()
p = dec.draft_next()        # DraftProposal(slot, token, prefix, u, draft_prob, ...)
a = dec.verify_pending()    # AcceptanceDecision(..., accepted, ratio, target_prob, ...)
if not a.accepted:
    c = dec.correct()       # CorrectionDecision(token, residual, residual_mass, ...)
else:
    b = dec.bonus()          # 仅当 K 个草稿全部接受
cp = dec.snapshot()         # Checkpoint（JSON 安全）
dec.save_checkpoint("cp.json")
...
fresh = BlockDecoder(target, draft, 2, 2, Tapes.synthetic(...))
fresh.restore(cp)           # 或 fresh.load_checkpoint("cp.json")
out = fresh.run(max_tokens=10)
```

精确概率核对入口：

```python
report = verify_small_tree(target, draft, draft_len=2, terminator=2, max_len=4)
report.matches              # 解码器全分支加权分布 == 目标树自回归分布（逐 Fraction 相等）
report.summary()            # 含序列数、总质量、零概率条目计数与差异明细
assert_distribution_matches(...)   # 不一致时抛 AssertionError 并打印差异
```

`exact_decoder_distribution(...)` 按算法的全部分支加权（草稿权重 `q`、接受
权重 `min(1,p/q)`、拒绝权重 `1-min(1,p/q)`、残差纠正权重
`max(p-q,0)/Z`、奖励权重 `p`，跨块链接，终止词与 `max_len` 截断），返回
`{输出序列 tuple[int,...]: Fraction 概率}`；
`target_autoregressive_distribution(...)` 给出目标树自身的参考分布。

## 5. 关键边界约定（复核时请注意）

- **精确不等式与等号**：接受判定为 `u*q <= p`（即 `u <= p/q`），比值边界上的
  有理抽签按“接受”处理；逆 CDF 采用半开区间 `[C_prev, C)`，`u` 恰好落在累积
  边界时归右侧词元（`rational.inverse_cdf_token`）。连续均匀模型中这些边界点
  测度为 0，不影响 `exact_*_distribution` 的加权定律；但显式有理带可能真的
  给出边界值，`tests/test_decoder_hand.py` 用 `u=0,p=0` 与 `u=p/q` 两个用例
  固定了上述行为。
- **零概率分支**：树中显式 `0` 概率条目会被保留并参与校验/计数；草稿零质量
  词不会被逆 CDF 选中；目标零质量词的接受分支权重为 0（除非显式带给出 `u=0`
  的边界原子，见上）；残差只含 `p>q` 的正分量。核对器对零分支逐一遍历但不
  计入质量。
- **提前终止**：终止词作为普通词元参与各节点分布；任何位置发射终止词后序列
  即以该词结尾并停止后续块/奖励；核对分布中这类序列以 `... , terminator)` 为键。
- **带耗尽**：有限带不够用时抛 `TapeExhaustedError`（测试覆盖）；合成带
  `Tapes.synthetic` / `synthetic.deterministic_band` 生成确定性的内部有理值
  `(n+1)/(M+1) ∈ (0,1)`，保证属性测试不踩到 `u=0` 边界原子。
- **树覆盖**：解码器只访问实际到达的前缀；若某棵树缺少被查询的节点，抛
  `MissingPrefixError` 而非静默当作全零分布。测试中的完整合成树深度按
  `max_len`/块长需要构造。

## 6. 验证范围与证据（均为实际执行断言）

- `tests/test_trees_tapes_math.py`（15）：分数强制/精确求和校验/负概率与坏键
  拒绝、零条目保留、缺前缀异常；带游标/seek/耗尽/越界值/网格带/四带独立游标/
  合成带确定性与内部性；逆 CDF 边界归属、接受不等式等号、正残差与残差采样、
  空残差报错。
- `tests/test_decoder_hand.py`（9）：
  - 手算 K=2 全通过 + 边界等号接受 + 奖励落在终止词：精确断言词序
    `(0,1,2)`、五个访问前缀与用途/树/槽位、四带游标 `(2,2,0,1)` 与决定对象中的
    Fraction 证据；
  - 首次拒绝 → `{B:1/6}` 残差纠正结束块：精确断言拒绝比值 `2/3`、纠正词、
    残差质量与游标 `(1,1,1,0)`；
  - `u=0` 接受零目标概率词、正小抽签拒绝零比值后残差采到终止词；
  - 带耗尽响亮报错、`draft_len=0` 拒绝、`max_tokens=0` 空输出、`max_tokens=1`
    精确停在块中并同解码器续跑得到完整 `(A,B,E)`；
  - **16 个有理网格脚本穷举**（4 个用途各取 `{1/4,3/4}`）驱动**真实
    `BlockDecoder`**，计数 tally `{(0,1):4,(0,2):4,(2,):8}` 归一化后与
    `exact_decoder_distribution` 逐 Fraction 相等。
- `tests/test_checkpoint.py`（7）：沿一次 `max_tokens=7` 的驱动在**每个决定后**
  快照（该确定性夹具实际在第 2 个词遇终止词，共产生 5 个检查点；测试按实际
  检查点数量逐个断言），分别用全新但同值的带恢复并续跑，每个检查点的词序/
  访问序列/游标/相位/停止原因都与参考运行完全一致；拒绝点快照后重放纠正决定；
  JSON 序列化与临时目录文件存取往返；dict 恢复并回退游标；idle 快照恢复；两个
  解码器交错单步使用独立带互不影响；游标数与各用途 Visit 数严格相等。
- `tests/test_exact_check.py`（8）：grid2 夹具核对分布等于手算定律
  `{(0,1):1/4,(0,2):1/4,(2,):1/2}` 且两分布相等、总质量 1、零条目计数；
  零重夹具在 `K=1..3 × max_len=1..6` 下核对完全相等且零根词不作为输出首词；
  `max_len=1` 分布等于根边缘；提前终止序列存在且以终止词结尾、`(E,)` 质量等于
  目标根 END 概率、存在长度 5 截断前缀；均匀树解析情形；报告差异字段；
  两个 CLI 入口子进程真实运行并输出 `exact match: True`。
- `tests/test_synthetic_integration.py`（7）：确定性完整树 + 合成带的多块
  10 词上限运行：不越界、每个输出词在目标前缀下概率严格为正、游标==各用途
  访问数且不超带长、所有访问前缀在对应树中存在、结果可 JSON 往返；
  两次 `run_block()` 链接块；终止词偏重夹具 `run()` 无上限确定性收敛到 `(E,)`；
  `K=8` 且终止词 id 在词表外时整块精确发射 `K+1=9` 词且访问计数
  `8/8/0/1`；`K=1` 拒绝→残差终止；`decode()` 与类运行一致；公开 API 表面完整。

复核方式：上述结论来自实际运行 `python3 -m unittest discover -s tests -v`
（46 tests OK）与 CLI/扫描脚本的真实输出；没有把未执行的设想记为证据。
本仓库未包含也未运行任何利用/攻击载荷；全部代码只实现题面规定的采样、核对
与状态保存逻辑。

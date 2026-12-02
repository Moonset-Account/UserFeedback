# constrained_decoding —— 可分叉的约束解码库

推理网关在拿到模型词元分数之前，需要先知道**哪些词元接在当前前缀后面仍然能生成合法内容**。
本库实现了一个与模型打分无关的约束解码核心：

- 输入一份小型上下文无关文法（终结符是 **Unicode 字符串**）、一个由**任意字节片段**组成的固定词表，以及一个**独立结束符 EOS**；
- 词元的载荷是 `bytes`，因此一个词元可以横跨多个终结符、跨过非终结符（语法节点）边界，也可以只携带一个汉字 UTF-8 序列的前两个字节；
- 每一步给出允许词元集合：**集合中的每个词元都必须存在一条只用词表词元、且不超过最大输出字节数的补全路径**，能拼成文法接受的完整句子；
- EOS 只在当前字节前缀本身已是完整句子时才可选；
- 提供可分叉的状态树与 `Session` 游标，分叉、撤回、继续时复用公共前缀的状态与解析/可行性缓存；
- 另附完整补全枚举与一个带打分钩子的小型 beam search，用于分叉搜索与验证。

纯 Python 标准库实现，**无第三方依赖、无需联网、无需安装**。开发与实测环境为 Python 3.11.6（macOS Darwin）。

---

## 1. 运行方法

在仓库根目录（本 README 所在目录）执行：

```bash
# 运行全部测试（题面要求的命令）
python3 -m unittest discover -s tests -v

# 只跑某个测试模块
python3 -m unittest tests.test_scenarios -v

# 运行可交互的合成数据演示（打印两个规定验证场景的实测掩码）
python3 examples/quickstart.py
```

测试全部使用本地合成数据，不访问网络、不读取凭据、不安装任何包。

---

## 2. 公开 API 速览

```python
from constrained_decoding import (
    Grammar, Production, Terminal, Nonterminal,   # 文法
    Vocabulary, Token,                             # 字节片段词表
    Decoder, DecodeState, Session, AllowedTokens,  # 解码核心
    allowed_tokens,                                # 一次性函数式 API
    enumerate_completions, beam_search,            # 有界搜索
    visible_prefix_text,                           # 流式可见文本
)
```

### 2.1 定义文法

可以用紧凑 DSL（引号内是 Unicode 终结符，裸标识符是非终结符，`|` 分备选，换行或 `;` 分规则）：

```python
grammar = Grammar.from_string(
    'S -> Hello HanWord\n'
    'Hello -> "你好"\n'
    'HanWord -> "汉" | "汉语" | "汉字"\n',
    start="S",
)
```

也可以显式构造（两者等价）：

```python
grammar = Grammar(
    start="S",
    productions=[
        Production("S", [Nonterminal("Hello"), Nonterminal("HanWord")]),
        Production("Hello", [Terminal("你好")]),
        Production("HanWord", [Terminal("汉")]),
        Production("HanWord", [Terminal("汉语")]),
        Production("HanWord", [Terminal("汉字")]),
    ],
)
```

`Terminal("你好")` 在内部按 UTF-8 展开为字节链 `E4 BD A0 E5 A5 BD` 参与字节级 Earley 解析。
空 RHS 表示 ε 产生式；库不依赖“无空产生式循环”这一输入保证来终止搜索——字节预算本身保证搜索有界。

### 2.2 定义任意字节片段词表

词表 id 默认是列表下标；也支持显式 id 映射或 `Token` / `(id, bytes)`：

```python
vocab = Vocabulary([
    b"\xe4\xbd\xa0",                 # 0: 你（完整 3 字节）
    b"\xe5\xa5\xbd",                 # 1: 好
    b"\xe6\xb1\x89",                 # 2: 汉（完整）
    b"\xe6\xb1",                     # 5: 汉的前两个字节（被截断的汉字）
    b"\x89",                         # 6: 汉的最后一个字节
    b"\xa5\xbd\xe6\xb1",             # 8: 跨“好/汉”终结符与 Hello/HanWord 节点边界
])
# 便捷构造：Vocabulary.from_text(["你好", "世界"])
```

词表可以包含任何字节，包括单独的 `b"\xff"` 这类非法 UTF-8 片段；它们只是永远匹配不到任何终结符字节链，因而不会进入允许集。
空字节片段不参与移动（无法推进字节流），其 id 不会出现在掩码中。

### 2.3 每步获取允许词元（网关主入口）

```python
decoder = Decoder(grammar, vocab, eos_id=99, max_output_bytes=12)
state = decoder.root                 # 空前缀的根状态（每个 Decoder 单例）

mask = state.allowed()
mask.token_ids      # -> (0,)        允许的词表 id（按词表 id 顺序）
mask.eos_id         # -> 99
mask.eos_allowed    # -> False       根前缀不完整，EOS 不可选
mask.all_ids       # -> (0,)        含 EOS（若合法则追加在末尾）
mask.as_set()       # -> frozenset({0})
state.vocab_mask()  # -> [True, False, ...]  与 vocab.ids 对齐的布尔掩码
mask.mask_for_ids(model_token_ids)   # 对模型任意 id 序列生成布尔掩码
```

网关拿到模型 logits 后，把 `mask.mask_for_ids(all_model_ids)` 为 `False` 的位置置为 `-inf` 即可；
本库不触碰分数。对任意已存在的字节前缀（例如历史生成结果或另一组件的输出）可用“继续”入口：

```python
state = decoder.state_from_bytes(b"\xe4\xbd\xa0\xe5\xa5\xbd")  # 你好
state.visible_text   # -> "你好"（只解码完整 UTF-8 字符，尾部截断序列不显示）
state.remaining_bytes# -> 6（= max_output_bytes - len(data)）
state.allowed().token_ids  # -> (2, 5)：完整汉 或 汉的前两字节
state.is_complete    # -> False（还缺 HanWord）
```

一次性函数式 API：

```python
from constrained_decoding import allowed_tokens
mask = allowed_tokens(grammar, vocab, prefix=b"...", eos_id=99, max_output_bytes=12)
```

> 建议在交互生成中长期持有同一个 `Decoder`：解析分析与补全可行性缓存都挂在它上面，跨步骤、跨分叉、跨不同分词方式共享。

### 2.4 分叉、撤回与继续（状态树 / Session）

`DecodeState.fork(token_id)` 返回**按父节点缓存**的子状态；重复分叉同一词元得到同一对象，
`state.parent` / `state.undo()` 用于撤回。`Session` 是不可变风格的游标（`advance/back` 返回新会话，底层状态共享）：

```python
session = Session(decoder)
session = session.advance(0)                 # 严格模式：token 不在掩码中会抛 TokenNotAllowed
session = session.advance(1)
session.allowed().token_ids                  # -> (2, 5)

branch_a = session.fork(2)                   # 不移动当前游标，得到“你好汉”分支
branch_b = session.fork(5)                   # “你好 + 汉前两字节”分支
session.path                                 # 仍是 (0, 1)，公共前缀状态被复用

ended = branch_a.advance(2).finish()         # 完整句后选择独立 EOS
ended.ended                                  # -> True
reopened = ended.back()                      # 撤回 EOS，回到完整状态
reopened.back()                              # 再撤回一个词元，回到“你好”

resumed = Session.continue_from(decoder, b"hello ")   # 从任意残段继续
```

`Decoder(..., eos_id=...)` 要求 EOS id 与词表 id 不冲突，否则抛 `ValueError`（结束符必须独立）。

### 2.5 有界搜索：补全枚举与 beam search

```python
from constrained_decoding import enumerate_completions, beam_search

# 枚举从某状态出发所有“沿允许词元走到完整句”的词元序列（完整前缀会记录，
# 因为文法可能同时接受短句和共享前缀的长句）。
for comp in enumerate_completions(decoder.root, limit=None):
    comp.token_ids   # 例如 (0, 9, 8, 6) —— 含跨边界词元的 你好汉
    comp.data        # 拼出的完整字节
    comp.text        # 严格 UTF-8 文本

# 小型确定性 beam search；score_fn(state, token_id) 可接入模型分数，
# 但展开集合始终来自约束掩码。
result = beam_search(
    decoder,
    beam_width=8,
    score_fn=lambda state, tid: model_logprob(tid),  # 可选；缺省全 0
    max_steps=None,
)
result.completed     # 已在完整状态选择 EOS 的 Beam 列表
result.active        # 截断后仍在扩展的 Beam
```

### 2.6 可观测 / 缓存复用

```python
decoder.analyze(data)          # 缓存的 Earley Analysis（accepts / viable / charts）
decoder.cache_stats()          # analysis_entries / completion_entries / chart_entries ...
decoder.with_budget(8)         # 复用同一文法/词表/EOS、换一个字节预算的兄弟 Decoder
```

---

## 3. 实现原理（语义如何被保证）

1. **字节级文法编译**：每个 `Terminal` 编码为 UTF-8 字节链，文法变成以字节 `0..255` 为终结符的 CFG；
   用通用 Earley 图表解析（含列内 prediction/completion 闭包与 ε 处理）精确判定
   `accepts(data)`（`data` 是否恰为一个句子）与 `viable(data)`（最终列是否还有待消费项，用于可靠剪枝）。
   因为一切都在字节层面进行，词元在任意字节边界切分都天然正确。
2. **文法 × 词表 × 预算联合可达性**：`CompletionOracle.can_complete(data)` 用记忆化有界 DFS
   枚举“继续追加词表词元”的路径：若 `data` 已被 Earley 接受则成功（零后续词元，即 EOS 点）；
   否则只尝试长度不超过剩余字节预算、且追加后解析前沿未死亡的词元。
   `allowed_byte_ids(p)` 对每个词表 id 计算 `can_complete(p + token_bytes)`，
   因此**返回的每个词元都被证明存在一条词表补全路径**。
3. **有界与终止**：每个非空词元至少贡献 1 字节，递归/搜索深度不超过 `max_output_bytes`；
   词法递归（如 `S -> "a" S`）也由字节预算封顶。
4. **公共前缀状态复用**有两层：
   - 状态树：`DecodeState` 按 `(父节点, token_id)` 缓存子节点，`Session` 与搜索共享同一批节点对象；
   - 解析/可行性缓存：oracle 以原始字节串为键记忆 `Analysis` 与 `can_complete` 结果，
     并把 Earley 图表沿最长已解析前缀**增量延伸**（只处理新增列与边界列），
     因此不同分词方式得到的相同字节前缀、以及分叉/撤回/继续，都复用同一份解析结论。

---

## 4. 验证范围与实测证据

### 4.1 自动化测试

`python3 -m unittest discover -s tests -v` 实测结果：**Ran 56 tests … OK**（全部通过，约 0.13s；
另含一个以子进程运行 `examples/quickstart.py` 的端到端测试）。

| 测试文件 | 覆盖内容 |
| --- | --- |
| `tests/test_grammar_and_earley.py` | DSL/显式文法等价、带空格与转义终结符、ε 与备选、未定义非终结符报错；UTF-8 字节链编译；G1/G2 句子接受与拒识；截断汉字前缀的 viability；左/右递归文法；`visible_prefix_text`；**增量图表与从头 Earley 在 40 个递归前缀及 9 个分支前缀上的 charts 完全一致** |
| `tests/test_allowed_mask.py` | G1 逐步掩码的手工核对：根 `{0}`；`你` 后 `{1,9}`；`你+E5` 后仅跨边界词元 `{8}`；`你好` 后 `{2,5}`；`你好+汉头2` 后 `{6}`；完整 `你好汉` 处 `EOS + {3,4}`；`你好汉语/你好汉字` 处仅 EOS；掩码对齐、成员判断、函数式 API、非法 UTF-8 词元、EOS 独立性、零预算 |
| `tests/test_scenarios.py` | **题面指定的两个场景**（见 4.2/4.3）及预算边界 |
| `tests/test_fork_reuse_session.py` | 子状态缓存身份、undo/parent、Session advance/back、两分支共享 `你好` 节点、严格模式拒绝、finish/撤回 EOS、`continue_from` 任意残段、三条分词路径收敛到同一字节且 `analyze` 为同一缓存对象 |
| `tests/test_search_beam.py` | 枚举到全部三种 `你好汉` 分词（含 `(0,9,8,6)` 跨边界路径）与长短句扩展；限量；resumed 相对路径；beam search 找到 `汉` 的两种分词 `(0,)` 与 `(1,2)`；score hook + width=1 的截断；缓存复用 |
| `tests/test_package_api.py` | 公开导出齐全；README 风格快速上手端到端 |
| `tests/test_example_script.py` | 子进程运行 `examples/quickstart.py`，断言退出码 0 且输出包含两个场景的关键证据 |
| `tests/fixtures.py` | 上述全部合成夹具（中文字节常量、G1/G2/G3 文法与词表） |

### 4.2 场景一：相同可见文字、不同剩余字节预算的两束

夹具 `G3: S -> Han | Han Han; Han -> "汉"`，词表 `[完整汉(3B,id0), 汉前两字节(2B,id1), 汉尾字节(1B,id2)]`，
预算 `max_output_bytes=6`。实测（`tests/test_scenarios.py` 与 `examples/quickstart.py` 均断言）：

| 束 | 词元路径 | 已用字节 | 剩余预算 | 流式可见文字 | 完整? | 允许字节 id | EOS |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A | `[0]`（一个完整 `汉`） | 3 | 3 | `汉` | 是 | `(0, 1)` | 可选 |
| B | `[0, 1]`（`汉` + 第二个 `汉` 的前两字节） | 5 | 1 | `汉`（尾部截断序列不成字） | 否 | `(2,)` | 不可选 |

两束可见文字相同（B 的严格 UTF-8 解码会抛 `UnicodeDecodeError`，流式视图只显示完整字符 `汉`），
但剩余预算不同，掩码随之不同。另有一组对照把**同一字节前缀 `汉`** 分别放在 `max_bytes=4` 与 `8` 的两个 Decoder 下：
剩余预算 1 时字节掩码为 `()`（EOS 仍合法，因为前缀本身完整且 EOS 不占输出字节）；剩余预算 5 时为 `(0, 1)`。
预算恰等于完整补全长（6）允许、多 1 字节（cap=5）则拒绝，也有专门断言。

### 4.3 场景二：语法能补全、词表拼不出的残段

夹具 `G2: S -> "hello world"`，残段 `b"hello "`（6 字节）：Earley 判定 `viable=True, accepts=False`
——文法上确实可以补成 `hello world`（剩余 `world` 5 字节）。但词表为
`[b"hello ", b"wor", b"ldx", b"world!"]`，不存在拼接出恰好 `world` 的词元序列
（`wor` 后只有会多字节的 `ldx`，或整词 `world!` 带感叹号）。实测：

```
residual=b'hello ' grammar_viable=True accepted=False
mask at residual: byte_ids=() eos=False completions=0
root mask with this vocabulary: ()
```

即该残段的允许集为空、EOS 不可选、补全枚举为空；根掩码也为空（词表根本无法表达该文法句，
库如实返回“当前没有任何合法下一步”，而不是给出事后必死的词元）。
正对照：加入缺失的 `b"ld"`（id 4）后，残段掩码变为 `(1,)`，枚举得到 `[(1, 4) -> b"hello world"]`。

### 4.4 验证边界与未覆盖事项（如实说明）

- 以上全部为**本地合成数据与单元/子进程测试**；未连接任何真实推理网关、模型或网络服务，
  也未读取任何凭据；库本身不发起网络请求。
- 搜索是**精确穷举 + 记忆化**，面向题面所述“小文法、有最大字节数的有界搜索”；
  未对超大文法/超大词表/超大预算做复杂度承诺（递归链 `a^200` + 枚举 200 个补全在增量缓存下约 0.3s，
  仅作量级参考，不是性能指标）。
- `beam_search` 的分数钩子只接受调用方提供的 `score_fn`，库不实现模型打分；
  beam 截断可能丢弃可行路径，这是 beam search 的固有行为，而 `state.allowed()` 的单步掩码与
  `enumerate_completions` 是精确的。
- DSL 是便利接口（支持引号终端与 Python 字符串转义、`->/=>/:` 箭头、`|` 备选、`;`/换行分规则）；
  复杂文法建议直接使用 `Grammar/Production` 显式 API。
- 未做的事：没有发布到 PyPI、没有安装依赖、没有 git 提交（按要求仅在当前工作区实现与验证）。

---

## 5. 目录结构

```
workspace/
├── README.md                     # 本文件
├── constrained_decoding/         # 库包（仅标准库）
│   ├── __init__.py               # 公开 API 导出
│   ├── errors.py                 # 异常类型
│   ├── grammar.py                # Grammar/Production/Terminal/Nonterminal + DSL + visible_prefix_text
│   ├── vocab.py                  # Vocabulary/Token（任意字节片段）
│   ├── earley.py                 # 字节级 CFG 编译 + Earley 图表解析（可增量列处理）
│   ├── engine.py                 # 文法×词表×预算联合可达性记忆化搜索 + 缓存
│   ├── decoder.py                # AllowedTokens/DecodeState/Decoder/Session + 函数式 API
│   └── search.py                 # enumerate_completions / beam_search
├── tests/                       # unittest 测试（python3 -m unittest discover -s tests -v）
│   ├── fixtures.py               # G1/G2/G3 合成夹具与字节常量
│   ├── test_grammar_and_earley.py
│   ├── test_allowed_mask.py
│   ├── test_scenarios.py         # 题面两个规定验证场景
│   ├── test_fork_reuse_session.py
│   ├── test_search_beam.py
│   ├── test_package_api.py
│   └── test_example_script.py
└── examples/
    └── quickstart.py             # 公开 API 演示（被测试以子进程方式执行）
```

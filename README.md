# varrestore — 暂停进程变量位还原库

平台调试器在进程暂停时能拿到三类材料：**寄存器快照**、**带缺口的内存**、
**源码变量位置表**。本库回答一个问题：

> 在当前指令地址与内联调用实例下，某个变量的每一位，哪些真能从这份快照读出来？
> 读出的数值是多少？哪些位是空洞？哪些位有两份互相矛盾的已知来源？

实现只使用 Python 3.11 标准库，离线运行，不联网、不安装依赖、不接触真实目标进程。

---

## 1. 题面要求 → 实现对照

| 题面要求 | 实现位置 | 对应测试 |
| --- | --- | --- |
| 按指令地址**半开区间** `[start, end)` 挑选位置表达式 | `model.LocationRange.contains`、`table.LocationTable.select` | `tests/test_selection.py` |
| 按**内联调用实例**挑选（根实例为 `()`，嵌套为路径元组） | `model.normalize_inline_path`、`LocationEntry.matches` | `tests/test_selection.py::TestInlineInstanceSelection`、`tests/test_fixture_e2e.py` |
| 表达式取**寄存器值** | `model.RegExpr`、`engine._eval_register` | `tests/test_evaluation.py::TestRegisterExpressions` |
| **帧基址加偏移后解引用** | `model.MemExpr` + `RegisterBase`/`AddressBase`、`engine._eval_memory` | `test_evaluation.py::TestMemoryExpressions` |
| 给**常量** | `model.ConstExpr` | `test_evaluation.py::TestConstantExpressions` |
| 从上述结果**截若干位放到变量指定偏移** | `model.Piece(bit_offset, bit_width, var_offset)` | `test_evaluation.py::TestBitPlacement` |
| 内存按**目标端序**解释 | `bitutils.assemble_bytes` / `byte_known_mask`，`Endianness.LITTLE/BIG` | `tests/test_bitutils.py`、`test_snapshot_memory.py` |
| 寄存器位号统一从**最低位**起算 | 全库 LSB-first 位编号（bit 0 = 最低位） | 全部位运算测试 |
| 返回**数值 + 同宽已知位掩码** | `model.VariableResult.value / known_mask`，且支持 `value, mask = result` | `test_api_and_cli.py`、`test_conflicts_gaps.py` |
| **空洞只影响命中的位** | 内存按字节生成 known mask，切片逐位映射 | `test_conflicts_gaps.py::TestGapPropagation`、`test_fixture_e2e.py::test_gapped_memory_masks_only_hit_bits` |
| 同一位两份已知来源**矛盾则标出双方**，不默选 | `BitConflict` / `ConflictOption` 保留每个已知贡献与来源 | `test_conflicts_gaps.py::TestConflictReporting`、fixture `conf` |
| 跨寄存器和栈槽的变量 | 多 Piece 拼接（64/96/128/48 位） | fixture `big`/`wide96`/`pair`、`test_evaluation.py` |
| 内联层**同名变量** | 同名 `VariableSpec` 以不同 `inline_path` 区分 | fixture 两个 `x` + `z` 嵌套层 |
| 地址**恰好到下一位置区间** | 半开语义：`pc == end` 属于下一区间 | `test_selection.py::test_address_exactly_at_next_interval_start`、fixture `counter @ 0x401060` |

---

## 2. 目录结构

```
workspace/
├── README.md                     # 本文档
├── .gitignore
├── varrestore/                   # 还原库（仅标准库）
│   ├── __init__.py               # 公开 API 汇总（from varrestore import ...）
│   ├── __main__.py               # 支持 python3 -m varrestore
│   ├── errors.py                 # 异常层级
│   ├── bitutils.py               # LSB 位运算、端序折叠、字节→位掩码
│   ├── snapshot.py               # Snapshot / RegisterFile / MemoryMap
│   ├── model.py                  # 表达式、Piece、区间、Entry、Spec、Result
│   ├── table.py                  # LocationTable：半开区间 + 内联路径选择
│   ├── engine.py                 # 求值、逐位累积、冲突/掩码判定、Restorer
│   ├── loader.py                 # dict / JSON 场景加载
│   └── cli.py                    # 命令行入口
├── tests/
│   ├── fixtures/debug_session.json   # 全覆盖的本地合成调试会话
│   ├── test_bitutils.py              # 12 个测试
│   ├── test_snapshot_memory.py       # 10 个测试
│   ├── test_selection.py             # 17 个测试
│   ├── test_evaluation.py            # 21 个测试
│   ├── test_conflicts_gaps.py        #  7 个测试
│   ├── test_fixture_e2e.py           # 17 个测试
│   └── test_api_and_cli.py           # 11 个测试
└── examples/
    └── demo_debug_session.py     # 端到端合成数据演示（可直接运行）
```

---

## 3. 运行方法

环境：本机实测 **Python 3.11.6**（`/usr/local/bin/python3`），无第三方依赖。

### 3.1 运行测试（题目指定命令）

```bash
python3 -m unittest discover -s tests -v
```

本次交付前的实测结果（工作区根目录）：

```
----------------------------------------------------------------------
Ran 95 tests in 0.193s

OK
```

95 个测试全部通过，覆盖正常场景、题面要求的边界与交错情况，以及公开 API/CLI/示例脚本。

### 3.2 运行合成数据演示

```bash
python3 examples/demo_debug_session.py
```

脚本加载 `tests/fixtures/debug_session.json`，依次还原 11 个查询并打印数值、
已知掩码、空洞位与冲突双方（实测输出见第 7 节）。

### 3.3 命令行还原单个变量

```bash
# 根实例（无内联层）
python3 -m varrestore tests/fixtures/debug_session.json \
    -n counter -p 0x401060

# 单层内联实例
python3 -m varrestore tests/fixtures/debug_session.json \
    -n x -p 0x401090 -i inner@0x401080

# 嵌套内联：重复 -i，顺序为从外到内
python3 -m varrestore tests/fixtures/debug_session.json \
    -n z -p 0x4010A5 \
    -i inner@0x401080 -i inner2@0x4010A0

# 列出场景中的变量名
python3 -m varrestore tests/fixtures/debug_session.json --list-variables
```

输出为 `VariableResult.to_dict()` 的 JSON（地址/掩码以十六进制字符串表示）。

---

## 4. 公开 API

所有公开名字都从包顶层导出：

```python
from varrestore import (
    restore_variable, Restorer, LocationTable, Snapshot,
    RegisterFile, MemoryMap, MemoryChunk,
    RegExpr, MemExpr, ConstExpr, RegisterBase, AddressBase,
    Piece, LocationRange, LocationEntry, VariableSpec,
    VariableResult, BitConflict, ConflictOption, SourceOrigin, BitState,
    Endianness, load_scenario, restore_from_dict,
    LocationNotFoundError, AmbiguousLocationError, InvalidLocationError,
)
```

### 4.1 最小编程示例

```python
from varrestore import (
    Snapshot, RegisterFile, MemoryMap, LocationTable, VariableSpec,
    LocationEntry, LocationRange, Piece, RegExpr, MemExpr,
    RegisterBase, Endianness, restore_variable,
)

# 1) 暂停时刻的快照：寄存器 + 带缺口内存（未 add 的地址即空洞）
snapshot = Snapshot(
    registers=RegisterFile(
        values={"rax": 0x1122334455667788, "rbp": 0x7FFF1000},
        widths={"eax": 32},          # 可选：逐寄存器位宽，默认 64
    ),
    memory=MemoryMap().add(0x7FFF1030, "9988776655443322"),
    endianness=Endianness.LITTLE,   # 目标端序
)

# 2) 变量位置表：128 位变量 big = rax 低 64 位 + [rbp+0x30] 的 64 位
entry = LocationEntry(
    range=LocationRange(0x401000, 0x401100),   # 半开 [start, end)
    inline_path=(),                              # () = 最外层实例
    pieces=(
        Piece(RegExpr("rax"), var_offset=0),
        Piece(MemExpr(RegisterBase("rbp"), offset=0x30, size=8),
              var_offset=64),
    ),
)
table = LocationTable([VariableSpec(name="big", bits=128, entries=(entry,))])

# 3) 选择并还原
result = restore_variable(table, snapshot, name="big", pc=0x401020)
print(hex(result.value))        # 0x22334455667788991122334455667788
print(hex(result.known_mask))   # 0xffffffffffffffffffffffffffffffff

# 也可以直接解包为题面要求的 (数值, 同宽已知位掩码)
value, known_mask = result
```

重复查询同一表/快照时使用有状态门面：

```python
restorer = Restorer(table, snapshot)
r1 = restorer.restore("counter", 0x40105F)
r2 = restorer.restore("counter", 0x401060)          # 恰好落在边界
r3 = restorer.restore("x", 0x401090, ("inner@0x401080",))
many = restorer.restore_all_at(0x401020)             # 表内全部变量
```

`restore_variable` 的别名：`restore`、`resolve_variable`。

### 4.2 数据模型

**快照层**

- `Snapshot(registers=RegisterFile(...), memory=MemoryMap(...), endianness=Endianness.LITTLE/BIG)`
- `RegisterFile(values: dict[str, int], widths: dict[str, int] | None, default_width=64)`
  - `read(name) -> (unsigned_value, width_bits) | None`；值会按位宽截断；寄存器缺失返回 `None`（求值时该来源的位全部记为未知，并在 `warnings` 中说明，不抛异常）。
- `MemoryMap()`：`add(start, hex_str|bytes|list[int])`、`add_chunk(MemoryChunk(start, data))`、`read(address, size, endianness) -> MemoryRead(value, known_mask, size, address, known_bytes)`。
  - 只记录“存在的字节”，其余地址是空洞；读操作永不因空洞抛错，缺失字节按值 0、掩码 0 处理。
  - `ranges()` 可把存在的字节合并成最大连续区间，便于检查缺口。

**表达式层**（每个 `Piece` 的 `source` 是三者之一）

- `RegExpr(register: str, width: int | None = None)`：寄存器整值；`width` 覆盖读取位宽。
- `MemExpr(base, offset: int, size: int, endianness: Endianness | None = None)`：
  解引用 `base + offset` 处 `size` 字节；`base` 为
  `RegisterBase("rbp")`（帧基址来自该寄存器当前值）或 `AddressBase(0x7FFF..)`
  （固定帧基址）；`endianness=None` 时用快照端序。
- `ConstExpr(value: int, width: int | None = None)`：常量按无符号位模式解释
  （负数按给定/推断位宽做二补码，如 `ConstExpr(-1, width=8)` → `0xFF`）；
  不给 `width` 时按 `value.bit_length()` 推断原生宽度。

**片段与表**

- `Piece(source, var_offset=0, bit_offset=0, bit_width=None)`：
  - `bit_offset`：从源整数最低位起的起始位；
  - `bit_width`：截取位数；`None` 表示从 `bit_offset` 取到源原生宽度末尾；
  - `var_offset`：放入变量的目的位偏移（同样 LSB 编号）。
  - 切片按位一一对应：源位 `bit_offset + k` → 变量位 `var_offset + k`。
- `LocationRange(start, end)`：半开区间，`contains(pc) = start <= pc < end`。
- `LocationEntry(range, pieces, inline_path=(), label=None)`：一个可选中的位置表达式。
- `VariableSpec(name, bits, entries=(), scope=())`：一个具名变量实例（属于某源码/内联层）。
  同名变量可以有多个 `VariableSpec`，靠各自 entry 的 `inline_path` 区分。
- `LocationTable(specs)`：
  - `select(name, pc, inline_path=None) -> (VariableSpec, LocationEntry)`，唯一匹配；
  - `matches(...) -> list[(spec, entry)]` 查看全部候选；
  - `names()`（去重）、`specs_named(name)`、`len(table)`。

**结果层** `VariableResult`

| 字段 | 含义 |
| --- | --- |
| `name`, `width`, `pc`, `inline_path`, `selected_label` | 查询上下文与命中条目 |
| `value: int` | 组装出的整数。**所有已知来源一致的位**携带该值；完全未知位与冲突位占位为 `0`（不是对真值的断言） |
| `known_mask: int` | 与 `value` 同宽的已知位掩码：`1` 表示该位有唯一且一致的已知来源，`value` 对应位可权威读取 |
| `covered_mask: int` | 至少被一个**已知**来源覆盖的位（含冲突位） |
| `unknown_mask: int` | 没有任何已知来源的位（内存空洞、寄存器缺失、切片超出源宽度） |
| `conflict_mask: int` | 已知来源取值矛盾的位 |
| `conflicts: tuple[BitConflict, ...]` | 每个冲突位一条记录 |
| `warnings: tuple[str, ...]` | 诊断信息（如帧基址寄存器缺失导致某内存片段不可读） |

不变量：`known_mask | unknown_mask | conflict_mask == (1<<width)-1`，三者两两不交；
`covered_mask == known_mask | conflict_mask`。

`BitConflict` 提供 `bit`、`values`（去重后的矛盾取值元组）、
`options: tuple[ConflictOption, ...]`；每个 `ConflictOption` 含 `value`（0/1）与
`source: SourceOrigin(kind="register"|"memory"|"constant", piece_index, detail, register, address)`。
即**矛盾双方（乃至多方）的取值与出处全部保留**。

便捷访问：

```python
value, known_mask = result          # 元组解包，对应题面的 (数值, 已知位掩码)
result.bit_state(bit)               # BitState.CONSISTENT / UNKNOWN / CONFLICT
result.known_value()                # value & known_mask（只保留权威位）
result.conflicting_bits()           # [4, ...]
result.to_dict()                    # JSON 安全字典（CLI 直接使用）
result["known_mask"]                # "0xef"（to_dict 中的键）
result[0]                           # 整数 value
```

**异常**（均继承 `VarRestoreError`）：

- `LocationNotFoundError`：`(name, pc, inline_path)` 无匹配（含 PC 越过最后区间终点）；
- `AmbiguousLocationError`：同一选择键命中多条 entry（表中区间重叠等畸形数据）；
- `InvalidLocationError`：Piece 落点超出变量宽度、切片超出源宽度等；
- `SnapshotError`：快照层错误基类（当前求值对缺寄存器/缺帧基址采用“位未知 + 警告”策略）。

### 4.3 JSON 场景格式（声明式入口）

`load_scenario(path)` / `scenario_from_dict(data)` 返回 `(LocationTable, Snapshot)`；
一次性还原用 `restore_from_dict(data, name, pc, inline_path=None)` 或
`restore_from_file(path, name, pc, inline_path=None)`。

整数地址既可以写十进制整数，也可以写 `"0x401060"` 这类字符串；内存 `data` 为
十六进制字节串（可含空格）或字节整数列表。完整范例见
`tests/fixtures/debug_session.json`，骨架如下：

```json
{
  "endianness": "little",
  "register_width": 64,
  "registers": { "rax": "0x1122334455667788", "rbp": "0x00007FFF1000", "eax": "0x2A" },
  "register_widths": { "eax": 32 },
  "memory": [
    { "start": "0x00007FFF1020", "data": "2b000000" },
    { "start": "0x00007FFF1050", "data": "102030" }
  ],
  "variables": [
    {
      "name": "counter",
      "bits": 32,
      "scope": [],
      "entries": [
        {
          "range": ["0x401000", "0x401060"],
          "inline_path": [],
          "label": "register phase",
          "pieces": [
            { "source": { "kind": "register", "register": "eax" }, "var_offset": 0 }
          ]
        },
        {
          "range": ["0x401060", "0x401100"],
          "inline_path": [],
          "pieces": [
            {
              "source": {
                "kind": "memory",
                "base": { "kind": "register", "register": "rbp" },
                "offset": 32, "size": 4
              },
              "var_offset": 0
            }
          ]
        }
      ]
    },
    {
      "name": "x", "bits": 16,
      "scope": ["inner@0x401080"],
      "entries": [
        {
          "range": ["0x401080", "0x4010C0"],
          "inline_path": ["inner@0x401080"],
          "pieces": [
            {
              "source": { "kind": "register", "register": "rcx" },
              "var_offset": 0, "bit_offset": 32, "bit_width": 16
            }
          ]
        }
      ]
    }
  ]
}
```

常量来源写法：`{"kind": "constant", "value": "0x99", "width": 8}`；
固定地址基址写法：`"base": {"kind": "address", "address": "0x7FFF1000"}`；
内存片段可单独指定 `"endianness": "big"` 覆盖快照端序。

---

## 5. 关键语义约定（复核依据）

1. **半开区间**：`start <= pc < end`。地址恰好等于某区间 `end` 时，该区间不命中；
   若下一区间以该地址为 `start` 则命中下一区间；否则 `LocationNotFoundError`。
2. **内联实例精确匹配**：查询路径与 entry 的 `inline_path` 元组逐元素相等。
   根层为 `()`；传字符串会被当作单元素路径；CLI 用重复 `-i` 构造从外到内的路径。
   因此同一 PC 地址在根路径与内联路径下可以选中不同层的同名变量（fixture 中
   `0x401080` 的 `x`：根层 `0xDEADBEEF`（32 位），内层 `0xBABE`（16 位））。
3. **位编号**：所有位号从最低位起算（bit 0 = LSB），与端序无关。端序只决定字节
   如何折叠成整数：小端下线性第 `i` 字节落在整数位 `[8i, 8i+8)`；大端下落在
   `[8*(n-1-i), 8*(n-1-i)+8)`。
4. **掩码传播**：寄存器存在时其声明宽度内所有位已知；内存按“字节是否存在”生成
   8 位粒度的已知掩码，再随 Piece 切片逐位移交；常量在其宽度内全已知。
   空洞只使对应的源位/目的位变为未知，不波及同 Piece 其他位或其他 Piece。
5. **矛盾不默选**：每个目的位收集所有 `known=True` 的贡献。取值一致 → 计入
   `value` 与 `known_mask`；取值不一致 → 置 `conflict_mask` 并生成含全部来源的
   `BitConflict`，该位从 `known_mask` 剔除、`value` 中以 0 占位。调用方必须通过
   `conflicts` 决定如何处理，库不替调用方二选一。
6. **Piece 校验**：目的窗口不得超出变量宽度；显式切片窗口不得超出源原生宽度，
   否则 `InvalidLocationError`（在求值时抛出）。

---

## 6. 验证范围与实测证据

### 6.1 自动化测试（本机实际执行）

命令：`python3 -m unittest discover -s tests -v`（Python 3.11.6，macOS Darwin）。
结果：**Ran 95 tests … OK**，退出码 0。分文件覆盖：

| 测试文件 | 数量 | 验证内容 |
| --- | --- | --- |
| `tests/test_bitutils.py` | 12 | 端序解析、整数/十六进制解析、LSB 抽取与掩码移位、LE/BE 字节折叠、字节→位掩码、hex 字节解析 |
| `tests/test_snapshot_memory.py` | 10 | 缺口读取、跨块/跨缺口读取、LE/BE 下缺口命中的位组、区间合并、寄存器宽度截断与缺失 |
| `tests/test_selection.py` | 17 | 区间起点包含、终点归属下一区间、末区间终点无匹配、hex PC、内联路径精确/嵌套/错误路径、路径归一化、重叠歧义 |
| `tests/test_evaluation.py` | 21 | 三种原子表达式、缺寄存器/缺帧基址降级、端序覆盖、常量与二补码、位截取与偏移放置、多 Piece 跨寄存器+栈、顺序无关、一致重叠、越界校验 |
| `tests/test_conflicts_gaps.py` | 7 | 单 bit 矛盾双方记录与掩码、8 bit 全面冲突序列化、空洞逐位影响、BE 缺口位组、**缺口与冲突在同一变量内交错**、缺帧基址时其他 Piece 照常 |
| `tests/test_fixture_e2e.py` | 17 | 加载 JSON fixture 的端到端断言：边界切换、128/96/48 位跨槽变量、两层同名 `x` 与嵌套 `z`、同地址不同路径、gapped 掩码、conf 双方、JSON 序列化 |
| `tests/test_api_and_cli.py` | 11 | `__all__` 导出、元组/字典访问、dict 一次性还原、CLI 各参数与 `--list-variables`、`python3 -m varrestore` 子进程、示例脚本子进程运行 |

### 6.2 合成场景 `tests/fixtures/debug_session.json` 的关键断言数值

场景为纯本地合成：目标小端 x86-64 风格，8 个寄存器，5 段共 25 字节已知内存
（`0x7FFF1050` 槽位故意只有 3/8 字节），代码区间 `[0x401000,0x401100)` 内
设置 `0x401060` 位置切换边界、`0x401080` 单层内联起点、`0x4010A0` 嵌套内联起点。

| 查询 | 期望结果 |
| --- | --- |
| `counter @ 0x40105F`（区间 A 末字节） | `value=0x2A`（eax=42），`known_mask=0xFFFFFFFF` |
| `counter @ 0x401060`（**恰好下一区间起点**） | `value=0x2B`（`[rbp+0x20]` LE u32=43），`known_mask=0xFFFFFFFF` |
| `counter @ 0x401100`（最后区间终点） | `LocationNotFoundError` |
| `big @ 0x401020` | `0x2233445566778899_1122334455667788`，128 位全已知 |
| `wide96 @ 0x401020` | `0xDDCCBBAA_ABCDEF0123456789`，96 位全已知 |
| `x @ 0x401020` 根路径（外层同名） | 32 位 `0xDEADBEEF` |
| `x @ 0x401090`，路径 `inner@0x401080`（内层同名） | 16 位 `0xBABE`（rcx 的 `[32,48)` 位切片） |
| `pair @ 0x401090` 内层 | 48 位 `0x040302010708`（rdx 低 16 位 + 栈槽低 32 位拼接） |
| `z @ 0x4010A5` 双层嵌套路径 | 8 位常量 `0x7E`；只给单层路径则 `LocationNotFoundError` |
| `gapped @ 0x401020` | `value=0x302010`，`known_mask=0x00FFFFFF`，`unknown_mask=0xFFFFFFFFFF000000`（恰好 40 个空洞位） |
| `conf @ 0x401020` | `conflict_mask=0x10`：bit 4 上 r8 低字节 `0x89` 断言 0、常量 `0x99` 断言 1；`known_mask=0xEF`，冲突双方来源均在 `conflicts[0].options` |
| `agree @ 0x401020` | 寄存器 `0x89` 与常量 `0x89` 完全一致，`value=0x89`、`known_mask=0xFF`、无冲突 |

`examples/demo_debug_session.py` 的实测输出片段（与上述断言一致）：

```
[exactly at 0x401060 -> next interval]
  variable=counter width=32 pc=0x401060 inline=<root>
  value      = 0x2B
  known_mask= 0xFFFFFFFF (32 authoritative bits)
[inline-layer same-name x (bit slice)]
  variable=x width=16 pc=0x401090 inline=inner@0x401080
  value      = 0xBABE
  known_mask= 0xFFFF (16 authoritative bits)
[gapped 64-bit stack slot]
  value      = 0x302010
  known_mask= 0xFFFFFF (24 authoritative bits)
  unknown   = 0xFFFFFFFFFF000000 (40 hole bits)
[contradictory two-source bit]
  value      = 0x89
  known_mask= 0xEF (7 authoritative bits)
  CONFLICTS = 1 bit(s) with both sources:
    bit 4: bit=0 <- register#0 (reg:r8) | bit=1 <- constant#1 (const:0x99:8)
```

### 6.3 交错与边界的额外构造验证

- **缺口 × 冲突交错**（`test_gap_and_conflict_interleaved_across_bits`）：16 位变量中，
  2 字节内存读只有首字节存在（低 8 位已知为 0、高 8 位未知），同时 16 位寄存器
  `0xFFFF` 覆盖全变量。结果低 8 位全部冲突（内存 0 vs 寄存器 1，每条冲突含
  `memory` 与 `register` 两个来源），高 8 位仅寄存器来源而一致，
  `conflict_mask=0x00FF`、`known_mask=0xFF00`。
- **端序 × 缺口位组**：大端下仅首字节 `0xAA` 存在的 2 字节读，其已知位落在源
  `[8,16)`；对该窗口切片恰好还原 `0xAA` 且掩码 `0xFF`。
- **Piece 乱序**：两个相邻 Piece 以相反顺序提供，结果数值与掩码完全相同
  （累积按目的位索引，与书写顺序无关）。
- **边界邻接通用化**：`[0x100,0x200)` 与 `[0x200,0x300)` 邻接时，`0x200` 唯一定位
  第二条；重叠区间同键命中两条则抛 `AmbiguousLocationError`。

### 6.4 验证范围的限制（如实说明）

- 本库实现的是题面定义的**位置表模型与还原语义**，不解析真实 DWARF/ELF，也不
  ptrace/附加真实进程；所有数据均为仓库内本地合成数据。
- 测试通过 `python3 -m unittest` 在本机 Python 3.11.6 实际执行；未在其他 Python
  版本或平台运行（代码仅使用 3.11 标准库语法与 `dataclasses`/`enum`/`json`/
  `argparse`/`pathlib`）。
- 未做性能/大规模压测；设计上为每变量逐位累积，适合调试器单变量/单帧规模。

---

## 7. 安全与运行边界

- 库是**离线防御性还原**工具：只读取调用方传入的快照对象或本地 JSON 文件，
  不发起网络请求、不读取凭据、不执行任何目标进程代码。
- 仓库不含任何利用、注入、规避载荷；测试与示例全部使用合成地址与合成字节。
- 运行测试/示例不需要安装任何依赖（未使用第三方包）。

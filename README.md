# stackmap — 字节码栈图核对库（Python 3.11，仅标准库）

一个插件执行平台在装载字节码时使用的**栈图（stack map）验证库**。它读取
带标签的指令、局部槽声明、引用类型的单继承树和异常处理区间，做一次
确定性的数据流不动点分析，返回每个可达块的入口栈图；发现冲突时拒绝并
附上**从入口到冲突点的路径依据**。

实现只包含题面规定的防御性核对逻辑，不涉及任何字节码生成、利用或攻击
载荷。

## 运行方法

要求 Python 3.11（开发与实测版本为 3.11.6），无第三方依赖。

```bash
# 运行全部测试（题面指定命令）
python3 -m unittest discover -s tests -v

# 命令行核对一个 JSON 程序，输出 JSON 报告；
# 合法退出码 0，发现栈图冲突退出码 1，输入损坏退出码 2
python3 -m stackmap verify examples/loop_counter.json --pretty
python3 -m stackmap verify examples/try_catch.json --pretty
python3 -m stackmap verify examples/rejected_height_mismatch.json --pretty
```

也可以用隔离模式运行测试（环境提示的保守方式）：

```bash
python3 -I -m unittest discover -s tests
```

## 目录结构

```
stackmap/
  types.py     # Type / INT / RefType / TypeHierarchy（单继承树、LCA、可赋值）
  errors.py    # Conflict / PathStep / VerificationRejected / ProgramSpecError
  model.py     # Instruction / LocalDecl / ExceptionRange / Program / Frame 与 JSON 规范化
  analyzer.py  # 块划分、CFG、工作列表不动点、合并格、异常边、严格校验、路径证据
  cli.py       # `python -m stackmap verify <file.json>`
  __init__.py  # 公开 API 导出
tests/         # 71 个 unittest（test_*.py），tests/support.py 为合成数据构造器
examples/      # 3 个本地合成 JSON 程序（2 个合法、1 个拒绝样例）
```

## 公开 API

### 高层入口

```python
from stackmap import verify, analyze_program, verify_dict

# 1) 传 Program 对象或 JSON 风格 dict；成功 -> {label: Frame}
#    失败 -> 抛 VerificationRejected（.conflict 为主冲突，.all_conflicts 为全部诊断）
maps = verify(spec_or_program)

# 2) 完整分析结果（含 ok / maps / conflicts / reachable / stats），不抛验证异常
result = analyze_program(program)
result.ok            # bool
result.maps          # dict[str, Frame]，仅含可达块，按程序顺序
result.reachable     # list[str] 块标签
result.conflicts     # list[Conflict]，按冲突位置确定性排序
result.stats         # blocks_total / blocks_reachable / worklist_pops / converged

# 3) JSON 友好入口：永远返回可序列化 dict（输入损坏时 ok=False,
#    error.kind="program_spec_error"）
report = verify_dict(spec)
```

`VerificationRejected.conflict` 是一个 `Conflict`：

```python
@dataclass(frozen=True)
class Conflict:
    kind: str                 # 见“冲突类型”表
    message: str
    path: tuple[PathStep, ...] # 入口 -> 冲突点的证据链
    block: str | None
    instruction: int | None   # 块内指令下标
    op: str | None
    details: dict             # 高度/类型/槽位等结构化细节

@dataclass(frozen=True)
class PathStep:
    block: str
    instruction: int | None   # 该步边上的指令（块内下标）
    op: str | None
    via: str | None           # branch:ifeq / goto / fallthrough / exception:... / merge-edge:...
    note: str | None
```

`Conflict.to_dict()` / `PathStep.to_dict()` 给出 JSON 形式，CLI 与
`verify_dict` 直接使用。

### 构造程序

```python
from stackmap import Program
from stackmap.model import Instruction as Ins, LocalDecl, ExceptionRange
from stackmap.types import TypeHierarchy, RefType, INT

hierarchy = TypeHierarchy({
    "java/lang/Object": None,
    "java/util/AbstractList": "java/lang/Object",
    "java/util/ArrayList": "java/util/AbstractList",
    "java/util/LinkedList": "java/util/AbstractList",
})

program = Program.from_blocks(
    blocks={
        "entry": [Ins("iconst", value=0), Ins("istore", slot=0),
                  Ins("goto", target="loop")],
        "loop":  [Ins("iload", slot=0), Ins("iconst", value=10),
                  Ins("if_icmpge", target="end"),
                  Ins("iload", slot=0), Ins("iconst", value=1),
                  Ins("iadd"), Ins("istore", slot=0),
                  Ins("goto", target="loop")],
        "end":   [Ins("iload", slot=0), Ins("ireturn")],
    },
    locals=[LocalDecl(index=0, type=INT)],   # 声明槽 0 为 int（存储约束）
    hierarchy=hierarchy,
    handlers=[],                              # ExceptionRange(...) 列表
)
```

也可以直接 `Program.from_spec(spec_dict)`，schema 见下。`Program` 还提供
`to_spec()` 做往返序列化。

### 栈图帧

```python
Frame(locals=(LocalState, ...), stack=(Type, ...))
# LocalState.status:
#   "unwritten" -> 所有来路都未写过该槽
#   "written"   -> 所有来路都写过，.type 为合并后的类型
#   "mixed"     -> 部分来路写过、部分没写（此时读槽即拒绝）
# Frame.stack 自底向上排列；每个元素是 INT 或 RefType(name)
```

JSON 报告中局部槽序列化为 `"unwritten"` / `"mixed"` / 类型名字符串
（如 `"int"`、`"java/util/ArrayList"`），栈序列化为类型名列表。

### 类型树

```python
h = TypeHierarchy({"sub": "super", "root": None})  # 严格单树：恰好一个根
h.is_assignable(RefType("java/util/ArrayList"),
                RefType("java/util/AbstractList"))  # True
h.lca_name("java/util/ArrayList", "java/util/LinkedList")
# -> "java/util/AbstractList"
```

`int` 与引用是不同类别，合流时冲突；两个引用合流取最近公共父型。

## 输入 schema（JSON / dict）

```jsonc
{
  "entry": "entry",                 // 可省略：默认第一条指令的标签，否则隐式 "entry"
  "hierarchy": {                    // sub -> direct super；null 表示根；必须是单棵树
    "java/lang/Object": null,
    "java/util/AbstractList": "java/lang/Object"
  },
  "locals": ["int", "java/lang/String"],   // 见下“局部槽声明”
  "return_type": null,              // 可选：程序返回类型约束
  "handlers": [                     // 异常处理区间，按声明顺序尝试
    {"start": "try_block", "end": "after_try",
     "handler": "catch_block", "type": "java/io/IOException"}
  ],
  // 方式 A：块映射（键即块标签，自动挂到该块第一条指令）
  "blocks": { "entry": [ {"op": "iconst", "value": 1} ] },
  // 方式 B：扁平带标签指令列表（label 标记块入口）
  "instructions": [ {"label": "loop", "op": "iload", "slot": 0} ]
}
```

- 类型写法：`"int"` 为唯一原始类型；其余字符串均为引用类型名
  （JVM 内部名风格，如 `"java/lang/Object"`）；也接受 `{"ref": "a/b"}`、
  `{"int": true}`。
- `locals` 可写为：整数 `N`（N 个无约束槽）；类型规格列表（按下标）；
  `{索引: 规格}` 映射；规格还可以是 `{"type": "int", "initial": true}`
  （`initial` 表示入口即已写，等价于方法参数）。声明类型同时是
  `istore/astore` 的存储赋值约束。
- 异常区间端点是**指令/块标签**，覆盖全局指令下标区间
  `[index(start), index(end))`——左闭右开（与 JVM 异常表一致）。
  `"type"` 省略或为 `null` 表示 catch-all；匹配规则为
  `抛出类型 <: 捕获类型`（沿继承树可赋值）。重叠时取**声明顺序中第一个
  覆盖该指令且类型匹配**的区间的处理器。

## 指令与给定栈效果

| 指令 | 操作数 | 栈效果（底→顶视角） | 说明 |
|---|---|---|---|
| `iconst` | `value:int` | `[] -> [int]` | 常量，算术/跳转的输入来源 |
| `iadd isub imul idiv irem` | — | `[int,int] -> [int]` | 二元算术，弹两个 int |
| `ineg` | — | `[int] -> [int]` | 一元算术 |
| `ifeq ifne iflt ifle ifgt ifge` | `target` | `[int] -> []` | 单 int 条件跳转，两后继：目标 + 顺序下落 |
| `if_icmpeq … if_icmpge` | `target` | `[int,int] -> []` | 双 int 比较跳转 |
| `goto` | `target` | 无栈效果 | 无条件跳转，无下落边 |
| `new` | `type`（引用） | `[] -> [type]` | 分配，压入具体引用类型 |
| `iload` / `istore` | `slot` | `[] -> [int]` / `[int] -> []` | 整型槽读写；读要求所有来路已写 |
| `aload` / `astore` | `slot` | `[] -> [槽合并类型]` / `[ref] -> []` | 引用槽读写，存储做声明类型校验 |
| `call` | `args`、`result`、`throws`，或 `descriptor` | 弹实参（按描述符顺序，自底向上），压 `result`（void 不压） | 可抛出调用；`throws` 默认 `java/lang/Throwable` |
| `return` / `ireturn` / `areturn` | 可选 | void / 弹 int / 弹 ref | 终止块，无后继；`areturn` 对照 `return_type` |

`call` 的 `descriptor` 是极简 JVM 描述符，如
`"(ILjava/lang/String;)Ljava/util/List;"`（`I`=int，`Lname;`=引用，
返回 `V`=void）。也可以直接给 `"args": ["int", "java/lang/Foo"]` 与
`"result": "java/lang/Bar"`。

未知操作码、未知标签、重复标签、继承树环或多根等属于输入/校验错误：
图构建类问题抛 `ProgramSpecError`；栈图冲突进入 `Conflict` 诊断。

## 核对语义（与题面逐条对应）

1. **正常路径**：从块入口帧出发，逐条执行指令的给定栈效果；跳转指令先
   弹出条件操作数，再把“执行后状态”同时传给 taken 目标和下落路径；
   块末按布局产生 fall-through 边。
2. **异常路径**：对每条可抛出调用，若存在选中的处理器，则处理器入口帧为
   `Frame(locals = 该指令执行前的局部槽快照, stack = (抛出异常类型,))`——
   调用前操作数栈上的参数/残留全部丢弃，只保留一个异常对象。
3. **合流**：同一标签的所有入口帧逐位置合并：
   - 栈高度必须相等，否则 `stack_height_mismatch`；
   - 两个引用类型取最近公共父型（LCA）；`int` 与引用不可合流，报
     `reference_type_conflict`；
   - 局部槽按“每条来路的写状态”合并：全部 `written` 才为 `written(类型合流)`；
     任一来路 `unwritten` 则为 `mixed`；`iload/aload` 遇到
     `unwritten/mixed` 报 `local_not_definitely_written`。
4. **循环算到稳定**：工作列表不动点，帧只沿格序单调上升，直到所有块入口
   帧不再变化（结果 `stats.converged=true` 与 `worklist_pops` 可查）。
   测试中专门构造了循环头类型由 `ArrayList` 经回边合并加宽到
   `AbstractList` 并二次处理后稳定的用例。
5. **输出**：`verify`/报告给出**每个可达块**的入口栈图；不可达块不出现。
6. **拒绝依据**：每条冲突带 `path`——在静态 CFG 上 BFS 出的
   `entry → … → 冲突块/冲突指令` 证据链；合流冲突还会标出具体来源边
   （如 `then` 块的 `goto`）；“某条来路未写槽”的读错误会额外记录并展示
   那条未写边的路径。
7. **重叠异常区**：区间按声明顺序筛选，第一个“覆盖该指令且捕获类型匹配”
   的区间决定唯一异常目标；类型不匹配的靠前区间会被跳过。

## 冲突类型

| kind | 含义 |
|---|---|
| `stack_height_mismatch` | 合流处操作数栈高度不一致（含处理器入口混入普通边） |
| `reference_type_conflict` | 合流类型无法合并（int↔引用、无公共父型、槽类型冲突） |
| `type_mismatch` | 操作数类型与指令要求不符（算术、跳转、调用实参、返回值等） |
| `stack_underflow` | 栈上操作数不足 |
| `local_not_definitely_written` | 读槽时并非所有来路都写过该槽 |
| `local_type_mismatch` | 槽中类型与读操作码/声明类型不符 |
| `invalid_local_slot` | 槽下标超出声明数量 |
| `unknown_op` | 不支持的操作码 |
| `program_spec_error`（仅 `verify_dict` 报告） | 输入 schema/图结构/继承树本身非法 |

## 验证范围与实测证据

所有验证均使用仓库内**本地合成数据**（`tests/support.py` 中的小型单继承树：
`Object ← Throwable/Exception/IOException/FileNotFoundException、
RuntimeException` 与 `Object ← AbstractList ← ArrayList/LinkedList` 等），
未访问网络、未读取任何凭据、未安装依赖。

实测命令与结果（本机 Python 3.11.6，Darwin）：

- `python3 -m unittest discover -s tests -v` → **Ran 71 tests … OK**
  （退出码 0）。
- `python3 -I -m unittest discover -s tests` → **Ran 71 tests … OK**。
- `python3 -m compileall -q stackmap tests` → 通过。
- `python3 -m stackmap verify examples/loop_counter.json` → `ok: true`，
  循环头 `loop` 入口局部槽为 `int`，`converged: true`。
- `python3 -m stackmap verify examples/try_catch.json` → `ok: true`；
  `catch_block` 入口栈恰为 `["java/io/FileNotFoundException"]`，
  局部槽 0 为 `int`（调用前 `istore` 的快照），槽 1 未写。
- `python3 -m stackmap verify examples/rejected_height_mismatch.json` →
  `ok: false`，`kind=stack_height_mismatch`，路径
  `entry#1(ifeq) → then#1(goto) → merge`，CLI 退出码 1。

测试文件与覆盖：

- `tests/test_types.py`：LCA、可赋值方向、环/多根拒绝、描述符解析、类型合流。
- `tests/test_basic.py`：五类指令的正常栈效果、精确入口图、调用描述符/
  实参校验、槽越界、扁平/块两种输入、dict API、`VerificationRejected`。
- `tests/test_merges.py`：菱形 LCA 合流、高度冲突路径、int/引用冲突、
  单路径漏写导致 `mixed`、双路径写后 LCA、部分写但不读允许、入口初始化槽。
- `tests/test_loops.py`：计数循环精确图与收敛、引用加宽循环二次迭代稳定在
  LCA、加宽后具体类型消费者被拒、回边高度冲突。
- `tests/test_exceptions.py`：异常帧=前置局部+单异常栈、继承匹配、
  重叠区间首个匹配胜出、类型过滤后顺延、catch-all、无匹配不建边、
  处理器高度合流冲突、多抛出点异常类型 LCA、正常/异常路径交错、
  JSON handler schema。
- `tests/test_path_evidence.py`：六类缺陷的路径不变量（起点为 entry、
  块均存在、指令冲突终点为出错操作、合流路径含来源边、异常对象携带主冲突）。
- `tests/test_api_dict.py`：`verify_dict` 报告形状、失败路径、规格错误、
  CLI 三个退出码、示例文件冒烟。
- `tests/test_edge_cases.py`：入口标签规则、宽松树无公共父型转为冲突、
  区间右端点排他、三重重叠按类型+顺序选择、JSON 双根树规格错误。

**明确不在本次范围内**（如实记录）：不解析真实 `.class` 文件或字节码二进制；
不建模 `long/double` 的双槽类别（所有值按单槽高度计数）；不支持接口多继承
（题面限定单继承树）；不实现 JVM 完整校验器（如 `checkcast/instanceof`、
`monitor`、子例程/jsr、StackMapTable 属性解析）；未做性能/大规模压测；
异常未被区间覆盖时按“异常传出程序、图中无处理器边”处理，不单独判失败。

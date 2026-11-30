# scopegroup — 结构化并发异常汇集模块

运行时会执行一组**嵌套的并发任务**：父作用域退出时等待全部子任务，而
清理动作自身也可能失败。本模块不执行任何并发，只消费一段确定性的生命周期
事件流，重建结构化并发语义下的异常树，并支持处理器按类别取走部分叶子、
重抛剩余树。

仅使用 Python 3.11 标准库，无第三方依赖。

## 目录结构

```
scopegroup/
  __init__.py      公开 API 汇总
  events.py        五种生命周期事件（frozen dataclass）
  errors.py        异常类型、不可变 ErrorTree、split/drain/reraise
  aggregator.py    事件折叠引擎（增量 API + 函数式入口）
tests/
  test_build.py        建树、创建次序、同拍结束、剪枝、清理归属
  test_cancellation.py 外部/内部取消区分、根因去重、交错场景
  test_handlers.py     处理器取走/剩余树/重抛、非法事件流
  _helpers.py          测试用合成异常类型
demo.py                端到端合成数据演示（非测试）
```

## 公开 API

### 事件（`scopegroup.events`，也可从 `scopegroup` 直接导入）

| 事件 | 含义 |
| --- | --- |
| `Created(node_id, parent_id=None, is_scope=False)` | 创建任务或嵌套作用域；`parent_id=None` 为根作用域 |
| `Raised(node_id, error)` | 任务/作用域主体抛出异常 |
| `ExternalCancel(node_id, cause=None)` | 外部取消；相同 `cause` 令牌视为同一次取消 |
| `CleanupDone(node_id, error=None)` | 任务清理完成；`error` 表示清理自身失败 |
| `ScopeClosed(node_id)` | 作用域到达关闭/汇合点 |

### 异常与树（`scopegroup.errors`）

- `StructuredError`：本包异常基类。
- `ExternalCancellation`：外部取消产生的根因叶子，始终保留。
- `InternalCancellation`：兄弟失败引发的内部取消记录，仅用于可观测性，
  其 `cause` 指向归因的首个失败叶子；**吸收、不进入树**。
- `MalformedEventStream`：事件流违反生命周期次序。
- `ErrorTree(owner_id, errors)`：不可变异常树节点。`errors` 元素为裸异常
  叶子或嵌套 `ErrorTree`；提供 `leaves()`、`split(predicate)`、结构相等、
  可读的 `str()` 渲染。

### 引擎（`scopegroup.aggregator`）

- `ScopeAggregator()`：增量式引擎。
  - `feed(event)`：逐条应用事件。
  - `result(node_id=None)`：返回该作用域的剪枝结果——`ErrorTree`、单个裸
    异常，或成功时的 `None`。
  - 可观测性：`owner_of(error)`、`internal_cancellation(node_id)`、
    `internal_cancellations()`、`externally_cancelled(node_id)`、
    `is_finished(node_id)`、`is_closed(node_id)`、`creation_order(node_id)`、
    `descendants(node_id)`。
- `aggregate_events(events, root_id="root")`：函数式一次性入口，自动创建
  并关闭根作用域，返回 `(tree, aggregator)`。

### 处理器（`scopegroup.errors`）

- `split_tree(tree, predicate) -> (matched, remaining)`：按叶子谓词二分，
  两侧都保持拓扑与创建次序，空层剪枝，单侧可为 `None` 或裸叶子。
- `drain(tree, predicate, handler=None)`：取走匹配叶子（可选回调接收叶子
  列表），返回仍需重抛的剩余树。
- `reraise(tree)`：`None` 为空操作；裸叶子直接抛；`ErrorTree` 翻译为
  PEP 654 `ExceptionGroup`，嵌套拓扑与次序保持不变。

## 核心语义决策

1. **外部取消 vs 内部取消**
   - 外部取消是显式 `ExternalCancel` 事件，属于真实根因，生成一个
     `ExternalCancellation` 叶子，并标记 `externally_cancelled`。
   - 内部取消在 `ScopeClosed` 时由引擎合成：作用域树中已存在任一失败时，
     仍无错误、也未被外部取消的叶子任务被拆除，记录为
     `InternalCancellation`，归因到该作用域的首个失败叶子（深度优先、
     创建次序），但不产生树叶子。

2. **同一根因只出现一次**
   - 同一异常对象（按 `id()`）无论被投递几次，只在首次到达的节点保留。
   - 共享 `cause` 令牌的多个 `ExternalCancel` 合并为同一个取消叶子；
     不带令牌的事件各自独立。

3. **清理错误的归属**
   - `CleanupDone` 携带的错误是新根因，追加在所属任务自身主体错误之后，
     可通过 `owner_of` 验证；它同样可能触发其余兄弟的内部取消。

4. **创建次序稳定**
   - 每层条目的次序只取决于 `Created` 的相对次序；即使两个兄弟“同拍”
     结束、失败事件逆序到达，输出树与 split 后的剩余树次序不变。

5. **空包装层不留存**
   - 只有作用域产生分组层，任务不产生包装（其多个错误作为叶子平铺在
     父作用域组内，归属由 `owner_of` 追踪）。
   - 递归剪枝：空组删除；仅剩单个裸叶子的组扁平化为该叶子；含嵌套组的
     单条目组保留以维持拓扑。`split` 的两侧应用同一规则。

6. **事件流校验**：未知节点/父级、重复 id、根非作用域、任务未完成清理
   即关作用域、嵌套作用域未关、重复清理/关闭、关闭后再创建或投递错误等，
   一律抛 `MalformedEventStream`。

## 运行方法

```sh
# 完整测试（题面指定命令）
python3 -m unittest discover -s tests -v

# 警告升级为错误
python3 -W error -m unittest discover -s tests

# 隔离模式（不注入当前目录，需显式给出路径）
python3 -I -c "import sys; sys.path.insert(0,'.'); \
import unittest; r=unittest.TextTestRunner(verbosity=2).run( \
unittest.defaultTestLoader.discover('tests')); \
sys.exit(0 if r.wasSuccessful() else 1)"

# 端到端合成数据演示
python3 demo.py
```

## 验证范围（实测）

共 46 个单元测试，全部通过；另在 `-W error` 与 `python3 -I` 隔离模式下
复跑通过，`py_compile` 全部模块通过，`demo.py` 端到端输出人工核对。

- **正常场景**：全部成功返回 `None`；单错误扁平化为裸叶子；单任务多错误
  保持事件次序；嵌套作用域分组保留与单层扁平化。
- **边界**：空子树剪枝、仅清理失败、裸叶子 split、`split(None)`、
  `reraise(None)` 空操作、全部匹配/全不匹配、单例组扁平化。
- **交错与同拍**：失败事件逆序到达仍按创建次序；失败 + 清理失败 + 外部
  取消混合交错；嵌套作用域内失败归因。
- **取消区分**：内部取消吸收并归因、外部取消成叶、跨作用域共享取消令牌
  去重为单叶、无令牌的多次外部取消各自独立。
- **根因唯一**：同一异常对象重复投递、同一清理错误对象重复出现均只保留
  一次，归属首个到达节点。
- **处理器**：按类别取走部分叶子后拓扑保持、剩余树剪枝、翻译为
  `ExceptionGroup` 重抛且嵌套保持。
- **非法流**：12 类畸形事件流均断言抛出 `MalformedEventStream`。

未覆盖项：本模块是纯事件折叠器，不模拟真实线程/任务调度与时钟；
“同拍”通过合成事件的排列来建模，而非真实并发竞态。

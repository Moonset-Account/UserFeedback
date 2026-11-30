# 可重放的内存行级触发器执行层

一个零依赖（仅 Python 3.11 标准库）的内存关系库行级触发器执行层。输入被
限制为**主键表的增 / 删 / 改**、BEFORE/AFTER 触发时机与**有条件派生写**；
同一语句可携带多行，触发器内部还能发出嵌套子语句。规则选择失败时，可在
**丢弃当前行（含派生写）/ 丢弃整条外层语句 / 结束整个事务**三种处置中
明确选择。所有输入为不可变数据、触发器函数无状态，因此同一份脚本可反复
重放并产生逐字节相同的结果。

## 目录结构

```
workspace/
├── trigger_engine/
│   ├── __init__.py     # 公开 API 汇总再导出
│   ├── model.py        # Schema/TableSpec/Statement/Trigger/Script 不可变模型
│   ├── policies.py     # Policy 枚举：ROW / STATEMENT / TRANSACTION
│   ├── errors.py       # RuleViolation / TriggerDepthExceeded
│   ├── context.py      # TriggerContext：读取视图、NEW/OLD、ctx.exec 子语句
│   ├── engine.py       # Engine：行/语句/事务三级快照与失败收口
│   ├── records.py      # ExecRecord 父子执行树、ExecutionResult、重放签名
│   ├── reporter.py     # 文本报告：最终表 + 父子执行记录树
│   └── scenarios.py    # 本地合成的两个规定回放场景与递归深度场景
├── tests/              # unittest 测试（48 个用例，5 个模块）
├── demo.py             # 两个场景的可执行回放演示
└── README.md
```

## 公开 API

### 1. 表结构与输入模型（`trigger_engine.model`）

| API | 说明 |
| --- | --- |
| `TableSpec(name, columns, key_column="id")` | 主键表定义；主键列自动并入列集合，列名重复会报错 |
| `Schema([TableSpec, ...])` | 表定义集合，按表名索引 |
| `insert_row(table, *rows, label=None)` | 多行 INSERT 语句 |
| `update_row(table, *rows, label=None)` | 多行 UPDATE；每行含主键 + 待改列（changes 语义，未给列保持不变） |
| `delete_row(table, *rows, label=None)` | 多行 DELETE；每行只需主键 |
| `Trigger(ordinal, table, event, timing, fn, name=None, when=None)` | 行级触发器；`ordinal` 为稳定声明序号（全局唯一），`event∈{INSERT,UPDATE,DELETE}`，`timing∈{BEFORE,AFTER}`，`when(ctx)` 为可选条件谓词 |
| `Script(schema, triggers, statements, initial_data=None)` | 一次事务的完整可重放输入；构造期即完成全部静态校验 |

### 2. 失败策略（`trigger_engine.policies.Policy`）

| 策略 | 语义 |
| --- | --- |
| `Policy.ROW` | 恢复行级快照：当前行连同它发出的全部派生写一起丢弃，外层语句继续处理后续行 |
| `Policy.STATEMENT` | 恢复语句级快照：整条外层语句（含此前已成功的行与所有派生写）丢弃，事务继续下一条语句 |
| `Policy.TRANSACTION` | 恢复事务快照：整个事务的写入全部回滚，后续语句标记 skipped 不再执行 |

### 3. 触发器上下文（`TriggerContext`）

* `ctx.old` / `ctx.new`：OLD/NEW 行（INSERT 无 OLD，DELETE 无 NEW）；
  BEFORE 触发器可原地修改或整体替换 `ctx.new`，引擎在应用前取回。
* `ctx.table_rows(table)` / `ctx.get_row(table, key)`：当前工作存储的
  **深拷贝只读视图**。被丢弃的派生写已通过快照恢复从工作存储移除，
  因此后续触发器不可能读到它们。
* `ctx.exec(statement)`：发出嵌套子语句，返回成功应用的行数；嵌套语句
  作为子节点挂在当前触发器记录下。
* `ctx.reject(message, policy)`：声明规则失败（等价于
  `raise RuleViolation(...)`）。
* 便捷属性：`is_insert / is_update / is_delete / key_value()`。

### 4. 引擎与结果（`trigger_engine.engine.Engine`）

```python
Engine(max_trigger_depth=8,
       depth_policy=Policy.TRANSACTION,
       integrity_policy=Policy.ROW)
result = engine.run(script)
```

* `max_trigger_depth`：递归触发深度界限，在"发出嵌套语句"那一刻检查；
  越界抛 `TriggerDepthExceeded`（`RuleViolation` 子类），策略可配。
* `integrity_policy`：内置完整性错误（主键冲突、目标行不存在、未知列、
  INSERT 缺列等）的处置策略，默认 ROW。
* `ExecutionResult`：
  * `final_tables`：表名 → 主键 → 行的最终内容；
  * `records`：顶层执行记录列表，每条含 `children` 形成父子树；
  * `outcome`：`committed` / `aborted`，`abort_message` 记录中止原因；
  * `flat_records()`：先序扁平视图（父子关系仍由 `parent_id` 表达）；
  * `table_rows(table)`：按主键排序的行，便于断言；
  * `replay_signature()`：稳定 JSON 签名，两次重放相等即可重放证明。
* `render_report(result, title=...)`：渲染"事务结局 + 最终表 + 父子执行
  记录树"文本。

### 执行记录状态

| 状态 | 含义 |
| --- | --- |
| `fired` (✓) | 正常执行完成 |
| `skipped` (○) | `when` 谓词为假，触发器未执行 |
| `undone` (⊘) | 曾执行，但副作用随祖先范围回滚被撤销 |
| `rolled_back` (↺) | 语句作用域整体回滚 |
| `failed` (✗) | 自身抛出规则失败，记录携带 `policy` |

## 运行方法

```bash
# 运行全部测试（题面指定命令）
python3 -m unittest discover -s tests -v

# 运行两个规定场景的回放演示（含重放签名自检）
python3 demo.py
```

仅使用标准库，无需安装任何依赖、无需联网。

## 执行模型与关键语义

1. **逐行触发单元**：一条多行语句按声明顺序逐行处理；每行先跑 BEFORE
   触发器，再应用行变更，最后跑 AFTER 触发器。
2. **稳定触发顺序**：同表同事件同时机的触发器严格按 `ordinal` 升序，
   序号全局唯一，脚本构造时即排序，执行期无任何不确定排序。
3. **三级快照回滚**：行帧、语句帧、事务帧各自保存进入作用域时的工作
   存储深拷贝。规则异常按策略向上传播，由对应收口统一恢复快照——
   ROW 在行内消化并继续下一行，STATEMENT 丢弃整句，TRANSACTION 回滚
   整个事务。
4. **派生写隔离**：回滚即把工作存储恢复到快照，被丢弃的派生修改物理
   上不再存在，后续触发器的读取视图（深拷贝）天然看不到它们。
5. **嵌套语句**：`ctx.exec` 产生的语句节点挂在触发器记录下，深度在
   发语句时递增；嵌套语句的 ROW 失败只影响其内部行，STATEMENT 失败
   整体丢弃该嵌套语句而父触发器继续，TRANSACTION 失败冒泡到顶层中止。
6. **可重放**：模型全部冻结、记录节点按执行顺序分配稳定 `node_id`、
   无时间戳 / 随机源；`replay_signature()` 对完整结果做规范化 JSON
   序列化，重放一致性由测试逐字节断言。

## 本地合成验证范围

全部数据为本地合成，无真实目标、无网络访问。48 个 unittest 用例覆盖：

* **基础机制**（`test_basic_engine.py`）：增删改正常路径、多行声明顺序、
  BEFORE 改写 NEW、AFTER 可见已应用行、ordinal 顺序、重复序号拒绝、
  `when` 跳过、UPDATE 的 changes 语义、主键冲突 / 目标不存在 / 未知列。
* **三种策略**（`test_policies.py`）：ROW 只丢失败行及其派生写、
  STATEMENT 丢整句且下一句继续、嵌套语句 STATEMENT 失败父触发器继续、
  TRANSACTION 全量回滚并停止后续语句、嵌套 TRANSACTION 冒泡中止外层。
* **视图隔离与深度**（`test_visibility_and_depth.py`）：被丢弃派生写对
  后续触发器不可见、语句级回滚后新语句视图干净、读取视图为深拷贝不可
  篡改、深度 0/1/2 界限在 ROW 与 TRANSACTION 策略下的不同结果。
* **规定场景回放**（`test_scenarios_replay.py`）：两个场景的最终表、
  记录父子关系、失败策略标记，以及每个场景两次执行的签名逐字节一致。
* **模型与报告**（`test_model_and_report.py`）：全部输入校验、记录树
  序列化、回滚标记规则、报告渲染内容。

### 两个规定回放场景（`trigger_engine/scenarios.py`）

* **回放一 `build_row_failure_scenario()`**：一条 3 行 INSERT，第二行
  数量为负触发 ROW 失败。实测：物料表与审计表只保留 A、C；探针触发器
  记录的可见日志在 C 行为 `log-A,log-C`，证明 B 的派生写 `log-B` 从未
  进入后续触发器的读取视图。
* **回放二 `build_nested_failure_scenario(policy)`**：转账 AFTER 触发器
  依次发出"审计 / 扣款 / 入账"三条嵌套子语句，第二笔转账超上限失败。
  ROW 策略下第一笔转账及其派生写保留（cash 100→50、bonus 50→100）；
  STATEMENT 策略下整句回滚，余额恢复初始值，第一行的全部记录标 `undone`；
  TRANSACTION 策略下事务中止并恢复事务快照。

## 复核依据

本 README 描述的行为均以实际执行和断言为依据：`python3 -m unittest
discover -s tests -v` 48 个用例全部通过，`demo.py` 内置两次重放签名
断言并实际打印最终表与父子执行记录。无任何依赖外部服务或凭据的步骤。

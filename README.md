# reinterp — 续延与嵌套资源域小解释器

一个纯 Python 3.11（无第三方依赖）的小解释器，实现题面要求的：

- 顺序指令、带**进入 / 离开钩子**的嵌套资源域；
- **捕获（capture）**、**跳转（jump）**与**有界分支（branch）**；
- 每次进入资源域都创建**新实例**，同一条源码指令的多次进入也相互区分；
- 跳转按当前栈与目标续延栈的**公共实例前缀**（按对象同一性，而非域名）切换：
  先依次退出多余域，再由外到内进入目标域，目标槽位一律创建新实例；
- 钩子规则：**退出先弹栈再跑钩子；进入先跑钩子，正常返回才压栈**；
- 钩子自身可以请求跳转，跳转立即生效；切换中途再次跳转时，以**已经完成的
  退出 / 进入后的实际栈**重新计算前缀；
- 续延分两类：可多次复入（multi）与只能恢复一次（one-shot）。one-shot 在
  **首次跳转被接受的瞬间**即标记已用（早于任何钩子执行）；之后任何位置
  （包括另一个钩子内部、切换中途）再跳都会在调用处报 `ContinuationError`。

## 目录结构

```
reinterp/
  __init__.py     # 公开 API 汇总导出
  model.py        # 指令、Domain、Program 构建与静态校验
  engine.py       # Interpreter：栈、钩子、捕获、跳转、分支、步预算
  trace.py        # render_trace：事件轨迹的可读文本渲染
tests/
  test_resource_basics.py    # 进入/离开次序、实例唯一性、钩子时序
  test_jumps.py              # 公共前缀切换、身份比较、两类续延、调用处报错
  test_hook_jumps.py         # 钩子内跳转、中途改道、嵌套钩子里的一次性报错
  test_branch_and_budget.py  # 有界分支、步预算、空栈 Leave
  test_build_validation.py   # 程序构建期校验
  test_trace.py              # 事件结构与渲染
  test_run_isolation.py      # 重复运行隔离、捕获快照独立性
examples/
  demo.py                    # 端到端组合场景演示
```

## 指令集

| 指令 | 含义 |
| --- | --- |
| `Nop()` | 空操作，前进到下一条 |
| `Enter(domain)` | 先跑进入钩子；钩子正常返回后才压入新实例 |
| `Leave()` | 先弹出栈顶实例，再跑该域的离开钩子；空栈时报 `RuntimeResourceError` |
| `Capture(name, oneshot=False)` | 捕获下一条指令的 PC 与当前资源栈快照（仅主程序可用） |
| `Jump(continuation)` | 按公共实例前缀切换资源栈并恢复到捕获点 |
| `Branch(remaining, target=label)` | 计数器 > 0 时减一并跳转，到 0 后顺序下落；计数器属于该指令，复入不重置 |
| `Label(name)` | 伪指令，给位置命名，不占运行步数（仅主程序可用） |

钩子内只允许 `Nop` / `Enter` / `Leave` / `Jump`；`Capture`、`Branch`、`Label`
在构建期即被拒绝。

## 公开 API

```python
from reinterp import (
    # 指令
    Nop, Enter, Leave, Capture, Jump, Branch, Label,
    # 程序结构
    Domain, Program, DomainInstance, Continuation,
    # 执行
    Interpreter, RunResult,
    # 异常
    InterpError, ProgramBuildError, StepLimitExceeded,
    ContinuationError, RuntimeResourceError,
    # 轨迹
    render_trace,
)

program = Program(
    instructions=[...],          # 有序指令列表
    domains=[Domain(name, enter_hook=[...], leave_hook=[...]), ...],
)
result = Interpreter(program).run(max_steps=100)   # None 表示不限步数
```

`RunResult` 字段：

- `ok` / `error` / `steps` / `max_steps`；
- `events`：结构化事件列表，类型包括
  `step`（每执行完一条指令一条，含当时活动资源快照 `resources` 与帧链 `frame`）、
  `hook`（钩子调用，含 `outcome: return|jump|error`）、
  `enter` / `exit`（实例生命周期，跳转引发的带 `reason="jump"` 与 `continuation`）、
  `capture`、`jump`、`branch`、`error`；
- `final_stack`：终止时的域实例栈；
- 便捷属性：`resource_trace`、`hook_trace`、`resource_events`。

`Interpreter.continuation_info()` 返回各续延的 `pc / oneshot / used / stack`
快照，用于断言 one-shot 的标记时机。

## 运行方法

```bash
# 测试（题面指定命令）
python3 -m unittest discover -s tests -v

# 端到端演示
python3 -m examples.demo
```

仅使用标准库，无需安装任何依赖；全部数据为本地合成数据，程序不访问网络、
不读取任何凭据。

## 关键语义的实现约定

1. **步数**：主程序与钩子中的每条指令执行各计一步；指令开始前检查预算，
   预算耗尽抛 `StepLimitExceeded`，因此被拦指令没有 `step` 事件，错误事件
   记录抛出时的帧链与资源快照。
2. **跳转切换**（`Interpreter._perform_jump`）：
   - 前缀比较使用 `is`（同一 `DomainInstance` 对象），域名相同但实例不同
     不计入公共前缀；
   - 退出阶段：逐个 `pop`（先发 `exit` 事件）再跑离开钩子；
   - 进入阶段：先跑进入钩子，正常返回后新建实例并压栈、发 `enter` 事件；
   - 切换中钩子里再次抛出跳转时，外层切换被中止，内层 `while` 用**当前
     实际栈**重新计算前缀，保证后续切换只基于已完成的退出 / 进入。
3. **one-shot 时机**：`Jump` 分发时先校验、再立刻置 `used=True`，之后才发
   `jump` 事件并抛出内部控制转移异常；因此“接受后又被钩子改道”不影响
   已用状态，第二次跳转一律在调用处失败。
4. **捕获快照**：保存栈列表的副本与实例对象引用；之后原栈如何增删都不
   影响快照，跳转目标始终以快照中的实例对象做同一性比较。
5. **运行隔离**：同一个 `Interpreter` 可多次 `run()`，每次开始时重置事件、
   栈、续延表、分支计数器、实例编号与步数。

## 验证范围（本地合成数据，均基于实际执行与断言）

共 46 个测试，覆盖：

- 正常场景：嵌套进入 / 离开的 LIFO 次序；同指令重复进入产生不同实例 id；
  每步活动资源快照；进入钩子先于压栈、离开钩子晚于弹栈的可观察证据；
- 跳转边界与交错：
  - 发散栈的由内向外退出、目标缺失域的由外向内新建；
  - 前缀按实例同一性而非域名；
  - 捕获快照与后续栈变更相互独立；
  - 离开钩子弹栈后改道、进入钩子跳转导致不压栈；
  - 切换中途被钩子改道后从部分栈状态重新切换；
  - one-shot 在普通二次跳转、嵌套切换钩子内二次跳转两种情形下都在
    调用处报错，且首次接受即标记已用；
  - 未知续延名在调用处报 `ContinuationError`；
- 有界分支：按 bound 取走若干次后下落、零 bound 立即下落、计数器随指令
  持久化不被复入重置；
- 步预算：0 步即停、钩子指令共享预算、`None` 不限步数、负数抛 `ValueError`；
- 错误路径：空栈 `Leave`（主程序与钩子内两种帧链）；
- 构建期校验：未知域、重复域名 / 标签 / 续延名、非法分支目标与负 bound、
  钩子内禁用指令、空程序等；
- 轨迹：文本渲染包含步骤 / 钩子 / 生命周期 / 跳转 / 错误行，事件字段集合
  稳定；
- 隔离：同一解释器重复运行、同一程序两个解释器、捕获快照独立性。

`examples/demo.py` 是一个实际运行的组合场景：有界分支制造一次重试，
离开钩子跳转 one-shot 续延，切换退出第二个同类域时其离开钩子再次跳转
同一续延而在调用处报错，演示输出包含完整钩子日志与每步活动资源。

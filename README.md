# capaudit — 多硬件架构服务能力声明核对库

面向发布审核的能力（capability）声明核对工具。一个发布包包含若干硬件架构
（如 `aa64`、`armv7`）的服务清单，系统启动后才按架构与运行模式启用相应
授权。本库在发布阶段离线核对：

- 能力按 **语义名** 识别；同一裸编号在不同架构含义不同时 **不等价**；
- 按服务进程森林计算继承、清除与模式条件授权后的有效能力；
- 输出每条 **超额能力** 的完整继承/授权路径；
- 输出 **实际已撤去** 的授权（子服务清除继承能力）；
- 运行模式切换后列出 **仍依赖旧祖先进程** 的能力与 **需要重新确认** 的能力；
- 未知架构、未声明编号、未知父服务、父链环统一记为 **待核**，不抛异常。

仅依赖 Python 3.11 标准库，无第三方依赖。

## 目录结构

```
capaudit/
  __init__.py     # 公开 API 导出
  models.py       # 数据模型与枚举（冻结 dataclass）
  loader.py       # 嵌套字典 -> Package 装载器
  engine.py       # Reconciler 核对引擎
tests/
  fixtures.py     # 本地合成发布包（含冲突编号、环、未声明编号等）
  test_*.py       # 54 个 unittest 用例
examples/
  demo.py         # 端到端演示
```

## 运行方法

```bash
# 完整测试（题目指定命令）
python3 -m unittest discover -s tests -v

# 隔离模式（忽略环境变量与当前目录注入，验证无隐藏依赖）
python3 -I -m unittest discover -s tests -v

# 端到端演示
python3 -I examples/demo.py
```

## 公开 API

### 输入模型（`capaudit.models`）

| 类型 | 说明 |
| --- | --- |
| `Package(architectures)` | 发布包，架构名 -> `ArchitectureSpec` |
| `ArchitectureSpec(name, capability_map, services)` | 单架构；`capability_map` 为 `{裸编号: 语义名}` |
| `ServiceSpec(name, parent, grants, mode_grants, clears, minimum, modes)` | 单服务进程声明 |
| `load_package(data)` | 从普通字典（JSON/YAML 解析结果）装载，编号键允许字符串 |

`ServiceSpec` 字段：

- `grants: tuple[int, ...]` —— 直接授权的本地编号；
- `mode_grants: tuple[tuple[模式, tuple[int, ...]], ...]` —— 仅在指定模式生效；
- `clears: tuple[int, ...]` —— 从继承链清除的编号；
- `minimum: tuple[int, ...]` —— 获准的最小能力编号；
- `modes: tuple[str, ...] | None` —— 该进程运行的模式，`None` 表示全模式。

### 核对引擎（`capaudit.Reconciler`）

```python
from capaudit import Reconciler, load_package

pkg = load_package(data)
r = Reconciler(pkg)

r.number_collisions()
# ((12, (("aa64", "net_raw"), ("armv7", "setuid"))), ...)
# 裸编号相同但语义不同的冲突清单，审核时不可视作等价能力

report = r.audit("aa64", mode="normal")            # -> AuditReport
switch = r.switch_mode("aa64", "boot", "normal")   # -> SwitchReport
```

### 输出模型

`AuditReport`：

- `services: dict[str, ServiceAudit]` —— 每服务的 `effective`（语义名 ->
  `CapabilityState`，含完整 `origins` 溯源链）、`minimum_semantics`、
  `excess`（`ExcessFinding`，含 `inheritance_chain` 与人类可读 `explanation`）、
  `removals`（`RemovalFinding`，实际撤去的授权）；
- `all_excess()` / `all_removals()` —— 报告级汇总；
- `pending: tuple[PendingItem, ...]` —— 待核条目；
- `number_collisions` —— 整包编号语义冲突。

`SwitchReport`：

- `stale_ancestor` —— 仍依赖旧祖先进程（新模式下停用）的能力，含
  `nearest_stale_ancestor` 与 `inactive_chain`；
- `reconfirm` —— 授权带旧模式条件、切换后须重新确认的能力；
- `old_audit` / `new_audit` —— 切换前后两份完整审计；
- `pending` —— 两次审计待核条目的去重并集。

枚举：`GrantKind`（`inherited` / `direct` / `mode`）、
`PendingKind`（`unknown_arch` / `undeclared_number` /
`unknown_parent` / `parent_cycle`）。

## 语义与判定规则

1. **语义识别**：所有比较在语义名空间进行。架构本地编号先经
   `capability_map` 翻译；翻译不了的编号不参与有效能力计算，记
   `undeclared_number` 待核。`number_collisions()` 显式暴露同编号异义冲突。
2. **有效能力计算**（父在前、子在后的拓扑序）：
   1. 子服务继承父服务的全部有效能力，溯源链追加 `INHERITED` 跳；
   2. `clears` 命中当前有效能力时删除并记一条 `RemovalFinding`（清除未持有的
      能力为空操作，不产生撤去记录）；
   3. `grants` 直接授权在本服务 **重置溯源链**；
   4. `mode_grants` 仅当模式匹配时生效，同样重置溯源链。
3. **超额判定**：有效语义集合减去最小能力语义集合，每条超额附完整溯源与
   可读说明（最初授权点 + `initd -> ... -> 当前服务` 继承路径）。
4. **模式切换**：
   - 旧模式有效、且溯源链上存在新模式停用祖先的能力 -> `stale_ancestor`；
     新模式下自身已停用的进程不产生运行期发现；
   - 溯源链含旧模式条件授权的能力 -> `reconfirm`；两类发现允许重叠；
   - 同时返回新旧两份 `AuditReport`，可直接核对切换导致的授权增减。
5. **异常输入不抛出语义异常**：未知架构返回空服务报告并整体待核；未知父
   服务按根服务处理（自身授权仍审计）；父链环成员跳过继承计算并待核。

## 本地合成数据与验证范围

合成数据（`tests/fixtures.py`）刻意覆盖：

- 两架构冲突编号 `12`（`aa64=net_raw` vs `armv7=setuid`）与同语义异编号；
- 三级继承链、清除继承能力、清除未持有能力、清除后重新授权；
- 直接授权与模式条件授权（`boot` / `maint` / `normal`）；
- 仅单模式运行的祖先进程与全模式运行的后代（切换交错场景）；
- 未声明编号出现在 `grants` / `mode_grants` / `clears` / `minimum` 四个位置；
- 未知父服务、自环与双节点父链环、空清单、无授权服务、森林兄弟进程。

54 个用例（普通模式与 `python3 -I` 隔离模式均实测通过）分组：

| 文件 | 覆盖范围 |
| --- | --- |
| `test_semantics_and_architectures.py` | 编号冲突、语义比较、未知架构待核 |
| `test_inheritance_clearing.py` | 继承链、清除/撤去、超额溯源、待核分类 |
| `test_mode_switch.py` | 模式条件授权、旧祖先依赖、重新确认、交错重叠 |
| `test_loader_boundaries.py` | 装载器等价性、空清单、自环、深链、确定性 |
| `test_reports_end_to_end.py` | 报告各节齐备、超额=有效−最小的全量自洽校验 |

## 边界与取舍说明

- 服务森林只支持单父继承（题面所述「父服务」模型）；多父/菱形继承不在范围内。
- 同一服务对同一语义重复授权时，后声明的编号成为溯源编号（数据模型为冻结
  结构，处理顺序等于声明顺序）。
- 待核条目去重后按架构/服务/类别稳定排序，保证重复审计结果可直接相等比较。
- 本库只做发布审核所需的防御性声明核对，不生成、不执行任何运行期利用代码。

# 结构化异步事件图静态审计模块（event_audit）

面向设备服务生成代码的**资源释放顺序**静态核查。输入一个结构化异步事件图，
按资源输出「可证明的保证（guarantees）」以及「无法证明的保证（missing）」
及其对应的源节点。

## 1. 图模型

图是一个 DAG，节点（`NodeType`）共 7 类：

| 节点 | 含义 | 关键属性 |
| --- | --- | --- |
| `create` | 资源创建 | `resource` 为规范名；`parent` 可选，声明父资源 |
| `alias` | 别名捕获 | `resource` 指向已有资源/别名，`aliases` 引入新名字 |
| `register` | 回调注册 | 每个 register 节点拥有**独立**的注册生命周期，`registration_id` 缺省取节点 id |
| `cancel_request` | 取消申请 | 引用某个 `registration_id` |
| `cancel_ack` | 取消确认（回调已结束） | 引用某个 `registration_id` |
| `barrier` | 回调屏障（取消屏障） | 按**资源**作用域 |
| `destroy` | 资源销毁 | 引用资源（可用别名） |

边是控制流边。无标签边在所有场景生效；带标签边 `(condition, branch)`
仅在对应条件分支的场景生效，同一 `condition` 的不同 `branch` 互斥。

## 2. 审计规则

对资源 `r` 的每个 `destroy`，在**该 destroy 可达的每个条件场景**中必须同时满足：

1. **回调安全**：对每个不是被强制安排在 destroy 之后的注册，从注册点到
   destroy 的**每一条路径**都必须被以下之一「支配」（即不存在绕过守卫的路径）：
   - `callback_confirmed`：存在匹配的 `cancel_ack`，且所有路径都经过它；
   - `callback_quiesced`：存在 `r` 的 `barrier`，且所有路径都越过它。

   仅「可达/happens-before」不够：分叉拓扑里守卫可能只在一条分支上，
   另一条分支直接到达 destroy，此时存在「销毁先于守卫」的可行交错，必须告警。
   仅有 `cancel_request` 而无 `cancel_ack` **不**构成保证（作为
   `pending_requests` 附在缺失项上）。
2. **父子顺序**：`r` 的每个直接子资源都有一个自身安全的 `destroy`，
   且该子 destroy 与父 destroy 之间的顺序由图强制（happens-before），
   而非多种交错中的一种。子树不安全会向上传播（父资源同样标记不安全）。

### 避免虚假告警

- **条件互斥**：按条件 id 的分支指派枚举 scenario，互斥分支不会被放进同一条
  路径；每个保证/缺失项都带有所属的 scenario 集合。
- **不同资源上的独立并发**：屏障与注册均按规范资源名作用域解析，资源 `s`
  的屏障不会静默资源 `r` 的注册，并发分支互不串扰。
- **别名**：所有资源名经别名链解析到唯一规范名，别名环、别名冲突直接报
  `EventGraphError`。

## 3. 公开 API

```python
from event_audit import (
    NodeType, EventNode, Edge, EventGraph, EventGraphError,
    Guarantee, MissingGuarantee, DestroyAssessment,
    ResourceReport, AuditReport, audit,
)
```

- 构图：`EventGraph()` + `create / alias / register / cancel_request /
  cancel_ack / barrier / destroy / add_edge / link`。
- 审计：`report = audit(graph)`。
  - `report.safe`：整体是否安全；`report.scenarios`：枚举到的条件场景。
  - `report.resources[name]`：`ResourceReport`，含 `safe / creator /
    children / destroys / guarantees / missing`。
  - `report.violations`：全部 `MissingGuarantee`；每项含 `kind / sources /
    scenarios / detail / pending_requests`，`sources` 即缺失保证对应的源节点。
  - 所有报告对象提供 `as_dict()` 便于序列化。

缺失保证的 `kind`：`callback_live`（回调仍可能存活）、
`child_released_first`（子资源未先安全释放）、`creation_ordered`
（创建未被强制先于销毁）。

## 4. 运行方法

仅依赖 Python 3.11 标准库，无需安装任何依赖。

```bash
python3 -m unittest discover -s tests -v
```

## 5. 验证范围（本地合成数据）

测试位于 `tests/`，共 48 个用例，全部为本地构造的合成图：

- `test_model_conditions.py`：重复节点/边、悬空引用、DAG 环、重复注册 id、
  重复创建、未知父资源、别名链/冲突/环、资源父子环；条件域收集、场景笛卡尔
  枚举、边激活判定。
- `test_lifecycle.py`：
  - 正常路径：ack 后销毁、越屏障后销毁、别名指向的注册与屏障；
  - 边界：只有 request 无 ack、屏障在 destroy 之后、屏障资源作用域隔离、
    无 destroy 的资源、多个 destroy 各自核查；
  - 重复注册独立生命周期（一个靠 ack、一个靠屏障；一个未完成则整体失败）；
  - 交错/支配：ack 或 barrier 只在并行分支上时不构成保证；守卫在汇合点后
    支配全部路径时安全；注册被强制安排在 destroy 之后时不计入；
  - 不同资源的独立并发不产生交叉告警。
- `test_conditions_parent_child.py`：
  - 互斥分支分别用 ack / 屏障满足（无误报）、未覆盖分支带 scenario 精确报告、
    注册只存在于某一分支、多条件组合（4 场景）、条件选择下的兄弟资源独立并发；
  - 父子顺序：子先于父安全、缺子 destroy / 子在父之后均失败、孙级不安全向上
    传播、创建未先于销毁；
  - 报告 `as_dict()` 结构。

## 6. 限制

- scenario 数量是各条件分支数的笛卡尔积，超大条件空间会指数增长；本模块面向
  生成代码的受控规模图，未做 BDD/符号化压缩。
- 审计是纯静态的：只依据图的拓扑与条件标签，不推断节点内部行为。
- 不含任何真实目标访问、凭据读取或外部依赖；仅实现题面规定的防御性判定。

# 交接清单验收模块（handover_acceptance）

实验室设备交付外部维修人员前的**防御性**验收模块。读取提交给验收的
**合成状态表**（功能模式、启动默认值、配件挂载状态、离线角色声明、
模式切换表、各模式可公开的诊断页），计算：

1. 每种已批准维修流程在完整事件序列中**可见的诊断字段范围**（降低精度
   后的维修图像允许外部维修人员看到的公开字段）；
2. 每种流程触达的**高密级（内部）字段范围**及触达详细度，维修图像必须
   对这些范围执行精度降低/涂黑；
3. **需要修订的状态规则**（findings），覆盖安全模式违规继承内部详细度、
   越权页面、配件门控失效、软/硬重置默认值冲突、热拔配件、角色拒绝、
   缺失切换规则、未使用的角色声明与声明重置事件未使用。

模块只做合规判断与范围计算，**不生成、不执行任何利用/入侵/攻击/规避
载荷**，不联网、不读取凭据、不安装依赖、不访问真实设备，仅消费本地
合成数据。

## 目录结构

```
workspace/
├── handover_acceptance/        # 验收包（仅使用 Python 3.11 标准库）
│   ├── __init__.py             # 公开 API 导出
│   ├── ranges.py               # 离散字段区间（半开区间 [start, end)）
│   ├── model.py                # 合成状态表数据模型与静态校验
│   ├── acceptance.py           # 验收引擎（切换模拟/继承限制/findings）
│   └── cli.py                  # 命令行入口
├── examples/
│   └── synthetic_state.json    # 本地合成状态表（正常 + 违规交错场景）
├── tests/
│   ├── test_ranges.py          # 区间工具单元测试
│   ├── test_model.py           # 状态表静态校验测试
│   ├── test_acceptance.py      # 验收引擎端到端与规则测试
│   ├── test_cli.py             # CLI 与退出码测试
│   └── run_isolated.py         # python3 -I 隔离模式测试运行器
└── README.md
```

## 运行方法

环境：Python 3.11.6，无第三方依赖。

```bash
# 标准测试命令（59 个测试）
python3 -m unittest discover -s tests -v

# 隔离模式（-I，忽略 PYTHONPATH/用户站点包）下运行同一套测试
python3 -I tests/run_isolated.py

# 对合成状态表执行验收，报告打印到标准输出
python3 -m handover_acceptance.cli examples/synthetic_state.json

# 报告写入文件
python3 -m handover_acceptance.cli examples/synthetic_state.json -o report.json
```

CLI 退出码：报告存在 `error` 级 finding 时返回 `1`，否则返回 `0`
（`warning` 不导致失败）。

## 公开 API

```python
from handover_acceptance import (
    evaluate,        # dict -> 验收报告 dict（内部先做静态校验）
    evaluate_state,  # 已校验的 State -> 验收报告 dict
    load_state,      # JSON 文件路径 -> State
    evaluate_file,   # JSON 文件路径 -> 验收报告 dict
    State, ValidationError,
    merge_ranges, complement_ranges, ranges_equal,
)
```

- `load_state(path) -> State`：加载并静态校验合成状态表，结构/引用非法时
  抛出 `handover_acceptance.model.ValidationError`。
- `evaluate(data) -> dict` / `evaluate_file(path) -> dict`：返回可直接
  `json.dumps` 的报告。
- 区间工具：`merge_ranges`（合并相交/相邻区间）、`complement_ranges`
  （内部字段相对整页的补集＝公开字段）、`ranges_equal`（规范化后比较）。

## 合成状态表结构

| 段 | 含义 |
| --- | --- |
| `pages[]` | 诊断页：`page_id`、`total_fields`、`internal_ranges`（高密级字段区间）、可选 `required_accessory`（配件门控） |
| `modes[]` | 功能模式：`safe` 标记、`inherits` 继承链、`inherit_detail`（`public`/`full`）、`page_grants[]`（每页 `public`/`full` 授权） |
| `boot_defaults` | `soft_reset` / `hard_reset` 分别恢复的默认模式 |
| `accessories[]` | 配件及初始挂载状态 |
| `role_claims[]` | 离线角色声明及其角色集合 |
| `switch_rules[]` | 模式切换表：`from_mode` + `event` 唯一映射到 `to_mode`，`roles` 为 `null` 表示任意角色可用 |
| `approved_processes[]` | 已批准维修流程：角色声明、入口模式、重置事件、可选热拔配件、事件序列、批准页面清单 |

字段编号从 1 开始，区间统一为半开 `[start, end)`，例如 10 个字段的整页
写作 `[1, 11)`。

## 核心语义（验收判定规则）

1. **公开/内部字段**：页面 `internal_ranges` 之外的字段为公开字段
   （`complement_ranges`）。维修图像只允许呈现公开字段。
2. **安全模式继承限制（题面硬性要求）**：安全模式可继承普通页的
   **公开字段**，**不能继承被标为内部的详细度**。
   - 安全模式默认按 `public` 继承时，父模式的 `full` 授权被自动降级为
     公开——这是题面要求的正确防御行为，**不**记为违规；
   - 安全模式（或继承链任一跳）显式声明 `inherit_detail: "full"`，或
     安全模式自身对页面授予 `full`，属于状态规则违规，记 **R1 error**
     并强制降级。
3. **默认拒绝（default-deny）**：无授权、配件未挂载或未列入流程
   `approved_pages` 的页面不会进入可见范围。未批准但被触达记 **R2**；
   配件门控失败记 **R3**。
4. **模式切换模拟**：按流程事件序列逐条匹配切换表；角色不满足记
   **R6** 并停留在原模式；缺切换规则记 **R7** 并停留在原模式。
5. **软/硬重置**：重置事件的落点以 `boot_defaults` 为准；若切换表
   目标与启动默认值不一致，记 **R4**。软重置与硬重置可恢复不同默认模式。
6. **配件热拔**：流程声明 `hot_unplug` 后，每次成功切换（含重置）都
   使该配件卸载且不会因后续重置恢复；依赖页面随后门控失败（**R3**），
   重置伴随的热拔另记 **R5 warning** 提示交接图像必须保持门控隐藏。
7. **可见范围取并集**：流程在入口及每次事件后的所有模式快照中观察到
   的公开字段取并集；高密级范围同样取并集，并记录该页曾达到的最高
   详细度（`full` 表示内部详细度曾可达，必须精度降低；`public` 表示
   内部字段从未以详细度暴露）。

### finding 规则目录

| 编号 | 级别 | 含义 |
| --- | --- | --- |
| R1-unsafe-internal-inheritance | error | 安全模式显式继承/授予内部完整详细度，已强制降级，规则需修订 |
| R2-page-not-approved | error | 流程触达未批准页面，该页不得进入维修图像 |
| R3-accessory-gating-failed | error | 必需配件未挂载（含热拔后），页面必须保持隐藏 |
| R4-reset-default-mismatch | error | 切换表重置目标与启动默认值不一致 |
| R5-hot-unplug-gating | warning | 重置伴随热拔，依赖页面需持续门控 |
| R6-role-denied | error | 离线角色不满足切换规则要求，切换被拒绝 |
| R7-missing-switch-rule | error | 当前模式/事件没有匹配的切换规则 |
| R8-unused-role-claim | warning | 角色声明未被任何已批准流程使用，应修订或删除 |
| R9-reset-event-declared-not-used | warning | 流程声明的重置事件未出现在事件序列中，流程规则需修订 |

## 报告结构（摘要）

```jsonc
{
  "device_id": "...",
  "summary": {"processes": N, "findings_total": N,
               "findings_error": N, "findings_warning": N},
  "global_findings": [ /* R8 等全局 finding */ ],
  "processes": [
    {
      "process_id": "...",
      "reachable_modes": ["..."],
      "transitions": [{"event": "...", "to_mode": "..."}],
      "visible_ranges": [{"page_id": "...", "ranges": [[s, e]]}],
      "high_classification_ranges": [
        {"page_id": "...", "ranges": [[s, e]], "exposure_detail": "full|public"}
      ],
      "findings": [{"rule": "...", "severity": "...", "message": "...", "ref": {}}]
    }
  ]
}
```

## 验证范围（实测证据）

以下结论均来自实际执行（`python3 -m unittest discover -s tests -v`，
59 个测试全部通过；`python3 -I tests/run_isolated.py` 同样 59/59 通过）：

- **正常场景**：合规流程 `proc-factory-calibration` 零 finding，公开
  字段范围与高密级范围逐页断言；`full` 详细度触达的三页高密级范围
  与 `internal_ranges` 完全一致。
- **安全模式继承边界**：默认 `public` 继承时自动降级且无 R1；显式
  `inherit_detail: "full"`（夹具中的 `unsafe_safe` 模式）对三个继承页
  产生 R1 并降级；安全模式自身授予 `full` 同样产生 R1。
- **交错场景**：`proc-ext-repair` 在同一事件序列中交错产生 R1（违规
  继承）、R2（未批准的 factory 页）、R3（dock 热拔后 calibration 门控
  失败）、R5（热拔警示）；角色拒绝（R6）、缺规则（R7）、重置默认值
  冲突（R4）由独立测试构造合成表验证；R8 由夹具中的孤儿角色声明触发。
- **重置差异**：同一入口模式分别触发软/硬重置，断言落点分别为
  `safe` 与 `normal`。
- **区间边界**：空区间丢弃、端点相接合并、整页全内部（公开范围为空）、
  无内部字段（整页公开且不进高密级清单）、越界区间拒绝、布尔值不被
  接受为整数。
- **静态校验**：重复 ID、悬空引用、继承环、非法枚举值、非法区间等
  17 类畸形输入均抛出 `ValidationError`。
- **重置事件声明**：流程声明的重置事件未出现在事件序列时产生 R9
  warning（独立测试构造合成表验证）。
- **CLI**：含 error 的夹具退出码为 1，干净合成表退出码为 0，报告可
  往返 JSON 序列化。
- **隔离与供应链**：包内仅导入 Python 标准库与本地模块（已人工审计
  import 清单），无网络/子进程/凭据访问；隔离模式运行通过。

## 范围限制

- 模块只做基于合成状态表的静态/状态机验收，不连接真实设备、不模拟
  固件行为；状态表本身的真实性由提交流程保证。
- 高密级字段的“精度降低”具体算法不在本模块范围内，模块输出需要
  涂黑/降精度的字段区间与触达详细度，供下游维修图像生成环节执行。

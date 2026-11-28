# 诊断包导出模块（diagnostic_export）

外送设备诊断包的隐私保护导出模块。处理混有**设备铭牌**、**板件更换记录**、
**原厂批次引用**的结构化事件流，按**外发许可范围**向售后第三方发放只含
随机编号的诊断包，同时保留同一生产批次内的关联。

## 隐私模型

- 内部标识（设备序列号、板件号、原厂批次号）**永不外发**；第三方只见
  本次外发使用的随机代号（`DV-` 设备 / `BD-` 板件 / `BT-` 批次 / `RC-` 记录）。
- 代号**按外发许可范围独立分配**：同一设备 / 批次在两家售后眼中代号不同，
  跨范围无法交叉关联；同一范围内同批次设备共享批次代号（批次内关联保留）。
- 换板前后板件代号**独立计算**（按板件实体分配，与设备代号无推导关系）。
- 代号一经外发即**冻结**：分批外发只追加新记录与修订，绝不更换已通知代号。
- 批次**允许延后登记**的板件：登记到达时沿用该批次在范围内已通知的代号。
- 更正误绑**同步更新**内部映射与各范围内先前可见的板件关联，并以修订
  （amendment）随下一次外发通知第三方。
- 更正若会**合并两个已外发代号**，更正单挂起，等待明确裁决
  （`adjudicate`）后才生效；裁决驳回则维持原状。

## 公开 API

```python
from diagnostic_export import (
    DiagnosticExportModule,            # 核心模块
    Nameplate, BoardReplacement,       # 事件类型
    BatchReference, BoardRegistration,
    parse_event,                       # 字典 -> 事件对象
    CorrectionStatus, CorrectionResult,
)
```

| 方法 | 说明 |
| --- | --- |
| `DiagnosticExportModule(seed=None)` | 构造；`seed` 仅供测试复现代号序列，生产环境不传（系统熵源） |
| `ingest(event)` / `ingest_all(events)` | 接入事件（对象或字典），返回内部记录 id |
| `open_license(license_id, licensee, allowed_batches)` | 开设外发许可范围（按原厂批次限定范围） |
| `export(license_id)` | 增量导出诊断包：`{"records": [...], "amendments": [...]}`，只含随机代号 |
| `correct_binding(cid, board, new_device=...)` | 更正误绑：重绑设备，立即生效并生成修订 |
| `correct_binding(cid, board, merge_with=...)` | 更正重复登记：合并板件；涉及两个已外发代号时返回 `PENDING_ADJUDICATION` |
| `adjudicate(correction_id, approve)` | 对挂起的合并更正确认 / 驳回 |
| `third_party_view(license_id)` | 该第三方当前可关联的视图（按设备 / 板件 / 批次代号分组） |
| `internal_board_device(board)` | 内部映射审计（不对外） |
| `correction_status(correction_id)` | 更正单状态查询 |

### 事件格式（字典形式）

```python
{"type": "nameplate",         "device": "D1", "serial": "SN-1", "model": "M-X", "batch": "BATCH-1"}
{"type": "board_replacement", "device": "D1", "old_board": "B1", "new_board": "B2"}  # 首次装板 old_board=None
{"type": "batch_reference",   "batch": "BATCH-1", "oem": "OEM-A", "description": "..."}
{"type": "board_registration","board": "B3", "device": "D1", "batch": "BATCH-1"}      # 允许延后登记
```

## 运行方法

```bash
# 运行测试（Python 3.11，无第三方依赖）
python3 -m unittest discover -s tests -v
```

## 验证范围（tests/test_diagnostic_export.py，24 例，全部实测通过）

- **批次关联与匿名性**：同批次设备共享批次代号；越权批次不导出；序列化包中
  不含任何内部标识；载荷字段白名单过滤（序列号等被剥离）。
- **换板独立代号**：同一板件代号稳定，换板前后代号互不相同且与设备代号无关。
- **许可范围隔离**：同一批次 / 设备在两个许可范围内代号集合互不相交。
- **延后登记**：批次外发后登记的板件沿用已通知批次代号进入下一批导出。
- **分批外发稳定性**：第二批外发复用已通知的设备 / 板件代号；无新事件时导出为空。
- **更正误绑**：重绑后内部映射、台账可见关联同步更新，修订随下次外发送达；
  外发前的更正不产生修订；未知板件 / 设备、缺目标的更正被拒绝。
- **合并裁决**：两个已外发代号的合并挂起（挂起期间无内部变更、无修订）；
  裁决通过则废止其一并修订台账，驳回则维持原状；仅一方已通知时立即合并
  且保留已通知代号；外发前的合并不触发裁决。
- **跨两家售后视图**：同设备在两家售后各自可关联本范围内的设备记录、
  换板历史与同批次设备，两家代号集合互不相交、无法交叉对应。
- **交错与边界**：更换记录先于铭牌到达（批次动态解析）；许可范围中途开设
  补齐历史记录；未知许可范围 / 非法事件 / 重复许可范围 / 重复更正单 /
  重复裁决均报错；固定种子下导出结果可复现。

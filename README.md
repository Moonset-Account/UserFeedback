# boot_measure — 机房启动度量上送复核模块

对设备每次冷启动上送的**寄存器初值、按序事件、带签认状态的检查点**做离线重放复核：

- 普通事件对其列出的每个**摘要库**，按 `新寄存器 = H_算法(旧寄存器 ‖ 事件摘要)` 分别扩展；
- **标记类事件**只进入记录，不改动任何寄存器；
- 事件只留原始载荷时，用各库算法现场计算事件摘要；只留某个算法摘要时，仅该算法对应的库可扩展；
- 材料缺失时，按 **`(摘要库, 寄存器)` 坐标**独立标出**从第几步起无法核验**（缺口段、原因、事件 id）；
- **有签认的局部重置**使受影响坐标从新初值继续，并闭合此前的缺证段；无签认重置不生效；
- 每个检查点给出三态结论：`match`（匹配）/ `mismatch`（明确不符）/ `insufficient_evidence`（证据不足）；
- 两个库引用同一事件/载荷时，缺证结论按坐标分别留存，**不会互相覆盖**，健康库的匹配结论也不受影响。

仅使用 Python 3.11 标准库（`hashlib` / `dataclasses` / `json` / `unittest`），无第三方依赖、无网络访问。

---

## 1. 运行方法

环境：Python 3.11.6（开发与实测环境为 macOS Darwin；仅用标准库，其它 3.10+ 环境亦可）。

```bash
# 运行全部测试（题面指定命令）
python3 -m unittest discover -s tests -v

# 只看结果摘要
python3 -m unittest discover -s tests

# 运行端到端合成场景演示（打印中文复核报告，内含断言）
python3 examples/synthetic_acceptance_demo.py

# 语法编译检查
python3 -m compileall -q boot_measure tests examples
```

最近一次实测结果（完整日志见 `TEST_RUN.log`）：

```
Ran 55 tests in 0.008s
OK
```

- 7 个测试文件、55 个测试方法全部通过；
- `python3 -I -m unittest discover -s tests`（隔离模式）同样 `OK`；
- `examples/synthetic_acceptance_demo.py` 输出 `DEMO OK`：7 个检查点判定序列为
  匹配 ×4、证据不足 ×1、明确不符 ×2，两段缺证均在 step 7 经签认重置恢复。

---

## 2. 公开 API

包入口 `boot_measure`：

```python
from boot_measure import (
    verify_boot, verify_boot_batch, ReplayEngine,
    BootInput, LibrarySpec, Event, Checkpoint, VerificationReport,
    Verdict, EventKind, EffectStatus, BootVerificationError,
)
```

### 2.1 主入口

```python
report = verify_boot(boot)          # boot 为 dict（JSON 风格）或 BootInput 实例
reports = verify_boot_batch([b1, b2])  # 多次冷启动各自独立复核
```

`verify_boot` 返回 `VerificationReport`：

| 属性 / 方法 | 含义 |
| --- | --- |
| `checkpoint_results` | 按**输入顺序**排列的 `CheckpointResult` 列表 |
| `verdict_map()` | `{检查点 id: 判定码}` |
| `verdicts_zh()` | `{检查点 id: 中文判定}`（匹配 / 明确不符 / 证据不足） |
| `gaps` | 全量缺证段 `GapFinding` 列表（跨检查点累计，按坐标独立） |
| `gaps_for(library, register)` | 取某坐标的全部缺证段 |
| `event_records` | 每条事件的留痕记录（含每个坐标的 `EffectRecord`） |
| `coordinate_states` | 各坐标最终值、是否可核验、当前缺口起点 |
| `summary` | 事件/检查点计数、三态计数、重置与缺口统计 |
| `to_dict()` / `to_json(indent=2)` | 可 JSON 序列化的审计导出 |

`CheckpointResult` 关键字段：`id, after, signed, verdict, verdict_zh, claims: list[CoordinateResult], gaps: list[GapFinding], note`。

`CoordinateResult`：`library, register, coordinate("库:寄存器"), status, expected, computed, gap_start_step, reasons, detail`。

`GapFinding`：`library, register, start_step, reason, event_id, detail, end_step, recovered_at_step`（`start_step=0` 表示冷启动初值缺失；缺口段在签认重置处闭合时回填 `end_step` 与 `recovered_at_step`）。

### 2.2 输入字典模式（推荐用于上送报文）

```python
boot = {
  "boot_id": "cold-boot-001",
  # 摘要库：名称 -> 哈希算法；值也支持 {"name": ..., "algorithm": "sha256"}
  # 或 [{"name": "sm3-bank", "algorithm": "sm3"}, "sha1"] 这样的列表形式
  "libraries": {
    "sha256-bank": "sha256",
    "sha1-bank": {"algorithm": "sha1"},
    "sm3-bank": {"name": "sm3-bank", "algorithm": "sm3"},
  },
  # 寄存器初值，坐标支持三种写法：
  #   扁平字符串 "库:寄存器": "hex"；嵌套 {"库": {"寄存器": "hex"}}；Python 元组键
  "initial": {
    "sha256-bank:pcr0": "0000000000000000000000000000000000000000000000000000000000000000",
    "sha1-bank:pcr0":   "000000000000000000000000000000000000000000000",
  },
  "events": [
    # 普通事件 + 原始载荷（hex 编码的原始字节；也可用 payload_text 传 UTF-8 文本）
    {"id": "e1", "kind": "normal", "register": "pcr0",
     "libraries": ["sha256-bank", "sha1-bank"],
     "payload": "313233"},                      # = b"123"
    # 标记类：只留记录，即使带 register/libraries/digests 也不扩展、不产生缺口
    {"id": "m1", "kind": "marker", "note": "固件清单标记"},
    # 普通事件 + 仅保留某算法的摘要（无载荷）
    {"id": "e2", "kind": "normal", "register": "pcr0",
     "libraries": ["sha256-bank", "sha1-bank"],
     "digests": {"sha256": "<sha256(...) 的 hex>", "sha1": "<sha1(...) 的 hex>"}},
    # 有签认的局部重置：只重置列出的坐标，其余坐标链条不受影响
    {"id": "r1", "kind": "reset", "signed": True,
     "values": {"sha1-bank:pcr0": "11" * 20}},
  ],
  "checkpoints": [
    # after = 已应用的事件数（0 = 首事件前；省略则位于日志末尾）
    # at_event = "某事件 id" 表示放在该事件之后
    {"id": "cp1", "after": 2, "signed": True,
     "values": {"sha256-bank:pcr0": "<期望寄存器 hex>",
                "sha1-bank:pcr0":   "<期望寄存器 hex>"}},
  ],
}

report = verify_boot(boot)
print(report.verdict_map())   # {'cp1': 'match' | 'mismatch' | 'insufficient_evidence'}
print(report.to_json())
```

十六进制字段宽容接受：可选 `0x` 前缀、空白、`:` / `-` 分隔（如 `"00:11:22"`）；非法 hex、奇数长度等结构性错误抛 `BootVerificationError`（带字段路径）。**材料缺失不是异常**，而是缺口结论。

### 2.3 Python 对象模式 / 增量引擎

```python
from boot_measure import BootInput, LibrarySpec, Event, Checkpoint, ReplayEngine

boot = BootInput(
    libraries={"sha256": LibrarySpec(name="sha256", algorithm="sha256")},
    initial={("sha256", "pcr0"): b"\x00" * 32},
    events=[Event(id="e1", register="pcr0", libraries=["sha256"], payload=b"...")],
    checkpoints=[Checkpoint(id="cp", after=1, signed=True,
                            values={("sha256", "pcr0"): <bytes>})],
)
report = verify_boot(boot)

# 或增量驱动（适合流式接入）：
engine = ReplayEngine(boot)
engine.apply_event(boot.events[0], step=1)
cp_result = engine.evaluate_checkpoint(boot.checkpoints[0])
```

### 2.4 判定语义与优先级

对检查点中的每个坐标独立判定：

1. 链条自最近一次可信初值（冷启动初值或**已签认重置的新初值**）起可完整重放，且重放值 == 检查点值 → `match`；
2. 链条可完整重放但值不等 → `mismatch`（同时回传 `expected` / `computed`）；
3. 链条在某步缺少材料 / 库未声明 / 摘要长度非法 / 初值缺失 → `insufficient_evidence`，并回传缺口起点与原因。

检查点汇总优先级：**任一坐标 `mismatch` → 检查点 `mismatch`**（明确矛盾是终局结论，即便另有坐标缺证）；否则任一坐标 `insufficient_evidence` → `insufficient_evidence`；全部 `match` → `match`。每个坐标的明细始终保留，不被汇总覆盖。

检查点自身的 `signed` 签认状态原样带入结果（`CheckpointResult.signed`）。本模块不做密码学签名验签（输入未提供公钥/签名材料，题面也未要求）；签认标志按题面规定用于**重置生效门禁**。

### 2.5 缺口原因码

| `reason` | 含义 |
| --- | --- |
| `missing_initial` | 坐标没有冷启动初值，`start_step=0` |
| `unknown_library` | 事件列出的摘要库未在 `libraries` 中声明（无算法可用） |
| `missing_event_material` | 事件既无原始载荷也无任何摘要 |
| `no_digest_for_algorithm` | 事件只保留了其它算法的摘要，缺本库算法的摘要且无载荷 |
| `invalid_digest_length` | 保留摘要长度与该算法 digest_size 不符 |
| `chain_blocked_by_previous_gap` | 本步材料齐备，但坐标此前已断链，无法从最后可信值推进 |

缺口生命周期：首次失败步开启缺口段（记录 `start_step`）；其后同坐标的普通事件记为 `blocked_by_gap` 且不更新寄存器；遇到**有签认重置**命中该坐标时，以新初值重建链条，回填 `end_step = 重置步 - 1`、`recovered_at_step = 重置步`。无签认重置不闭合缺口。

---

## 3. 题面要求与测试覆盖对照

| 题面要求 | 实现位置 | 对应测试 |
| --- | --- | --- |
| 普通事件按库执行 `旧寄存器‖事件摘要 → H` | `verifier.py::_apply_normal` / `_resolve_event_digest` | `test_01`（独立 hashlib oracle 逐步比对）、`test_07` |
| 标记类只留在记录中 | `verifier.py::apply_event` MARKER 分支 | `test_01::test_marker_is_record_only`、`test_05::test_marker_aliases_are_record_only_even_with_targets_listed`、`test_07` |
| 仅原始载荷 → 各库算摘要；仅某算法摘要 → 直用 | `_resolve_event_digest` | `test_01`（载荷+摘要混合）、`test_03::test_shared_raw_payload_extends_both_libraries` |
| 单独标出哪个库、哪个寄存器、从哪步起无法核验 | `GapFinding` + 坐标键状态机 | `test_03::test_gap_names_library_register_and_start_step`、`test_gap_start_step_counts_markers_and_prior_events` |
| 有签认局部重置后受影响寄存器从新初值继续 | `_apply_reset` / `_close_gap` | `test_04` 全部 5 例、`test_07` |
| 无签认重置不得重启链条 | `RESET_IGNORED_UNSIGNED` | `test_04::test_unsigned_reset_does_not_restart_chain`、`test_unsigned_reset_leaves_open_gap_unrecovered` |
| 检查点三态区分 | `evaluate_checkpoint` + 优先级 | `test_02` 全部 9 例 |
| 两库引用同一载荷时缺证结论互不覆盖 | 缺口/状态均以 `(library, register)` 为键 | `test_03::test_two_libraries_same_retained_material_do_not_overwrite`（sha256 健康、sha1/sm3 各一条独立缺口）、`test_07` |
| 边界与交错（标记插入、位置语义、越界、坏 hex、未知库/算法、批量冷启动、JSON 导出） | `model.py` 解析/校验、`verifier.py` 计划与重放 | `test_05`（13 例）、`test_06`（7 例） |

测试文件：

- `tests/test_01_happy_path.py` — 正常双库场景、公式 oracle 比对、留痕字段、JSON、对象 API（5 例）
- `tests/test_02_verdicts.py` — 三态判定、篡改载荷/断言、优先级、未签认检查点、step-0 缺初值、空检查点（9 例）
- `tests/test_03_gaps_coordinates.py` — 缺口字段、共享材料防覆盖、步骤编号、未知库、非法摘要长度（6 例）
- `tests/test_04_reset_recovery.py` — 签认局部重置、简写形式、缺口闭合恢复、无签认忽略（5 例）
- `tests/test_05_ordering_validation.py` — 标记别名、检查点四种定位、输入顺序保持、交错序列、各类结构错误（13 例）
- `tests/test_06_dict_api.py` — hex/嵌套/文本编码、JSON 往返、批量、增量引擎（7 例）
- `tests/test_07_synthetic_acceptance.py` — 9 事件 × 3 库 × 7 检查点的完整合成验收场景（10 例）

`tests/_helpers.py` 提供**独立于引擎**的 hashlib 重放 oracle 与构造工具；所有期望值均由测试直接用 `hashlib` 计算后断言，不是引擎自证。

---

## 4. 验证范围与如实说明

已实际执行并通过：

1. `python3 -m unittest discover -s tests -v` → **55 tests, OK**（日志 `TEST_RUN.log`）；
2. `python3 -I -m unittest discover -s tests`（隔离模式，排除环境变量/当前路径干扰）→ **55 tests, OK**；
3. `python3 -m compileall -q boot_measure tests examples` → 通过；
4. `python3 examples/synthetic_acceptance_demo.py` → `DEMO OK`，报告内容与 `test_07` 断言一致。

验证数据全部为本地合成数据（零值初值、`b"bootloader-stage1"` 等虚构载荷、固定构造的重置/篡改），未读取任何凭据，未联网，未接触真实账户/设备/外部系统，未安装任何依赖；不包含、也不生成任何攻击、利用或绕过载荷。

未覆盖 / 有意不做：

- 不做检查点/重置的密码学签名验签（题面只提供签认状态布尔量，未提供公钥、签名格式与算法约定）；`signed` 作为上送的可信状态使用；
- 不模拟真实设备协议（如 TPM Quote/TCG 日志的具体序列化），输入采用本模块定义的清晰字典/对象契约；
- 哈希算法以 `hashlib` 可用集合为准（实测含 `sha1`/`sha256`/`sha384`/`sha512`/`sm3`/`blake2*` 等）；测试主要使用 `sha256`、`sha1`、`sm3`。

## 5. 目录结构

```
workspace/
├── boot_measure/            # 校验模块（仅标准库）
│   ├── __init__.py          # 公开 API 导出
│   ├── encoding.py          # hex/坐标/签认状态解析与错误类型
│   ├── model.py             # 输入/结果数据类、字典解析、判定常量
│   └── verifier.py          # ReplayEngine 重放状态机 + verify_boot(_batch)
├── tests/                   # test_*.py（55 个用例）+ _helpers.py 独立 oracle
├── examples/
│   └── synthetic_acceptance_demo.py
├── TEST_RUN.log             # 最近一次完整 verbose 测试日志
├── .gitignore
└── README.md
```

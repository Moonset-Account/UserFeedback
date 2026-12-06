# pseudonym_perm — 带版本的可逆假名编号置换库

面向外包核对场景：业务只给出一个**连续整数许可范围**，其中一部分编号是**永久保留号**、
永远不能分配。本库把可分配编号双向压缩成连续秩，在“恰好能容纳全部秩的最小正偶数位宽”
上做**四轮等半 Feistel 置换**，轮掩码由 **HMAC-SHA256(版本密钥, 轮号 ‖ 定长右半块)**
产生；Feistel 输出超出秩域时用同一置换**循环游走**直到回到许可域。逆查在同一版本做
对应的**反向游走**，因此正反向严格互逆。更换保留区或密钥必须注册**新版本号**，
旧导出记录始终按记录中的原版本复原。

- 语言：Python 3.11.6（开发与全部实测版本），**仅使用标准库**，无第三方依赖、无网络访问。
- 所有数据均为本地合成数据；演示密钥是公开的固定合成串，不是凭据。

---

## 1. 快速开始

```python
from pseudonym_perm import PseudonymLibrary, ReservedNumberError, NumberOutOfRangeError

lib = PseudonymLibrary()

# 注册一个版本：业务范围 [100000, 100999]，其中 3 个保留号永不分配
v1 = lib.add_version(
    version="license-2026q4-v1",
    lo=100_000,
    hi=100_999,
    reserved=[100_000, 100_001, 100_500],
    key=b"please-use-32+random-bytes-in-real-deployment",
)

# 真实许可号 -> 假名编号（结果仍在 [100000,100999] 内，且绝不是保留号）
pseudo = lib.encode("license-2026q4-v1", 100_123)

# 同版本逆查
assert lib.decode("license-2026q4-v1", pseudo) == 100_123

# 带版本标签的导出记录（交给外包方/落档）
record = lib.export_record("license-2026q4-v1", 100_123)
# {"format": "pseudonym-perm-export/1", "version": "license-2026q4-v1",
#  "original": 100123, "pseudonym": <整数>}
assert lib.restore_record(record) == 100_123

# 保留号输入有明确结果：抛 ReservedNumberError（携带 number/version/reserved）
try:
    lib.encode("license-2026q4-v1", 100_000)
except ReservedNumberError as exc:
    print(exc.number, exc.version, exc.reserved)

# 更换保留区或密钥 -> 必须使用新的版本号；旧版本配置保留，旧导出照常复原
lib.add_version("license-2027q1-v2", lo=100_000, hi=100_999,
                reserved=[100_000, 100_001, 100_500, 100_888],
                key=b"a-brand-new-random-key-for-v2")
assert lib.restore_record(record) == 100_123  # 旧导出按原版本 v1 复原
```

版本库可整体序列化到本地 JSON（含各版本密钥的 hex），用于跨进程保留旧版本：

```python
lib.save("version-store.json")          # 写入后权限收紧为 0600
reloaded = PseudonymLibrary.load("version-store.json")
reloaded.restore_record(record)         # 新进程中仍可复原旧导出
```

> 密钥文件是敏感本地材料：真实部署应通过密钥管理/环境变量注入，不要提交仓库、
> 不要上传外部服务。本仓库 `examples/sample_versions.json` 与演示表只用公开合成密钥。

命令行：

```bash
# 生成/查看小域可复核正反向表（Markdown 含全部 16 个轮掩码黄金向量）
python3 -m pseudonym_perm table --format markdown
python3 -m pseudonym_perm table --format csv --out examples/small_domain_table.csv
python3 -m pseudonym_perm table --format markdown --out examples/small_domain_table.md

# 用版本库文件做单条编解码（examples/sample_versions.json 为合成演示库）
python3 -m pseudonym_perm encode --versions examples/sample_versions.json \
    --version demo-small-v1 --number 101          # 输出 102
python3 -m pseudonym_perm decode --versions examples/sample_versions.json \
    --version demo-small-v1 --number 102          # 输出 101
# 保留号输入：stderr 打印明确错误，退出码 2
python3 -m pseudonym_perm encode --versions examples/sample_versions.json \
    --version demo-small-v1 --number 100
# 错误：保留号 100 在版本 'demo-small-v1' 中被禁止分配/查假；保留集合为 [100, 104, 108]
```

---

## 2. 运行测试

在仓库根目录（本 README 所在目录）执行题面指定命令：

```bash
python3 -m unittest discover -s tests -v
```

实测环境 `Python 3.11.6`（`/usr/local/bin/python3`），末次完整运行结果：

```
Ran 73 tests in 0.532s

OK
```

测试全部使用合成输入与本地离线断言，不访问网络、不接触真实账户/设备。
测试文件：

| 文件 | 覆盖内容 |
|---|---|
| `tests/test_domain.py` | 范围/保留区校验；保留号越界；编号↔连续秩双向映射；偶数位宽选择规则；端点保留、交错保留、连续保留块、仅剩 1 个可分配号等边界 |
| `tests/test_feistel.py` | HMAC 黄金摘要（锁定消息布局与大端字节序）；2 字节右半块（h=9）向量；与独立参考实现逐掩码交叉核对；W=2/4/6 全空间 Feistel 互逆穷举；W=18 随机/边界字互逆 |
| `tests/test_cycle_walk.py` | 10 个合成域整域双射（M=7、5、6、1、1、8、16、17、90、1000，覆盖端点/交错/连续块保留、全保留仅剩一号、2 的幂、`2^k+1` 位宽跳变）；游走轨迹形状；正反游走镜像；与独立参考游走逐路径一致；宽块（B=2，M=70000）抽样；密钥/保留区敏感性与确定性 |
| `tests/test_versions.py` | 多版本共存；同 id 不同配置拒绝、同配置幂等；未知版本；导出记录格式校验；旧导出在新增版本后复原；字典/JSON 文件往返（含 0600 权限） |
| `tests/test_reserved_errors.py` | 保留号编码/解码的类型化异常与上下文属性；越界异常；保留语义随版本隔离；批量中保留号被明确报告 |
| `tests/test_table_artifact.py` | 锁定的小域黄金正反向表逐行断言；CSV/Markdown 产物与当前代码逐字节/逐行同步；掩码表黄金向量 |
| `tests/test_cli.py` | CLI 表输出、文件生成、版本文件编解码、保留号/未知版本退出码；`python -m pseudonym_perm` 子进程冒烟 |
| `tests/test_workflow.py` | 外包对账端到端：996 个可分配号整批导出→假名无重复且全部合法→模拟外包回传→逐行复原；批次内保留号拒绝不影响其余行；版本轮换+落盘重载后新旧两批分别复原 |
| `tests/reference_impl.py` | 测试专用的**独立**参考实现（仅用 `hmac/hashlib` 重述规范），用于交叉核对，不是库代码 |

---

## 3. 算法规范（字节序与每一步都可复核）

### 3.1 业务域 → 连续秩

设业务连续范围为整数闭区间 `[lo, hi]`，保留号集合 `R ⊂ [lo, hi]`。
可分配集合按升序排列：

```
U = sorted({lo, lo+1, ..., hi} \ R) = (u_0, u_1, ..., u_{M-1})
```

- 编号 → 秩：`rank(u_j) = j`（二分定位，保留号/越界号在此处即被拒绝）。
- 秩 → 编号：`number(j) = u_j`（直接索引）。

保留号不占用任何秩，因此置换域恰好是 `0..M-1` 这 M 个连续秩；
假名输出经秩逆映射后必然落在 U 中，**数学上不可能产出保留号**。

### 3.2 偶数位宽

`W` 取**最小正偶数**满足 `2^W >= M`：

```
bits_needed = max(1, (M - 1).bit_length())
W = bits_needed + (bits_needed mod 2)      # 奇数则 +1 凑成偶数
h = W / 2                                   # 等半宽
B = ceil(h / 8)                             # 右半块定长字节数
```

例：M=7 → `(6).bit_length()=3` → W=4、h=2、B=1；
M=1000 → W=10、h=5、B=1；M=70000 → W=18、h=9、B=2；M=1_000_000 → W=20、h=10、B=2。
M=1 时 W 取最小正偶数 2（避免 0 位半块的退化情形），仍满足“容下全部秩”。

### 3.3 字节序与轮掩码

所有整数编解码一律**大端（network order）**：

- W 位字 `x` 拆成高 h 位左半 `L = x >> h` 与低 h 位右半 `R = x & (2^h - 1)`。
- 定长右半块：`R.to_bytes(B, "big")`（因 `R < 2^h <= 2^(8B)`，编码单射）。
- 轮号 `i ∈ {0,1,2,3}` 编码为固定 4 字节大端 `u32be(i)`。
- 规范消息：`msg_i(R) = u32be(i) ‖ R.to_bytes(B, "big")`（共 `4+B` 字节）。
- 掩码：

```
D = HMAC_SHA256(K_v, msg_i(R))                 # K_v 为该版本的 HMAC 密钥
M_i(R) = int.from_bytes(D[:B], "big") & (2^h - 1)
```

即取摘要前 B 字节按大端解释，再保留低 h 位。HMAC 密钥按版本隔离；
消息本身只含题面规定的轮号与定长右半块。

### 3.4 四轮等半 Feistel

正向（`i = 0..3`）：

```
L_{i+1} = R_i
R_{i+1} = L_i XOR M_i(R_i)
F(x) = (L_4 << h) | R_4
```

逆向（`i = 3..0`，输入当前对 `(L_{i+1}, R_{i+1})`）：

```
R_i = L_{i+1}
L_i = R_{i+1} XOR M_i(L_{i+1})
x^{-1} = (L_0 << h) | R_0
```

Feistel 网络对整个 `2^W` 空间是置换；`tests/test_feistel.py` 对 W=2/4/6
的全部 `2^W` 个输入穷举验证 `F^{-1}(F(x)) = x`，并对 W=18 做边界/随机字验证。

### 3.5 循环游走（cycle walking）与反向游走

秩域 `D = [0, M)` 是 `2^W` 全空间的子集。正向游走**至少做一次** Feistel，
之后只要结果仍在秩域外就继续置换：

```
y = F(r)
while y >= M:
    y = F(y)
return y
```

终止性：F 是有限置换，每个轨道是一个环，而起点 `r ∈ D` 本身就在环上，
沿环必能回到 D。该构造把每个域元素映到其 Feistel 环上**下一个** D 中元素，
因而是 D 上的双射。

对应的反向游走先无条件做一次 `F^{-1}`，再在域外继续反向：

```
x = F^{-1}(p)
while x >= M:
    x = F^{-1}(x)
return x
```

它取的是环上**前一个** D 中元素，正是正向游走的逆。库中
`forward_walk/reverse_walk` 还返回逐次路径 `WalkResult(path=...)` 供核对。
`tests/test_cycle_walk.py` 对 10 个合成域做整域双射并与独立参考游走的
**完整路径**逐元组断言。

---

## 4. 公开 API

### `PseudonymLibrary`（主入口）

| 方法 | 说明 |
|---|---|
| `add_version(version, lo, hi, reserved=(), key=b"") -> VersionConfig` | 注册不可变版本。`key` 接受 `bytes/bytearray` 或 UTF-8 `str`。同 id 同配置幂等返回；同 id 不同配置抛 `VersionExistsError` |
| `register_version(...)` | `add_version` 的别名 |
| `get_version(version) -> VersionConfig` | 取版本配置；未知 id 抛 `UnknownVersionError` |
| `versions() -> tuple[str, ...]` | 已注册版本 id（排序） |
| `encode(version, license_number) -> int` | 真实许可号 → 假名编号（可分配集合内） |
| `decode(version, pseudonym_number) -> int` | 同版本逆查 |
| `encode_walk / decode_walk(...) -> WalkResult` | 同上，但附带 Feistel 逐次路径 |
| `export_record(version, license_number) -> dict` | 生成 `{"format", "version", "original", "pseudonym"}` 记录 |
| `restore_record(record) -> int` | 按记录内版本号复原；格式错误抛 `ExportFormatError`，版本未注册抛 `UnknownVersionError` |
| `to_dict() / from_dict(data)` | 版本库 JSON 结构互转（`format="pseudonym-perm-versions/1"`） |
| `save(path) / load(path)` | 写/读本地版本 JSON；`save` 尝试把文件权限设为 `0600` |

### 异常层次（均派生自 `PseudonymError`）

- `NumberOutOfRangeError(number, lo, hi)`：编号不在业务 `[lo,hi]`。
- `ReservedNumberError(number, version, reserved)`：使用了保留号
  （编码真实号或把保留号当假名查都会触发），属性可直接用于批次收集。
- `UnknownVersionError(version)`、`VersionExistsError(version)`、
  `ExportFormatError(detail, record)`、`DomainConfigurationError`。

### 可独立复核的底层函数（`pseudonym_perm.feistel` / `.domain`）

`smallest_even_width(m)`、`LicenseDomain(lo, hi, reserved)`、
`round_message(i, R, B)`、`round_mask(key, i, R, domain)`、
`feistel_forward/feistel_inverse(word, domain, key)`、
`forward_walk/reverse_walk(rank, domain, key)`。

### 小域表演示 API（`pseudonym_perm.table`）

`build_table_rows()`、`build_mask_rows()`、`render_markdown()`、`render_csv()`、
常量 `DEMO_VERSION/DEMO_LO/DEMO_HI/DEMO_RESERVED/DEMO_KEY`；
CLI `python3 -m pseudonym_perm table ...` 是同一渲染函数的命令行包装。

---

## 5. 小域可复核正反向表（合成数据，实测生成）

参数：版本 `demo-small-v1`；范围 `[100,109]`（10 个编号）；
保留 `{100,104,108}`；可分配 U=`(101,102,103,105,106,107,109)`，M=7；
W=4、h=2、B=1；密钥为公开合成串。完整表（含 16 个轮掩码 HMAC 向量与复核脚本）见
[`examples/small_domain_table.md`](examples/small_domain_table.md) 与
[`examples/small_domain_table.csv`](examples/small_domain_table.csv)；
[`examples/sample_versions.json`](examples/sample_versions.json) 是对应版本库文件。

| 原始号 | 秩 | 正向 Feistel 输出序列 | 假名秩 | 假名号 | 反向 Feistel 输出序列 | 复原 |
|---:|---:|---|---:|---:|---|---:|
| 101 | 0 | 12 → 1 | 1 | **102** | 12 → 0 | 101 |
| 102 | 1 | 10 → 11 → 4 | 4 | **106** | 11 → 10 → 1 | 102 |
| 103 | 2 | 9 → 0 | 0 | **101** | 9 → 2 | 103 |
| 105 | 3 | 6 | 6 | **109** | 3 | 105 |
| 106 | 4 | 3 | 3 | **105** | 4 | 106 |
| 107 | 5 | 13 → 15 → 2 | 2 | **103** | 15 → 13 → 5 | 107 |
| 109 | 6 | 14 → 5 | 5 | **107** | 14 → 6 | 109 |

假名集合 `{101,102,103,105,106,107,109}` 恰为全部可分配号，无保留号、无重复。

任一掩码都可用标准库独立复算，例如轮 0、右半 R=0（消息 hex `0000000000`）：

```bash
python3 - <<'PY'
import hmac, hashlib
key = b'synthetic-demo-hmac-key-2026-12-07'
msg = (0).to_bytes(4, 'big') + bytes([0])
print(hmac.new(key, msg, hashlib.sha256).hexdigest())
PY
# 实测输出：
# 4ffc70b0f8342fcaf5b549e24ff9312923625109e2150568675032772603b76b
```

该摘要前 1 字节 `0x4f` 与 `0b11` 按位与得掩码 `3`，与表中第 1 行及
`tests/test_feistel.py` 的黄金断言一致。

---

## 6. 验证范围与实测证据

**已实际执行并由断言锁定的内容**（命令与结果见第 2 节）：

1. 73 个 `unittest` 用例全部 `OK`（约 0.5 s），含 1 个子进程级 CLI 冒烟。
2. 密码学原语：3 组硬编码 HMAC-SHA256 黄金向量（含 h=2 单字节块与 h=9 双字节大端块），
   锁定消息拼接、字节序、截断掩码规则；轮掩码与测试内独立参考实现随机交叉核对。
3. 置换正确性：W=2/4/6 全空间穷举互逆；W=18 共 304 个边界/随机字互逆并与参考实现一致。
4. 游走正确性：对 10 个合成域（M 分别为 7、5、6、1、1、8、16、17、90、1000，
   覆盖端点/交错/连续块保留、全保留仅剩一号、2 的幂、`2^k+1` 位宽跳变）做**整域编码**，
   断言输出集合等于可分配集合、无保留号、无碰撞、逐条逆查复原，且路径与独立参考实现逐元组相同；
   另对 M=70000（W=18、双字节右半块）抽样 125 个秩做同样核对。
5. 版本生命周期：v1/v2 共存且映射不同；同 id 改密钥/保留区被拒；
   旧导出在新增版本、字典往返、JSON 文件重载（模拟新进程）后均按原版本复原；
   版本文件格式与坏记录校验。
6. 题面边界语义：保留号作为编码输入与解码输入都抛 `ReservedNumberError`；
   越界号抛 `NumberOutOfRangeError`；CLI 对保留号返回退出码 2 且 stderr 信息含编号与版本。
7. 产物一致性：`examples/` 中 CSV/Markdown 由当前代码生成，测试逐行/逐字节比对防止陈旧。
8. 端到端外包场景：6 位业务范围 `[200000,200999]`、4 个保留号（M=996）整批
   996 条记录导出—回传—对账复原；批次中混入 2 个保留号被逐行明确拒绝且不影响其他行；
   季度轮换（新增保留号 + 换密钥）后两批记录在重载库中分别复原。
9. 规模实测（本机 Python 3.11.6，合成数据，一次性脚本，非测试断言）：
   M=1,000,000（W=20/h=10/B=2）2000 次“编码+逆查”约 0.097 s（约 2.07 万对/秒）；
   996 号整批编码+解码约 37.3 ms，996 个假名唯一。

**未做 / 不在范围内（如实说明）**：

- 本库是题面规定的**防御性编号可逆化**工具，不包含、也不允许用于任何攻击/利用/绕过；
  未进行、也未声称进行密码学安全审计或抗泄露强度证明。四轮 Feistel + HMAC 掩码的
  设计满足题面规范与可逆性，但密钥管理、密钥轮换流程、导出记录的访问控制需由部署方负责。
- 未做网络/真实系统联调；未读取任何凭据；所有密钥均为合成测试串。
- 性能数字来自单机单次运行，仅作量级参考。
- 循环游走次数取决于 `M/2^W`：本库始终取“最小偶数位宽”，故 `2^W < 4M`
  （W=2 的 M=1 特例除外），期望游走次数为常数量级；超大域（接近 `2^W`）时
  每次编码平均仅约 1 次 Feistel。

## 7. 目录结构

```
workspace/
├── README.md                     # 本文件
├── .gitignore
├── pseudonym_perm/               # 库（仅标准库）
│   ├── __init__.py               # 公开 API 导出
│   ├── errors.py                 # 异常层次
│   ├── domain.py                 # 业务范围/保留区 -> 连续秩、偶数位宽
│   ├── feistel.py                # HMAC 轮掩码、四轮 Feistel、正反循环游走
│   ├── versioning.py             # VersionConfig / PseudonymLibrary / 记录 / JSON 持久化
│   ├── table.py                  # 小域黄金表与 Markdown/CSV 渲染
│   ├── cli.py                    # 命令行
│   └── __main__.py               # python3 -m pseudonym_perm
├── tests/                        # 73 个 unittest 用例 + 独立参考实现
│   ├── reference_impl.py
│   ├── test_domain.py
│   ├── test_feistel.py
│   ├── test_cycle_walk.py
│   ├── test_versions.py
│   ├── test_reserved_errors.py
│   ├── test_table_artifact.py
│   ├── test_cli.py
│   └── test_workflow.py
└── examples/
    ├── small_domain_table.md     # 小域正反向表 + 16 个轮掩码黄金向量 + 复核脚本
    ├── small_domain_table.csv    # 同表 CSV（与代码渲染结果一致，有测试锁定）
    └── sample_versions.json      # demo-small-v1 版本库样例（合成密钥，0600）
```

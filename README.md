# securecast — 双通道带校验保密通告接收库

接收端从两条线路接收同一份保密通告：

* 一条线路传输 **DATA 帧**（原始数据块）；
* 另一条线路传输 **XOR 帧**（若干明文块的逐字节异或）；
* 每帧带有序号与 HMAC-SHA256 **帧认证标签**；
* 消息清单（`Manifest`）给出块数、块大小以及每个明文块的 **块级 HMAC**。

本库负责：**先核验来帧 → 再从已认证等式中恢复能唯一确定的块 →
只有通过块级校验的块才交给阅读端**。全部实现仅使用 Python 3.11
标准库（`hmac` / `hashlib`），无第三方依赖；测试只使用本地合成数据
与本地测试密钥，不访问网络、不读取任何凭据、不生成或执行任何
攻击/利用/绕过载荷。

## 目录结构

```
workspace/
├── securecast/
│   ├── __init__.py     # 公开 API 汇总导出
│   ├── crypto.py       # HMAC-SHA256 帧标签、块 HMAC、异或、规范编码
│   ├── models.py       # Frame / Manifest / PublishedBlock / 冲突记录等值对象
│   ├── receiver.py     # Receiver 核心：核验、GF(2) 求解、块级校验、冲突处理
│   └── samples.py      # 本地测试密钥派生与可复现合成样本生成
└── tests/
    ├── _helpers.py     # 测试夹具（合成会话、故障注入辅助）
    ├── test_basic.py
    ├── test_recovery.py
    ├── test_conflict.py
    ├── test_edge_cases.py
    └── test_samples.py
```

## 运行方法

在工作区根目录执行：

```bash
python3 -m unittest discover -s tests -v
```

隔离模式（不读取当前目录的第三方同名模块，效果等价）：

```bash
python3 -I -m unittest discover -s tests -v
```

## 公开 API

### 密码学原语（`securecast.crypto`，包顶层可直接导入）

| 名称 | 说明 |
| --- | --- |
| `compute_frame_tag(frame_key, frame_type, seq, indices, payload) -> bytes` | 计算帧 HMAC-SHA256 标签 |
| `verify_frame_tag(frame_key, frame_type, seq, indices, payload, tag) -> bool` | 恒定时间帧认证；任何输入异常都视为失败 |
| `compute_block_hmac(block_key, block) -> bytes` | 计算明文块 HMAC（清单期望值） |
| `verify_block_hmac(block_key, block, expected) -> bool` | 块级校验 |
| `canonical_frame_bytes(...)` | 帧的确定性规范字节编码（标签计算基础） |
| `xor_blocks(blocks) -> bytes` | 等长块逐字节异或 |
| `FRAME_TYPE_DATA` / `FRAME_TYPE_XOR` | 帧类型常量（0 / 1） |

帧标签与块 HMAC 使用不同域分隔前缀（`SCF1|frame-v1`、
`SCF1|block-v1`），避免用途混淆；所有摘要比对走
`hmac.compare_digest`。

### 数据模型（`securecast.models`）

* `Frame(frame_type, seq, indices, payload, tag, line=0)`：不可变帧对象。
  DATA 帧 `indices` 为单元素；XOR 帧 `indices` 为参与异或的块序号。
  `line` 仅作来源追踪，不参与标签计算。
* `Manifest(block_count, block_size, block_hmacs)`：消息清单。
* `PublishedBlock(index, data, dependencies, tainted, taint_reasons)`：
  已发布块；`tainted=True` 表示发布后依据出现问题，阅读端应视为不可信。
* `ConflictRecord(seq, first, second)`：同序号双版本冲突依据。
* `IngestResult(accepted, status, detail)`：单帧处理结果，状态取值
  `accepted` / `duplicate` / `bad_tag` / `equivocation` /
  `invalid_frame` / `contradiction`。
* `TaintReason`：`equivocation`、`block_hmac_failed`、
  `undetermined_after_conflict`。

### 接收端（`securecast.receiver.Receiver`）

```python
from securecast import Receiver, Manifest, build_sample_session

session = build_sample_session()
receiver = Receiver(session.manifest, session.frame_key, session.block_key)

for frame in session.frames:
    result = receiver.ingest_frame(frame)   # 先核验，再求解
    # result.status 见上表

new_blocks = receiver.drain_new()           # 取走新块；每块只释放一次
all_blocks = receiver.published_blocks()    # 查看全部已发布块（含污染标记）
block = receiver.get_block(0)               # 按序号查询
receiver.conflicts                          # 冲突依据（两个版本都保留）
receiver.conflicted_sequences               # 发生 equivocation 的帧序号
receiver.inconsistencies                    # 已认证等式之间的矛盾留痕
receiver.rejected_frames                    # 坏帧 / 结构非法帧留痕
receiver.block_hmac_failures                # 唯一确定但块级 HMAC 失败的块
receiver.stats()                            # 处理统计
```

### 样本生成（`securecast.samples`）

* `derive_test_keys(seed)`：由固定种子 SHA-256 派生帧密钥与块密钥。
* `build_sample_session(block_count=6, block_size=16, xor_groups=...)`：
  生成可复现合成会话（默认 6 个 DATA 帧 + 3 个 XOR 帧）。
* `make_data_frame` / `make_xor_frame`：构造带合法标签的帧。
* `flip_frame_tag` / `mutate_frame_payload`：仅用于负向测试的本地
  变异辅助（制造必然被核验拒绝的帧），不产生任何攻击载荷。

## 处理流程与关键语义

1. **结构校验**：帧类型合法、载荷长度等于清单块大小、块序号在清单
   范围内、DATA 帧单成员、XOR 帧成员 ≥2 且无重复。
2. **帧级认证**：标签不匹配的帧直接拒绝并留痕，绝不进入线性系统。
3. **GF(2) 等式求解**：每个已认证帧是一个 GF(2) 等式（位掩码系数 +
   逐字节右端常数），消元时同步维护每行的源帧集合（对称差）。
   完整高斯-若尔当消元后，只有系数为单位向量的主元行对应的块才是
   **唯一确定**的；存在自由变量时不猜测任何块。
4. **块级校验**：唯一确定的取值必须通过清单中的块 HMAC 才发布；
   失败则留痕（`block_hmac_failures`）且永不进入阅读端队列。
5. **幂等交付**：完全相同的重复帧按 `duplicate` 忽略；乱序到达最终
   收敛到相同结果；`drain_new()` 保证同一块只释放一次。
6. **同序号冲突（equivocation）**：两个版本均通过帧认证但内容不同
   时，两个版本都保留为 `ConflictRecord`，该序号等式全部隔离并重建
   系统。认证依据（RREF 最简主元行源帧，含历史累积）命中冲突帧的
   已发布块标记 `equivocation`；重建后无法再唯一确定的块追加
   `undetermined_after_conflict`；污染块从待读队列移除，不会二次
   释放；与冲突无关的独立分量继续正常处理与发布。
7. **已认证等式矛盾**：同系数、不同右端的新帧（标签合法）按
   `contradiction` 拒绝并留痕，不影响已发布结果。

## 验证范围（44 个测试，全部离线、合成数据）

| 测试文件 | 覆盖内容 |
| --- | --- |
| `test_basic.py` | 规范编码确定性与域分隔、帧标签正/负向核验、块 HMAC、全量交付、`drain_new` 单次释放、统计口径 |
| `test_recovery.py` | 由 XOR 等式唯一恢复缺失块、欠定系统不猜测、乱序收敛、两路交错逐步可解、重复帧幂等、块级 HMAC 失败不发布、DATA 帧直接定块 |
| `test_conflict.py` | 发布后冲突精确标记依赖块与冲突依据保留、独立分量继续处理、发布前冲突隔离、XOR 帧冲突、多版本证据累积、已认证矛盾等式拒绝、坏标签/变异载荷/越界序号/非法成员等结构拒绝 |
| `test_edge_cases.py` | 交错发布顺序、多冲突独立累积、线路隔离、重复→冲突升级、主元依赖对称差、坏标签第二版不构成冲突、污染块不重新入队、跨序号同块矛盾 |
| `test_samples.py` | 样本可复现性、测试密钥区分、自定义 XOR 分组、洗牌+重复投递端到端、冲突后独立子系统重建 |

## 安全边界

* 仅实现题面规定的**防御性**核验与一致性判断；
* 不含、不生成、不执行任何利用、入侵、攻击或规避代码；
* 故障注入辅助函数只在本地合成帧上制造可被核验拒绝的变异；
* 不联网、不安装依赖、不接触真实账户或设备。

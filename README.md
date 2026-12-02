# offline-merkle-signer

离线 Merkle 树签发器的 Go 1.20 参考实现。一棵固定大小的完整二叉 Merkle
树只有有限个一次性签名叶；签发状态分布在两种可独立掉电的介质上：

- **不可回退计数器介质**（`CounterStore`）：预留叶号，`Add(1)` 一旦成功即
  持久且单调，任何后续掉电都不能让它倒退；
- **普通记录区介质**（`RecordStore`）：保存已封存的回执，可能被一份较旧的
  快照替换（回滚）。

验证端只持有树根，不接触任何签发端状态或秘密。

## 公开 API

包名 `merklesigner`，模块名 `offline-merkle-signer`，无第三方依赖。

### 树与摘要

| 符号 | 说明 |
| --- | --- |
| `DigestSize` / `Hash256(...)` | 32 字节摘要；SHA-256，带域分离前缀 |
| `NewTree(leafPubKeys [][]byte) (*Tree, error)` | 叶数必须为 2 的幂，每个公钥 32 字节 |
| `(*Tree).Root()` | 树根摘要（拷贝） |
| `(*Tree).LeafCount()` | 叶数 |
| `(*Tree).LeafDigest(i)` | 叶 i 在树上的摘要 `H(0x00 ‖ pubkey)` |
| `(*Tree).LeafPublicKey(i)` | 叶 i 提交的原始一次性公钥标识 |
| `(*Tree).AuthPath(i)` | 从叶到根的相邻摘要与左右方位（`SideLeft`/`SideRight`） |
| `PathNode{Side, Sibling}` | 一层认证路径：兄弟摘要及其方位 |

### 样例一次性签名回调

W-OTS 风格（w=16，64 个消息半字节 + 3 半字节校验和，67 条哈希链）的紧凑
样例，仅依赖 SHA-256：

| 符号 | 说明 |
| --- | --- |
| `LeafSigner` 接口 | `SignLeaf(leafIndex, msgDigest) (LeafSignature, error)` |
| `LeafVerifier` 接口 | `VerifyLeaf(leafPubKey, msgDigest, sig) error` |
| `LeafKeySource` 接口 | `LeafPublicKey(leafIndex)`，用于建树 |
| `NewSampleLeafSigner(seed, leafCount)` | 确定性派生全部一次性密钥 |
| `(*SampleLeafSigner).Usage()` / `CallCount(i)` | 实际调用过的叶号（排序）/ 单叶调用次数 |
| `ErrLeafAlreadyUsed` | 同一叶号第二次签名时返回（一次性强制） |
| `SampleLeafVerifier{}` | 无状态验证器；所需材料全部由回执携带 |

### 签发状态机

| 符号 | 说明 |
| --- | --- |
| `Config{Tree, Signer, Verifier, Counter, Records}` | 装配树、回调与两种介质 |
| `Open(cfg) (*Signer, error)` | 从两介质恢复并对账；逐条密码学复核旧回执 |
| `(*Signer). Sign(requestID, msgDigest) (Receipt, error)` | 见下方语义 |
| `(*Signer).Lookup(id)` | 取已封存回执，无则 `ErrNoRecord` |
| `(*Signer).ReservedCount()` / `SealedCount()` / `SkippedLeaves()` | 预留数 / 封存数 / 作废叶号（排序拷贝） |
| `(*Signer).Root()` | 树根 |

`Sign` 的语义：

1. 同编号同摘要：直接返回已封存回执，**不**触碰计数器与叶回调；
2. 同编号改摘要：返回 `ErrRequestConflict`，不消耗新叶；
3. 新编号：先在计数器上预留叶号（先持久），再对该叶号**恰好调用一次**
   回调，最后原子封存回执。预留之后任何失败都把该叶号永久记为 skipped，
   绝不重用、绝不重试该叶的回调。

哨兵错误：`ErrRequestConflict`、`ErrTreeExhausted`、`ErrCounterReverted`、
`ErrRecordCorrupt`、`ErrInvalidRequest`、`ErrNoRecord`。

### 只持树根的验证端

| 符号 | 说明 |
| --- | --- |
| `NewVerifier(root, leafCount, leafVerifier)` | 只需可信树根、叶数与叶验证回调 |
| `(*Verifier).Verify(Receipt) error` | 核对叶位置、左右相邻摘要、根绑定与叶签名、消息摘要 |

错误分类：`ErrBadPosition`、`ErrBadPath`、`ErrBadSignature`、`ErrBadRoot`、
`ErrBadInput`。

### 介质实现

| 符号 | 说明 |
| --- | --- |
| `CounterStore` / `RecordStore` | 介质接口 |
| `MemCounter` / `MemRecords` | 内存实现 + 故障注入（`FailNextAdd`、`Rewind`、`FailNextSave`、`Snapshot`/`Restore`） |
| `FileCounter` / `FileRecordStore` | 文件实现：临时文件 + fsync + 原子 rename + 目录 fsync |
| `RecordData{Receipts, Skipped}` | 普通记录区的完整内容（JSON，base64 承载字节串） |

## 运行方法

```bash
go test ./...            # 全部测试
go test -race ./...      # 竞态检测
go test -cover ./...     # 覆盖率（本地实测 88.0%）
go vet ./...             # 静态检查
gofmt -l .               # 格式检查（无输出即通过）
```

仅使用标准库，无需联网、无需安装依赖。Go 版本：1.20.2。

## 掉电/恢复不变量与验证范围

全部结论均来自本地合成数据上的实际执行与断言（共 28 个测试函数）。

### 正常与重取（`sign_test.go`）

- 8 叶全量签发：每个叶号按序使用，回执经只持树根的验证端通过，左右方位
  与叶的二进制位置一致；
- 同编号同摘要重取：返回字节级相同的回执，计数器与回调次数均不增长；
- 同编号改摘要：`ErrRequestConflict`，不消耗叶，原回执仍可验证；
- 树耗尽：返回 `ErrTreeExhausted`，已封存请求的重取仍成功；
- 空编号 / 长度错误的摘要：`ErrInvalidRequest`，不预留任何叶。

### 两介质交错掉电（`sign_test.go`、`file_media_test.go`）

- **封存前掉电**：计数器已预留而记录区无回执，恢复后该叶号列入
  `SkippedLeaves`，回调从未触达该叶；恢复后签发顺延到下一叶号；
- **封存时介质故障**：一次性密钥已被回调使用，恢复后该叶记为 skipped，
  同编号重试取新叶，旧叶回调次数保持 1；
- **计数器预留前故障**：预留未提交，不消耗叶、回调不执行，重试成功；
- **多次交错掉电**：不连续的作废叶号（如 1、3、4、5）被完整、排序列明；
- **较旧普通记录区 + 较高计数器**：恢复服务，记录区缺失的已预留叶号全部
  列为 skipped，计数器保持高值不回退；丢失回执的请求按新请求在更高叶号
  重新签发，历史叶号回调次数仍为 1；
- 以上场景在内存介质与真实文件介质（含备份/还原旧记录文件）上各验证一遍。

### 单次回调强制（全部测试通过 `CallCount`/`Usage` 断言）

- 每个被封存的叶号恰好调用一次 `SignLeaf`；
- 作废叶号调用 0 次；回执随旧记录区丢失但历史上已签的叶号仍为 1 次且不
  再被使用；
- 样例回调自身对同叶号二次调用返回 `ErrLeafAlreadyUsed`。

### 只持树根的验证（`verifier_test.go`）

对同一回执分别篡改：消息摘要、叶位置、兄弟方位、兄弟摘要、叶公钥、叶签
名值、根绑定、截断路径、非法方位标记、异树验证端——每类都返回对应的
`ErrBad*` 错误；未篡改回执通过验证，并覆盖 JSON 序列化往返。

### 恢复时的防御性拒绝（`verifier_test.go`）

- 计数器倒退到记录区所需叶号之下：`ErrCounterReverted`；
- 记录区出现重复叶号 / 重复请求编号：`ErrRecordCorrupt`；
- 记录区中的回执密码学不成立：对应 `ErrBadSignature` 等具体错误；
- 树构造参数非法（非 2 的幂、空树、错误公钥长度、越界下标）均报错。

## 设计要点与边界说明

- **持久化顺序**：先计数器（预留）后回调（花密钥）再记录区（封存）。文件
  介质以 temp+fsync+rename+目录 fsync 提供原子替换；
- **对账规则**：`Open` 时凡 `[0, counter)` 内既无封存回执又未标记 skipped
  的叶号一律补记为 skipped，因此计数器高、记录区旧时服务可立即恢复；
- **回执自包含**：叶公钥、认证路径、叶签名公钥束全部在回执内，验证端只需
  树根；
- **哈希域分离**：叶节点 `H(0x00 ‖ …)`、内部节点 `H(0x01 ‖ …)`，避免二义性；
- 样例 W-OTS 为教学级紧凑实现，不应用于生产安全场景；接口允许替换为任意
  一次性签名方案。

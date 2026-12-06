# encryptedindex — 带状态的加密关键词索引（Go 1.20.2）

针对题面场景的本地实现：档案外包方持**一次性查询令牌**，列出某个关键词在
**令牌签发当时**对应的文档；旧令牌在密码学上无法读到之后追加/撤销的记录。
存储层为每个关键词维护一条带独立秘密的加密链，写入遵循「先持久化记录、
后提交链头」的顺序，查询从获准链头向过去回溯并按每个文档的最近一次操作
归约；认证失败或断链时返回**不完整结果**。

- 语言/工具链：Go `go1.20.2 darwin/arm64`（`go.mod` 声明 `go 1.20`）
- 依赖：**仅使用 Go 标准库**（`crypto/aes`、`crypto/cipher`、`crypto/hmac`、
  `crypto/sha256`、`crypto/rand` 等），`go.mod` 无任何 `require`，全程离线。
- 所有验证均使用本地合成数据与进程内模拟存储，不接触真实账户、设备或外部
  系统；本仓库只实现题面要求的防御性存储机制与功能测试，不含任何攻击/利用
  载荷。

---

## 1. 协议设计

### 1.1 每个关键词一条秘密链

每个关键词（`Keyword`）对应一条只允许向过去追溯的链。每次新增
（`OpAdd`）或撤销（`OpRevoke`）关联，`Client.Submit` 都会：

1. 生成一个**独立的 256-bit 新链秘密** `s_i`（`crypto/rand`）；
2. 由 `s_i` 经域分离的 HKDF-SHA256（RFC 5869 自实现）派生：
   - 记录位置 `loc_i = Location(s_i)`，32 字节存储键，info 标签
     `encryptedindex/v1/record-location`；
   - 记录密钥 `k_i`（AES-256-GCM），info 标签
     `encryptedindex/v1/record-aes-256-gcm-key`；
3. 用 `k_i` 做 AES-256-GCM 认证加密，随机 12 字节 nonce，AAD 绑定
   `encryptedindex/v1/record-aad || loc_i`（记录被挪动到别的位置会认证
   失败）。

认证加密的记录明文为规范长度前缀编码，包含题面要求的全部字段，并附加
绑定上下文：

```
version(=1) | keyword(4B长度+UTF-8) | seq(uint64, 从1连续)
| prevSecret(32B，前一项秘密；首链为全零) | docCode(4B长度+UTF-8，文档代号)
| op(1B: 1=add, 2=revoke) | timestamp(unix nano, uint64)
```

存储 blob 线格式：`"EIR1" | nonceLen(=12) | nonce(12) | ciphertext+GCM tag`。

链的方向是「新记录指向前一项秘密」：第 `i` 条记录的认证明文里才有
`s_{i-1}`。后续链接的秘密 `s_{i+1}, s_{i+2}, ...` 从不出现在旧记录中，
因此持有旧链头 `s_k` 的令牌只能派生/打开前缀 `1..k`，在密码学结构上
无法到达之后追加的链接（测试
`TestOldTokenTraversalNeverReachesLaterLinks` 用位置记录器逐条证实）。

### 1.2 一次性查询令牌

`Token` 是携带授权链头的 bearer 能力：

```go
type Token struct {
    Keyword  Keyword      // 令牌作用域关键词（HMAC 保护）
    Seq      uint64       // 授权链头序号
    Head     LinkSecret   // 授权链头秘密 s_n：派生头记录位置与密钥
    ID       [16]byte     // 随机令牌 ID，用于一次性消费
    IssuedAt int64        // 签发时间（秒）
}
```

令牌线格式：`eidx1t.` + Base64URL(`payload || HMAC-SHA256(tokenKey, payload)`)，
`ParseToken` 以常量时间比较校验 HMAC。`tokenKey` 是查询服务侧的令牌元数据
完整性密钥（部署时保管）；真正的快照能力来自令牌内的链头秘密。

- `Index.Query(ctx, wire)`：纯令牌驱动的可重复快照查询，**不读取可变的
  当前链头**，所以旧令牌永远还原旧前缀。
- `Index.QueryOnce(ctx, wire)`：先通过 `Store.ConsumeToken` 在持久存储中
  原子标记令牌 ID 已消费，再执行同样的遍历；重复出示返回
  `ErrTokenConsumed`，且消费状态在模拟「重启」后仍然有效。
- `Index.IssueToken(ctx, keyword)`：查询服务读取当前已提交链头并签发新
  令牌（给外包方的标准发牌入口）。`Client.Add/Revoke` 成功后也直接返回
  本次提交对应的令牌。

### 1.3 提交顺序与崩溃窗口

写入严格按以下顺序（`Client.Submit`）：

1. 校验请求；按 `RequestID` 查持久幂等意图（快速去重）；
2. 读关键词当前已提交链头（不存在则为 genesis，`seq=1`、`Prev=全零`）；
3. 分配新秘密、派生位置/密钥、密封记录；
4. **持久化边界 1**：`Store.PutRecord(loc, blob)` 成功后记录即落盘；
5. **提交点**：`Store.CommitMutation` 在同一临界区原子完成
   「写入新链头 + 写入 RequestID 意图」，并做链头 CAS
   （`Expected` 必须与当前头的 `Seq/Secret` 完全一致）；
6. 只有提交成功后才把新令牌返回给客户端。

由此得到两个可模拟的断电窗口：

- **持久化前断电**（`Hooks.BeforeRecordPersist` 返回
  `ErrSimulatedPowerLoss`）：记录从未写入；链头、意图均不变；重启后用
  同一 `RequestID` 重试，正常提交且链上只有一条新链接。
- **持久化后、提交前断电**（`Hooks.AfterRecordPersist`）：记录已在磁盘
  （孤儿记录），但链头仍是旧头、意图不存在；重启后同 `RequestID` 重试
  会生成**全新秘密与新位置**的记录并提交；旧令牌视图不变，新查询只走
  已提交前缀，永不访问孤儿位置（测试用 `recordingStore` 断言遍历位置
  集合）。孤儿记录不被删除（模拟真实存储），但从链头不可达。

### 1.4 查询归约与不完整报告

`Index.QueryToken` 从 `(tok.Head, tok.Seq)` 开始循环：

1. `loc = Location(secret)` → `Store.GetRecord`；
2. `openRecord` 做 AES-GCM 认证与 AAD 校验；
3. 解码明文并校验 `Seq == 期望值`、`Keyword == 令牌关键词`、
   genesis 标记位置一致；
4. 按遍历顺序（新→旧）记录每个链接的 `DocState`；同一文档**第一次遇到
   即其最近一次操作**：`OpAdd` → 列入结果，`OpRevoke` → 不列入；
5. 遇到 `Prev == 全零` 且 `Seq == 1` 时完整结束。

输出 `QueryResult`：

- `Complete bool`：遍历是否完整到达 genesis；
- `Listed []DocCode`：最近操作为 add 的文档，按代号字典序排序
  （即「该关键词当时对应的文档」的答案）；
- `States map[DocCode]Op`：前缀内每个文档的最近操作；
- `History []DocState`：新→旧的全部已解码链接（含被取代的操作与序号）；
- `Fault *QueryFault`：失败点分类 `authentication_failed` /
  `malformed_record` / `missing_record` / `chain_gap` /
  `keyword_mismatch`，带 `Seq`、`Location` 与底层错误。

任何故障都返回**非空 `QueryResult`**（含故障前已还原的前缀状态）和非空
error；`errors.Is(err, ErrIncompleteQuery)` 成立，且可进一步用
`errors.Is` 分类到 `ErrAuthenticationFailed`、`ErrNotFound`、
`ErrChainBroken` 等哨兵。

### 1.5 幂等、重复提交与并发交错

- `RequestID` 是客户端幂等键。同一 ID + 同一负载指纹重复提交（含进程
  重启后）返回**同一个令牌 wire**，链不增加链接；同一 ID 搭配不同
  关键词/文档/操作返回 `ErrRequestConflict`。
- `MemoryStore.CommitMutation` 原子处理意图插入与链头 CAS：并发同 ID
  的多个客户端只有一个提交，其余拿到 `duplicate=true` 的原始意图令牌；
  并发不同 ID 时，CAS 失败者收到 `ErrHeadConflict`，`Client` 用全新
  秘密从最新头重试（上限 32 次），其先前已持久化的记录成为不可达孤儿。
- 单个 `Client` 内按关键词加锁串行化；多个 `Client`（模拟多进程）靠
  存储层原子 CAS + 重试保证链不分叉、序号连续。

---

## 2. 公开 API

包名 `encryptedindex`（模块 `encryptedindex`，根目录即包）。

| 类别 | 公开符号 | 说明 |
|---|---|---|
| 类型 | `Keyword`、`DocCode` | 关键词 / 文档代号（string 定义类型，支持 UTF-8） |
| 操作 | `Op`、`OpAdd`(=1)、`OpRevoke`(=2)、`Op.String()`、`Op.Valid()` | 关联操作 |
| 密码学 | `LinkSecret`（`[32]byte`）、`Location(LinkSecret) [32]byte` | 链秘密与位置派生 |
| 令牌 | `Token`、`NewToken(...)`、`(*Token).Encode(key)`、`ParseToken(wire,key)` | 一次性能力令牌 |
| 查询 | `Index`、`NewIndex(store, opts...)`、`WithTokenKey(key)` | 查询引擎 |
| 查询方法 | `(*Index).Query(ctx, wire)`、`QueryToken(ctx, *Token)`、`QueryOnce(ctx, wire)`、`IssueToken(ctx, Keyword) (*Token, string, error)`、`TokenKey()`、`Store()` | 快照查询 / 单次消费查询 / 发牌 |
| 结果 | `QueryResult{Complete, Listed, States, History, Fault, ...}`、`DocState{Doc,Op,Seq}`、`QueryFault{Kind,Seq,Location,Err}`、`QueryFaultKind` 及 `Fault*` 常量、`(*QueryResult).IncompleteError()` | 结果与故障报告 |
| 写入 | `Client`、`NewClient(store, opts...)`、`(*Client).Add(ctx, requestID, kw, doc)`、`Revoke(...)`、`Submit(ctx, Request)`、`Index()`、`TokenKey()` | 带协议编排的写入端 |
| 配置 | `ClientOption`、`WithClientTokenKey(key)`、`WithClientHooks(Hooks)`、`Hooks{BeforeRecordPersist, AfterRecordPersist, BeforeCommit}`、`PendingLink` | 密钥复用与断电注入 |
| 存储接口 | `Store`（`PutRecord/GetRecord/GetHead/GetIntent/CommitMutation/ConsumeToken`） | 可替换为真实 KV 的持久层接口；`CommitMutation` 必须原子 |
| 内存实现 | `MemoryStore`、`NewMemoryStore()`、`(*MemoryStore)` 全部 `Store` 方法、`RecordCount/HasRecord/RecordLocations` | 合成持久磁盘（并发安全） |
| 状态类型 | `HeadState{Keyword,Seq,Secret}`、`IntentRecord`、`MutationCommit{RequestID,Fingerprint,TokenWire,Expected,NewHead}`、`Request{RequestID,Keyword,Doc,Op}` | 提交/幂等数据 |
| 哨兵错误 | `ErrNotFound`、`ErrAuthenticationFailed`、`ErrMalformedRecord`、`ErrChainBroken`、`ErrIncompleteQuery`、`ErrInvalidToken`、`ErrTokenConsumed`、`ErrRequestConflict`、`ErrHeadConflict`、`ErrSimulatedPowerLoss` | 均可用 `errors.Is` 分类 |

### 最小用法

```go
package main

import (
    "context"
    "fmt"

    "encryptedindex"
)

func main() {
    ctx := context.Background()
    store := encryptedindex.NewMemoryStore()

    // 写入端（档案系统）；不传 token key 时自动生成，可用 client.TokenKey() 取回。
    client, err := encryptedindex.NewClient(store)
    if err != nil { panic(err) }
    key := client.TokenKey()

    // 每次提交都需要客户端幂等键；返回的令牌即该检查点的授权链头。
    tok, err := client.Add(ctx, "req-001",
        encryptedindex.Keyword("合同关键词"), encryptedindex.DocCode("DOC-001"))
    if err != nil { panic(err) }
    wire, err := tok.Encode(key)
    if err != nil { panic(err) }

    // 查询服务（外包方只持有 wire 字符串）。
    reader, err := encryptedindex.NewIndex(store, encryptedindex.WithTokenKey(key))
    if err != nil { panic(err) }

    res, err := reader.Query(ctx, wire) // 可重复的快照读
    if err != nil {
        // err 满足 errors.Is(err, encryptedindex.ErrIncompleteQuery)
        // 时 res.Complete==false，res.Fault 给出故障类别与位置。
        panic(err)
    }
    fmt.Println(res.Complete, res.Listed) // true [DOC-001]

    // 若要强制“一次性”：
    // res, err = reader.QueryOnce(ctx, wire)
    // 第二次将返回 errors.Is(err, encryptedindex.ErrTokenConsumed)。
}
```

接入真实存储时，实现 `Store` 六个方法即可；关键约束是
`CommitMutation` 必须把链头更新与意图写入做成原子提交（单 KV 事务或
CAS + 去重表），记录值就是 `PutRecord` 写入的不透明 blob。

---

## 3. 文件结构

| 文件 | 内容 |
|---|---|
| `go.mod` | 模块 `encryptedindex`，`go 1.20`，无第三方依赖 |
| `errors.go` | 哨兵错误、`Op` 与操作常量、`QueryFault`/故障类别、`Keyword`/`DocCode` |
| `crypto.go` | 链秘密、HKDF-SHA256、位置/密钥派生、AES-256-GCM 封包、记录规范编码与越界安全解码 |
| `token.go` | 令牌结构、HMAC 线格式、`Encode`/`ParseToken`（常量时间校验） |
| `store.go` | `Store` 接口、`HeadState/IntentRecord/MutationCommit`、并发安全的 `MemoryStore` 与测试观察辅助 |
| `index.go` | 查询引擎：回溯遍历、最近操作归约、完整性/故障分类、`QueryOnce`、`IssueToken` |
| `client.go` | 写入编排：请求校验、幂等快路径、两阶段持久化协议、每关键词锁、CAS 冲突重试、断电钩子 |
| `crypto_test.go` | 密码学原语与令牌的 6 个测试 |
| `index_test.go` | 17 个场景测试：生命周期/快照隔离/故障/一次性令牌/两类断电/重复提交/并发交错/CAS 重试/多关键词/端到端叙事 |
| `example_test.go` | 外部包视角的公开 API 示例 `ExampleNewClient`，带 `// Output: true [DOC-001]` 断言，证明 README 用法可编译运行 |
| `README.md` | 本文件 |

---

## 4. 运行方法（实测）

环境：本机 `go version go1.20.2 darwin/arm64`；无需联网、无需安装依赖。

```bash
go test ./...                 # 题面要求的命令
go test -v ./...              # 查看每个用例
go test -race -count=1 ./...  # 竞态检测
go test -vet=all -count=1 ./...# 全部 vet 分析器
go test -cover ./...          # 覆盖率
gofmt -l .                    # 格式检查（无输出即干净）
```

本次复核的实际输出（在本工作区、Go 1.20.2 下执行）：

- `go test ./...` → `ok  encryptedindex`；
- `go test -v -count=1 ./...` → **23 个测试函数与 1 个 `ExampleNewClient`
  全部 `--- PASS`**（无跳过；示例输出断言为 `true [DOC-001]`）；
- `go test -race -count=1 ./...` → `ok  encryptedindex`（无 data race）；
- `go test -count=5 ./...` → `ok  encryptedindex`（并发/重试用例重复
  5 轮稳定）；
- `go test -vet=all -count=1 ./...` → `ok  encryptedindex`；
- `go test -cover ./...` → `coverage: 83.2% of statements`
  （未覆盖部分主要是不可达的 HKDF panic 分支、存储后端非 NotFound
  错误分支与少量防御性错误路径）；
- `gofmt -l .` 无输出。

---

## 5. 验证范围与题面要求对照

所有数据均为测试内合成（如关键词 `档案外包-合同关键词-2026`、文档代号
`DOC-C001`…`DOC-C004`），断言全部基于实际执行结果。

| 题面/任务要求 | 对应测试 | 验证内容与结果 |
|---|---|---|
| 正常 add/revoke/再 add，按最近操作列出 | `TestLifecycleSnapshotAndLatestOpReduction`、`TestMultipleKeywordsInterleavedAreIsolated` | 4 步链各检查点结果正确；撤销后该文档不再列出；历史顺序为新→旧 |
| 旧令牌不能读后来追加记录（核心性质） | `TestOldTokenTraversalNeverReachesLaterLinks`、叙事测试末尾三段旧令牌断言 | 记录器证明旧令牌只拉取前缀位置（t1 仅 1 个位置、t2 仅 s2/s1），绝不触碰 `Location(t3.Head)`；追加后 wV1/wV2/wV3 结果与签发时一致 |
| 每次变更分配独立新秘密、位置由新秘密派生、记录含前秘密/文档/操作 | `TestLocationDerivedFromSecret`、`TestSealOpenRecordRoundTrip`、生命周期测试中的 `Head !=` 断言 | 秘密两两不同、位置稳定且随秘密变化、位置与密钥域分离；明文往返字段一致 |
| 认证加密；认证失败报告不完整 | `TestOpenRecordRejectsWrongSecretAndTampering`、`TestAuthenticationFailureReportsIncomplete` | 错密钥/改密文/改 nonce/挪位置均 `ErrAuthenticationFailed`；篡改头记录→空结果+`authentication_failed`；篡改中间记录→保留较新头部操作并在 seq=2 报故障 |
| 断链报告不完整 | `TestMissingRecordReportsBrokenChain`、`TestChainMetadataFaultsWithScriptedStore` | 删头记录/删中间记录→`missing_record` 与部分前缀；序号缺口、跨关键词、genesis 错位→`chain_gap`/`keyword_mismatch`；错误链可 `errors.Is` 分类 |
| 一次性查询令牌 | `TestQueryOnceConsumesTokenDurably`、`TestTokenEncodeParseAndTamper`、`TestInvalidTokenAndWrongKey` | 首次成功、二次 `ErrTokenConsumed`；重启新 Index 仍拒绝；篡改/HMAC 错密钥→`ErrInvalidToken` |
| 持久化前后断电模拟 | `TestCrashBeforeRecordPersist`、`TestCrashAfterPersistBeforeCommitOrphanUnreachable`、`TestSimulation_ArchiveOutsourcingStory` | 前窗口：无记录、头/意图不变，重试后恰好 2 条记录；后窗口：孤儿记录在盘、头仍旧，重试产生新秘密链接，新查询恰好 `[D0,D1]` 且遍历不含孤儿位置 |
| 重复提交 | `TestDuplicateSubmissionReturnsSameTokenAndOneLink`、`TestCommitMutationSameRequestIDAtStoreLevel`、`TestConcurrentSameRequestIDAcrossClientsDedupes` | 同 ID 同负载（含重启后、16 并发）返回同一令牌、链只增 1；同 ID 异负载→`ErrRequestConflict` |
| 交错/并发 | `TestConcurrentDistinctRequestsAcrossClientsAllCommit`、`TestCASConflictRetryBuildsFreshLink`、`TestMultipleKeywordsInterleavedAreIsolated` | 12 个独立 Client 并发不同请求全部成功，最终链 13 链接、序号 13..1 连续、文档集合精确；注入首次 CAS 冲突验证重试与孤儿记录；两关键词交错互不串读 |
| 端到端题面剧本 | `TestSimulation_ArchiveOutsourcingStory` | 初始 3 操作 → 两次断电/恢复 → 重复提交 → 旧令牌分别仍为 `[C001]`、`[C001,C002]`、`[C002]`；最新查询恰好 `[C002,C003,C004]` 且 History 为指定 5 步 |
| 输入校验 | `TestRequestValidation` | 空 RequestID/关键词/文档、非法 Op 均被拒绝 |

---

## 6. 模拟方法与如实声明的限制

- **断电模型**：本环境无法对 Go 进程做真实掉电。测试通过 `Hooks` 在协议
  精确步骤返回包装了 `ErrSimulatedPowerLoss` 的错误来中止本次调用，随后
  丢弃出错的 `Client`、用**同一个 `MemoryStore` 与同一个 token key**
  构造新 `Client/Index`，以此建模「进程重启、磁盘数据保留」。`MemoryStore`
  的写操作在互斥锁内立即生效并复制字节，等价于本合成验证中的持久化边界。
- **未覆盖/不声称**：不模拟真实磁盘 fsync 语义、进程被 SIGKILL 时的
  页缓存行为、存储介质损坏、网络分区与真实分布式 KV；`MemoryStore` 是
  进程内 map，不提供跨机器持久化。`Store` 接口与原子
  `CommitMutation` 契约是接入真实后端的位置。
- 密码学原语均为标准库成熟实现与本包内 RFC 5869 HKDF 组装；未进行
  独立形式化证明或第三方审计。令牌 HMAC 密钥、真实存储的加密静态密钥
  等部署密钥管理不在本实现范围内。
- 测试中固定 token key 仅为可复现的合成测试手段；生产使用
  `NewClient(store)` 自动生成或通过 `WithClientTokenKey` 注入受管密钥。
- 本仓库不包含、也不生成任何攻击、漏洞利用、绕过或入侵代码；故障测试
  只对自有合成存储做篡改/删除以验证题面要求的防御性不完整报告路径。

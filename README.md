# pseudorot — 签发侧版本化化名轮换库

纯 Go（Go 1.20，仅标准库）实现的签发侧库：按站点分组、用各组独立密钥经
HMAC-SHA256 为同一位登录者生成化名，并支持两阶段（预生成 → 分组确认）的
版本轮换。全部测试只使用本地合成数据，不访问网络、不接触真实账户。

## 设计要点如何对应题面

| 题面要求 | 实现方式 |
| --- | --- |
| 按站点分组、各组独立密钥的 HMAC 化名 | `AddGroup(groupID, key)`；化名 = `HMAC-SHA256(groupKey, domain ‖ lenpfx(groupID) ‖ lenpfx(tenant) ‖ lenpfx(subject) ‖ be64(version))` |
| 租户/主体/分组均为变长字节串，避免元组编码含混 | 每个字段前加 8 字节大端长度前缀；另有域分隔字节区分“化名派生”与“确认令牌”两种 HMAC 用途。含混性由单测与 fuzz（414 万次执行）验证 |
| 轮换先预生成每个分组的接替值 | `BeginRotation(now)` 为每个分组、每个已登记身份预生成 `primaryVersion+1` 的化名并冻结身份集合；确认前主化名不变 |
| 只有该分组确认后才成为新登录的唯一主化名 | `Confirm` / `ImportConfirmation` 按分组推进 `primaryVersion`；`PrimaryPseudonym` 只返回当前主版本化名 |
| 前后两次换代可交错 | 可连续调用多次 `BeginRotation`，确认顺序任意；各轮换状态独立存放（按 `(rotationID, groupID)` 命名空间） |
| 旧确认不能倒推主版本 | 仅当轮换未应用、其 `rotationID > lastApplied` 且目标版本恰为 `primaryVersion+1` 时才推进；迟到的旧确认返回 `Stale=true` 且为无操作 |
| 迁移清单仅含业务系统所属分组的新旧对应 | `MigrationList(systemID)` 只遍历该系统所在分组的历史；系统只属于一个分组 |
| 分组拆分时新加入方不得收到原组历史映射 | `SplitGroup` 建立全新密钥、版本 0、空历史的新分组；系统加入时记录可见性边界 `systemsJoin`，边界之前的映射一律不可见 |
| 重复导入同一份确认结果相同 | 派生是纯函数，确认令牌为确定性 HMAC；已应用的轮换再次导入返回 `Idempotent=true`，版本与历史不发生任何变化 |

### 确认令牌格式（自描述、自认证）

```
body  = lenpfx(groupID) ‖ be64(rotationID)
token = body ‖ HMAC-SHA256(groupKey, domainConfirm ‖ body)
```

导入时先做结构校验（`ErrInvalidToken`），再用分组密钥重算 MAC 做恒定时间比较
（`hmac.Equal`，失败返回 `ErrTokenAuth`），并核对令牌内嵌的分组与轮换号与信封
一致。篡改载荷、篡改标签、跨分组重放、轮换号错配均被拒绝。

## 公开 API

```go
iss := pseudorot.NewIssuer()

// 配置
iss.AddGroup(groupID, key []byte) error                       // 注册分组与密钥（key ≥ 16 字节）
iss.AttachSystem(systemID, groupID []byte) error              // 业务系统归属唯一分组
iss.RegisterIdentity(tenant, subject []byte) error            // 登记登录者；重复登记为 no-op
iss.SplitGroup(oldGroupID, newGroupID, newKey []byte, systemIDs ...[]byte) error

// 两阶段轮换
rid, err := iss.BeginRotation(now time.Time) (uint64, error)  // 为所有分组预生成接替值
conf, err := iss.ExportConfirmation(groupID []byte, rotationID uint64) (Confirmation, error)
res, err := iss.ImportConfirmation(c Confirmation) (*ConfirmResult, error) // 认证并导入（幂等）
res, err := iss.Confirm(groupID []byte, rotationID uint64) (*ConfirmResult, error) // 本地直接确认

// 查询
iss.PrimaryPseudonym(groupID, tenant, subject []byte) ([]byte, error) // 新登录唯一主化名（32 字节）
iss.PseudonymAt(groupID, tenant, subject []byte, version uint64) ([]byte, error)
iss.PrimaryVersion(groupID []byte) (uint64, error)
iss.RotationPseudonym(groupID, tenant, subject []byte, rotationID uint64) ([]byte, error)
iss.PendingRotations(groupID []byte) ([]uint64, error)
iss.MigrationList(systemID []byte) ([]MigrationEntry, error)
```

`ConfirmResult` 字段：`Applied`（是否推进了版本）、`Idempotent`（重复导入）、
`Stale`（迟到旧确认，未生效）、`GroupID`、`RotationID`、`PrimaryVersion`。

哨兵错误（均支持 `errors.Is`）：`ErrEmptyGroupID`、`ErrKeyTooShort`、
`ErrGroupExists`、`ErrUnknownGroup`、`ErrEmptySystemID`、`ErrUnknownSystem`、
`ErrSystemInGroup`、`ErrNoGroups`、`ErrNoIdentities`、`ErrUnknownRotation`、
`ErrInvalidToken`、`ErrTokenAuth`、`ErrUnknownIdentity`。

`Issuer` 所有方法带读写锁，可并发使用；所有返回的字节切片均为独立拷贝，
调用方修改不会污染内部状态。

## 运行方法

```bash
go test ./...                 # 全部单元测试 + Example
go test ./... -race -count=1  # 竞态检测
go test ./... -cover          # 语句覆盖率（本仓库实测 93.7%）
go test -fuzz=FuzzEncodeTuple -fuzztime=10s ./...
gofmt -l .                    # 无输出即格式正确
```

无外部依赖，`go.mod` 仅声明模块 `example.com/pseudorot` 与 `go 1.20`，
不需要联网或安装任何依赖。

## 验证范围（本地合成数据）

`rotator_test.go` 共 13 个测试 + 1 个 Example，覆盖：

1. 长度前缀编码无含混（含 `"ab"+"c"` vs `"a"+"bc"`、空串/nil 等价性）
2. 化名确定性、固定 32 字节长度、密钥/分组/租户/主体/版本任一维度变化即不同；
   HMAC 输入布局 golden 校验
3. 正常两阶段流程：预生成后确认前主化名不变；确认后只推进该分组；主化名等于
   预生成候选；迁移清单身份与新旧值正确
4. 交错换代：先确认新轮换，旧轮换迟到返回 `Stale` 且主版本不回退；历史只记
   实际生效的轮换；后续轮换仍可正常推进到 v2
5. 确认令牌重复导入幂等：版本、主化名、历史条目数完全不变；令牌确定性可重复导出
6. 迁移清单分组隔离 + 分组拆分：拆出方看不到原组历史、留守方保留全部历史；
   拆分后新分组从 v0 起且化名不同；中途加入的系统同样看不到加入前历史
7. 令牌安全：载荷篡改、标签篡改、跨分组重放、轮换号错配 → `ErrTokenAuth`；
   结构损坏 → `ErrInvalidToken`；失败导入不改变任何状态
8. 边界与错误：空分组、短密钥、重复分组、无分组/无身份轮换、系统重复挂载、
   未知分组/系统/轮换、拆分参数校验
9. 预生成冻结身份集合：后登记身份无候选（`ErrUnknownIdentity`）且不进入迁移历史
10. 重复身份登记为 no-op
11. 返回切片为独立拷贝
12. 8 个轮换并发确认：最终版本严格单调、恰好一个轮换生效
13. 两个分组交错决策互不影响（g1 用新轮换、g2 用旧轮换各自合法）

`fuzz_test.go` 随机化验证编码“不同元组 ⇒ 不同编码”及结构可解码性，
本地实测约 414 万次执行无失败。

## 安全边界

本库只实现题面规定的防御性判断（输入校验、HMAC 恒定时间认证、版本单调性、
分组可见性隔离），不含任何利用、入侵、攻击或绕过载荷；测试全部为本地离线的
普通功能测试，不接触真实账户、设备或外部系统。

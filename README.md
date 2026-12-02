# minres — 本地 QNAME 最小化委派解析

`minres` 是一个**纯本地、无网络**的 DNS 风格委派解析流程。它把一棵区委派树、
各区的预置应答和缓存有效期作为输入，在进程内模拟一次完整的递归解析。核心约束是
**QNAME 最小化（RFC 9156 式思想）**：解析器向每个父区只透露“找到下一处委派所必需
的那一个标签”，完整名称和真实查询类型只有到达最终权威区时才发出。

本项目不发起任何真实网络请求，不读取任何凭据，也不安装第三方依赖（仅用 Go 标准库）。

## 它如何满足题面要求

| 题面要求 | 实现位置与行为 |
| --- | --- |
| 父区只接收寻找下一处委派的查询 | 下降循环里对每个父区只发 `<下一标签>.<当前区>` 的 `NS` 查询（`resolver.go` 的 `resolveMinimised`） |
| 进入最终权威区后才发送完整名称和所求类型 | 循环结束后只发一次 `Ask(qname, qtype)`，`qtype` 为调用方真实类型 |
| 中途某层只是空节点就继续向下 | 树中不存在子委派的标签不产生新切点，也不发查询；同一区保持权威并继续消费剩余标签 |
| 区切点过期时退回最近仍可信的祖先 | `CutCache.TrustedStart` 从根向下沿缓存后缀走，过期切点连同其子树被驱逐，返回最近仍可信祖先；全部过期则回到根 |
| 权威区返回指向另一棵树的别名则重新从可用委派出发 | `Resolve` 遇 `KindAlias` 时以新名称重入整个最小化流程，仍有效的缓存切点被复用 |
| 测试逐条看到询问对象、名称、类型 | 每次查询都记录为一条 `QueryEvent{ServerID, QName, QType, Tick}`，测试对完整有序轨迹做精确断言 |
| 两条末端不同但共享父区的名称验证父区观察不到左侧主机标签 | `TestTwoNamesShareParentPrivacy` 解析 `www…` 与 `api…`，断言所有祖先区从未见到 `www`/`api`，也从未见到真实 `A` 类型 |

## 委派树与一次解析的轨迹示例

对于 `www.host.example.com.` 的 `A` 查询，冷启动时线上（即观察者记录到的）查询依次是：

```
root-a     com.                  NS
com-a      example.com.          NS
example-a  host.example.com.     NS
host-a     www.host.example.com. A     <- 只有最终权威区看到全名与真实类型
```

每个父区看到的 QNAME 都只比它自己多一个标签；最左侧的主机标签 `www` 绝不会出现在
任何祖先区。

## 公开 API（包 `minres`）

构造输入：

- `ParseName(s) (Name, error)` / `MustParseName(s) Name`：解析域名；标签按“最左在前”存储。
- `Name` 的方法：`String / IsRoot / Labels / Equal / IsSuffixOf / Parent / RelativeLabels`。
- `JoinName(relative, zone) Name`：在区名前拼接相对标签。
- `Zone{Name, ServerID, Children, DelegTTL}` 与 `(*Zone).AddChild`：构建委派树节点。
- `NewZoneTree(root, defaultTTL) *ZoneTree`：建树并按区名建索引。
- 记录类型：`RType`（`TypeA/TypeNS/TypeCNAME/TypeSOA/TypeAAAA`）、`RCode`（`NoError/NXDomain`）、`Record`。
- `Preset{Name, Type, RCode, Records, Alias, TTL}`：一条预置应答。
- `NewZoneAnswers(serverID)` + `Add(Preset)`，再 `NewAnswerBook().Add(...)`：汇总各区预置。
- `NewFakeClock() *FakeClock`，`(*FakeClock).Advance(d)`：确定性可控时钟。
- `NewAuthority(tree, book) *Authority`：把树与预置应答接成模拟服务器集群。
- `NewResolver(auth, tree, clock) *Resolver`：解析器入口。

执行与观测：

- `(*Resolver).Resolve(qname Name, qtype RType) (Result, error)`：执行一次最小化解析。
  - 成功返回 `Result{Records, NoData, AliasChain}`。
  - 哨兵错误：`ErrNXDomain`、`ErrNoData`、`ErrCNAMELoop`、`ErrTooManyCNAME`、`ErrMisconfiguredAuthority`（用 `errors.Is` 判断）。
- `(*Resolver).Observer() *Observer`：
  - `Events() []QueryEvent`：全部查询的有序副本；
  - `ForServer(id) []QueryEvent`：某个区服务器单独看到的查询；
  - `Count() int`、`String() string`。
- `(*Resolver).Cache() *CutCache`：
  - `TrustedStart(target) (zone, servers, ok)`：最近仍可信祖先切点；
  - `Len() int`、`SnapshotZoneNames() []Name`。

## 运行方法

```bash
go test ./...            # 题面要求的命令
go test ./... -v         # 逐用例查看
go test -race ./...      # 并发交错用例的数据竞争检查
go test ./... -cover     # 覆盖率（当前约 81%）
gofmt -l .               # 格式检查（应无输出）
```

## 验证范围（本地合成数据）

测试夹具是一棵纯合成的树（`resolver_test.go` 的 `newFixture`）：

```
.                 root-a   (向 com/net 的切点 TTL=30)
├─ com.           com-a
│  ├─ example.    example-a (向 host 的切点 TTL=20)
│  │  └─ host.    host-a
│  └─ other.      other-a
└─ net.           net-a    (切点 TTL=30)
   └─ target.     target-a
```

逐条断言的用例：

1. `TestMinimisedQuerySequence`：完整下降，逐事件核对（询问对象、QNAME、QTYPE）。
2. `TestTwoNamesShareParentPrivacy`：**题面指定的隐私验证**。`www` 与 `api` 两个末端不同、
   共享父区的名称；断言所有祖先区见不到任一主机标签，也见不到真实 `A` 类型，且第二次解析
   因缓存命中只产生一次末端查询。
3. `TestEmptyNonTerminalContinues`：空节点（无委派）路径，同区继续向下，且不为空节点创建切点。
4. `TestCacheReuse`：第二次解析复用可信切点，跳过全部祖先查询。
5. `TestCutExpiryFallsBackToNearestAncestor`：用可控时钟令特定切点过期，验证退回最近可信
   祖先、驱逐过期子树，以及全部过期后从根重建整条链。
6. `TestCNAMERestartsFromAvailableDelegation`：`com` 树内权威区返回指向 `net` 树的别名，
   新名称从可用委派重新最小化解析；目标树父区同样只看到单标签 `NS` 探测。
7. `TestCNAMELoopAndLimit`：别名环被检测并返回 `ErrCNAMELoop`。
8. `TestNXDOMAINAndApex`：最小化下降后权威区返回 `NXDOMAIN`；以及对区顶点本身的查询
   （不产生任何下降 `NS` 探测）。
9. `TestNoData`：名称存在但无请求类型时返回 `ErrNoData`，末端查询仍只发给权威区。
10. `TestInterleavedConcurrentResolutions`：多个不同叶名并发交错解析；断言每个委派切点
    只被学习一次、缓存切点数量正确、祖先区见不到任何叶标签。该用例已用 `-race -count=100`
    重复压测通过。
11. `TestMisconfiguredAuthoritySurfaced`：缺少预置应答时显式报错而非静默吞掉。
12. `TestNameBasics`：域名代数（后缀、父名、相对标签、根、大小写折叠、非法空标签）。

## 设计说明与边界

- **确定性并发模型**：这是无 I/O 的本地模拟器，`Resolve` 用一把解析临界区锁串行化下降过程，
  从而在交错并发下给出“每个切点最多学习一次”的强保证；缓存命中的后续解析仍只发各自的末端查询。
- **切点 TTL 的归属**：切点 TTL 由**委派方**区决定（`Zone.DelegTTL`，缺省回落到树的
  `defaultTTL`），而不是被委派的子区。例如 `host.example.com.` 切点的 TTL 设在 `example` 上。
- **空节点语义**：因为委派树是显式输入，标签是否构成委派可直接判断；空节点不产生查询也不
  产生切点，权威区最终只收到一次“全名 + 真实类型”。
- 所有“应答”均为预置合成数据；未配置的问题返回 `ErrMisconfiguredAuthority`，避免给出伪造结果。

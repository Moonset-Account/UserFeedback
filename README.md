# bpred — 两级全局历史分支预测回放器

面向 CPU 性能实验的两级分支预测器与回放器。第一级是全局历史寄存器
(GHR)，记录最近若干次分支结果；第二级是模式历史表 (PHT)，由 2 位饱和
计数器组成。每次取指用「分支地址 XOR 当前 GHR」选出唯一计数器，立即把
预测结果移入投机历史。解析结果允许乱序返回，但计数器只在分支按程序顺序
提交时更新，且更新使用**取指时**捕获的索引。误判时撤销该分支之后的整段
投机历史、保留该分支的真实结果作为历史末位；已作废分支的迟到回执被识别
并丢弃。

## 公开 API

预测器（`predictor.go`）：

- `New(Config) (*Predictor, error)` — `Config{HistoryBits, TableBits}`；
  历史宽度 1..63，表宽度 1..20（即 2..2^20 个计数器），所有计数器初值为
  弱 taken(2)。非法配置返回错误。
- `(*Predictor) Fetch(addr uint64) Prediction` — 取指并给出预测，记录
  `Seq/Address/Index/GHR/CounterBefore/PredictedTaken`，并把预测移入 GHR。
- `(*Predictor) Resolve(seq int, taken bool) Receipt` — 交付真实结果，
  允许乱序；返回 `accepted|late-invalidated|duplicate|unknown`。解析本身
  不改计数器与历史。
- `(*Predictor) Commit(seq int) CommitResult` — 按程序序提交；仅最老未提交
  分支可提交。返回 `correct|misprediction|ignored-invalidated|duplicate|
  out-of-order|unresolved|unknown`，误判时含 `Index/CounterAfter/Squashed`。
- 观测：`GHR()`、`CounterAt(i)`、`Table()`、`PredictionAt(seq)`、
  `Stats()`、`HistoryLog()`、`Index(addr, ghr)`。

回放器（`replay.go`）：

- `Replay(Config, []Event) (*ReplayOutcome, error)` — 事件类型
  `FetchEvent(addr)`、`ResolveEvent(seq, taken)`、`CommitEvent(seq)`。
  `ReplayOutcome` 输出每次预测的依据（`Predictions`）、回执处理
  （`Receipts`）、提交结果（`Commits`）以及已提交误判数
  （`CommittedMispredictions` / `Stats.CommittedMispredictions`）。

## 运行方法

```sh
go test ./...
go test ./... -run TestNestedMispredictionAliasedCounter -v
```

## 验证范围（本地合成数据）

`predictor_test.go` 与 `replay_test.go` 覆盖：

1. 地址别名：`0x1000` 与 `0x1010` 在任意历史下映射到同一计数器。
2. 取指：索引由地址与当时 GHR 决定，预测立即移入投机历史。
3. 乱序解析：回执乱序到达被接受，但提交前计数器不变；重复回执识别为
   `duplicate` 而非迟到。
4. 提交顺序：年轻分支先提交被拒（`out-of-order`）；最老分支先提交，重复
   提交识别为 `duplicate`；提交先于解析被保留为 `unresolved`。
5. 计数器双向饱和。
6. 嵌套误判轨迹：两条别名地址、乱序回执、首次误判撤销后续投机历史并修复
   GHR，检查**恢复后第一次取指**的历史与索引、嵌套第二次误判，以及**流水
   排空后的整表状态**与统计（取指 5 / 提交 3 / 命中 1 / 已提交误判 2 /
   撤销 2 / 迟到回执 2）。
7. 已作废分支的迟到解析与迟到提交分别识别为 `late-invalidated` 与
   `ignored-invalidated`。
8. 事件回放端到端：乱序解析 + 乱序提交被拒 + 误判撤销 + 迟到回执，核对
   预测依据、回执状态与已提交误判计数；非法事件类型与非法配置返回错误。

实测结果：`go test ./...` 全部通过（见下图输出）。

```
$ go test ./...
ok  	bpred	0.359s
```

# playgate — 接收端双轨播放门控库

同一场加密通话包含**语音轨**（`voice`）与**手语视频轨**（`sign`）。管理方要求两轨在
约定的同一媒体时刻（切点）一起切换到新成员可解密的密钥代。本库实现接收端的播放门控：
输入已经验签的换代承诺、起播点、带密钥代的帧和各轨水位，决定每一帧能否放行给渲染器。

> 本库只做题面规定的**防御性门控判断**，不含任何利用、入侵、攻击或规避载荷。
> 全部测试仅使用本地合成输入，不接触真实账户、设备或外部系统，无网络访问、无外部依赖。

## 核心规则

1. **半开时间段**：每帧覆盖 `[Start, End)`。当且仅当 `Start < Cut < End` 时该帧跨越切点，
   无论处于何种状态都**整帧舍弃**（`DropSpansCut`）。`End == Cut` 不算跨越，`Start == Cut`
   的帧属于新代。
2. **承诺到齐前（pending）**：只放行切点以前的完整帧（`End <= Cut`）；切点及之后的帧
   （无论新旧代）一律暂存等待决定，因为此时仍可能取消切换。
3. **承诺到齐后（committed）**：两轨分别按各自媒体时间与水位独立放行；切点起必须是新代，
   切点前必须是旧代，代不符的帧拒绝（`DropWrongGeneration`）。
4. **取消窗口**：任一新代帧播放前可取消；取消后（canceled）新代帧永不播放，旧代帧照常
   连续播放。任一轨一旦放出第一帧新代，门控进入 **locked**，取消永久失效——即使一轨已经
   出声后才收到取消，另一轨仍按原承诺换代。
5. **控制消息重传幂等**：重复的承诺/取消返回 `ControlRedundant` 且不改变状态；已拒绝的
   旧帧不会因任何重传控制消息重现。帧重传（同 `Seq` 同区间）按 `DropDuplicate` 拒绝，
   水位之前的迟到帧按 `DropStale` 拒绝。
6. **水位门控**：每轨维护播放游标 `watermark`，只有 `Start == watermark` 的连续帧才放行，
   放行后水位推进到该帧的 `End`；出现缺口则等待缺失帧，缺帧不会阻塞其他轨。

## 状态机

```
                 两轨承诺到齐
 pending ───────────────────────► committed
    │                                │
    │ 任一新代帧播放前收到取消        │ 任一轨放出第一帧新代
    ▼                                ▼
 canceled ◄──────────────────────  locked
   （取消后新代帧清除，                （取消窗口永久关闭，
     旧代帧继续播放）                   另一轨仍按承诺换代）
```

- pending / committed 均可转入 canceled；locked 与 canceled 为终态。
- 首条承诺钉住换代计划（`SwitchID`、切点、新代），后续承诺必须与之一致，否则报
  `ErrConflict`。

## 公开 API

类型与构造：

| 符号 | 说明 |
| --- | --- |
| `TrackID`（常量 `TrackVoice`、`TrackSign`） | 轨标识 |
| `SwitchState`（`StatePending/Committed/Locked/Canceled`） | 门控状态 |
| `Frame{Track, Seq, Gen, Start, End}` | 带密钥代的帧，区间半开 |
| `SwitchPlan{SwitchID, Cut, NewGen}` | 约定的换代计划 |
| `Commitment{Track, Plan}` / `Cancel{SwitchID}` | 已验签控制消息 |
| `PushResult{Verdict, Reason}` / `PushVerdict` / `DropReason` | 入帧结果与舍弃原因 |
| `ControlResult`（`ControlApplied/Redundant`） | 控制消息处理结果 |
| `Stats` / `TrackStats` | 水位、队列长度、播放与丢弃计数快照 |
| `NewGate(tracks []TrackID, playbackStart time.Duration) (*Gate, error)` | 构造门控，设置统一初始水位 |

方法（全部 goroutine 安全，内部互斥）：

| 方法 | 说明 |
| --- | --- |
| `OnCommitment(Commitment) (ControlResult, error)` | 送入一条已验签承诺；两轨到齐转 committed |
| `OnCancel(Cancel) (ControlResult, error)` | 送入已验签取消；locked 后返回 redundant |
| `Push(Frame) (PushResult, error)` | 提交帧；普通拒绝经结果返回，畸形用法返回 error |
| `Drain(TrackID) ([]*Frame, error)` | 放行该轨当前所有可播帧并推进水位；首个新代帧触发 locked |
| `DrainAll() (map[TrackID][]*Frame, error)` | 各轨独立泵一次 |
| `SetWatermark(TrackID, time.Duration) error` | 外部推进水位（拒绝回退），并清除变陈旧的排队帧 |
| `Watermark / Queued / State / Plan / Stats` | 只读观测 |

哨兵错误：`ErrUnknownTrack`、`ErrBadGeneration`、`ErrBadCut`、`ErrNoTracks`、
`ErrBadInterval`、`ErrUnknownSwitch`、`ErrConflict`、`ErrWatermarkBackwards`。

时间统一用 `time.Duration` 表示相对媒体时间，零值即媒体时间原点。

## 运行方法

要求 Go 1.20.2（`go.mod` 声明 `go 1.20`，仅依赖标准库）：

```bash
go test ./...            # 全部功能测试
go test -race ./...      # 带竞态检测
go test -race -count=5   # 多轮重复，排除偶发
gofmt -l .               # 格式检查（无输出即合规）
```

## 验证范围

测试均为本地离线合成数据（`playgate_test.go` 17 个场景、`playgate_concurrent_test.go`
2 个并发场景），实测通过 `go test -race -count=10 ./...`：

**正常与边界**
- 无计划时从起播点正常连续播放并推进水位
- pending 只放切点前完整帧，切点后帧暂存
- 跨切点帧（`Start < Cut < End`）整帧舍弃；`End == Cut` 放行、`Start == Cut` 归新代
- 切点两端边界：`[90,100)` 旧代播放、`[100,110)` 新代播放并锁定
- 两轨独立按媒体时间放行，水位互不影响

**换代与代判定**
- committed/locked 下切点后旧代帧拒绝，重传同一帧再次拒绝、不会重现
- 切点前新代帧拒绝
- 取消在播放前生效：排队新代帧清除、旧代帧连续播放，取消后到达的新代帧拒绝
- pending 阶段取消：被暂存的切点后旧代帧恢复放行

**交错与不可逆性（题面关键约束）**
- 一轨放出新代帧后门控 locked，迟到取消返回 redundant，另一轨仍按承诺换代、旧代被拒
- 重传承诺/取消在 committed/locked/canceled 下均幂等，不复活任何已拒帧
- 水位缺口阻塞放行，缺帧补齐后积压按序排空；乱序到达正确处理
- 重复帧（同 Seq 同区间）拒绝、迟到帧按 stale 拒绝；外部水位推进与回退保护
- 控制消息校验：未知轨、新代为零、切点不晚于水位、未知 SwitchID、计划冲突、非法帧区间
- 端到端双轨交错：单轨承诺期播放 → 双承诺 → 跨切帧舍弃 → 手语轨先锁定 → 取消失效 →
  语音轨仍换代，并用 Stats 断言播放/丢弃计数
- 并发交错：8 组 worker 并发推送两轨帧、承诺、取消与排水，`-race` 下状态不变量成立；
  另含取消窗口临界顺序测试（取消先于/晚于首个新代放行）

## 未覆盖与如实说明

- 本库假设承诺与取消消息**已完成验签**，不实现签名验证本身。
- 不实现解密、抖动缓冲、网络收发与真实时钟；媒体时间由调用方以 `time.Duration` 喂入。
- `go vet` 在当前沙箱需额外授权未能运行；已通过 `go test`（含编译/类型检查）、
  `go test -race -count=5` 与 `gofmt -l` 的实测验证。

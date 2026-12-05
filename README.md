# heapreplayer — 可重放的堆回收器

用 Go 1.20 实现的确定性堆回收模拟器：输入对象图（允许循环引用）、根集合、
普通弱引用和一组终结回调动作，按固定次序逐轮重放回收过程，并输出每轮的
弱引用读值、回调顺序和释放列表。

## 公开 API

包名：`heapreplayer`（见 `collector.go`）

| 名称 | 说明 |
| --- | --- |
| `ObjectID` | 对象编号（`int`）。 |
| `ActionKind` | 动作类型：`ActionAddRoot`（加根）、`ActionRemoveEdge`（断边）、`ActionAddEdge`（建立强引用）。 |
| `Action` | 一条终结回调动作：`Kind` + `Obj`（加根目标）或 `From`/`To`（边端点）。 |
| `WeakRef` | 普通弱引用：`Name` + `Target`。 |
| `Input` | 输入：`Objects`、`Edges`（强引用邻接表）、`Roots`、`WeakRefs`、`Finalizers`（对象 → 动作序列）。 |
| `RoundReport` | 单轮结果：`Round`、`WeakValues`（按弱引用名，`nil` 表示已清空）、`CallbackOrder`、`Freed`。 |
| `Replay(in Input) []RoundReport` | 逐轮执行直到堆稳定（某轮既无回调也无释放），返回每轮报告；不修改入参。 |

## 回收语义（每轮）

1. 从根集合沿强边计算可达对象；
2. 读出所有弱引用：目标不可达（或已释放）的普通弱引用被清空，本轮读值为
   `nil`；清空是永久性的，之后各轮均为 `nil`；
3. 冻结本轮待执行名单：不可达且终结回调从未执行过的对象，按对象号升序；
4. 按该固定次序运行回调动作（动作内次序即切片次序）。回调期间，待回调
   对象及其强可达子图仍可访问，动作可以引用它们；引用已释放对象的动作
   被忽略（已释放内存不能复活）；
5. 回调结束后重新计算存活：不可达且回调已执行（或没有回调）的对象被释放；
   不可达但回调尚未执行的对象留到后续轮次。

复活的对象再次失去根时不会第二次运行回调（已终结对象直接释放）。
整个过程是确定性的：同一输入重放多次结果相同（有测试保证）。

## 运行方法

```sh
go test ./...        # 运行全部测试
go test ./... -v     # 查看每个用例
```

仅使用标准库，无第三方依赖，全部测试为本地合成数据。

## 验证范围

测试文件 `collector_test.go` 全部使用合成输入，已通过 `go test ./...`
实测（9 个用例全部 PASS，Go 1.20.2 darwin/arm64）：

- **循环引用 + 复活**：`TestCycleResurrectedByAddRoot` —— 不可达环 1↔2，
  回调加根复活整个环；指向环的弱引用在回调前已清空且永久保持 `nil`。
- **交错与“不二次回调”**：`TestDeferredFinalizerAndNoSecondCallback` ——
  F 的回调建立强引用复活自己并断开通往 H 的边；H 的回调下一轮再断开 F 的
  根，F 再次不可达时被直接释放，回调只运行一次（有跨轮计数断言）。
- **立即释放**：`TestUnreachableWithoutFinalizerFreedImmediately` —— 无回调
  对象当轮释放；回调不复活自身的对象在回调后同轮释放。
- **死对象防护**：`TestActionsOnDeadObjectsIgnored` —— 回调试图给已释放
  对象加根/连边，动作被忽略，对象不复活。
- **回调次序确定性**：`TestCallbackOrderSortedByObjectNumber` —— 待执行名单
  按对象号升序，与 map 迭代顺序无关。
- **边界**：`TestSelfLoopAndDuplicateEdges`（自环、重复边）、
  `TestEmptyAndStableInputs`（空堆、全根堆一轮即稳定）。
- **跨轮级联**：`TestChainOfDeferredFinalizers` —— 每个回调断开通往下一个
  待终结对象的根边，回调逐轮级联，次序固定。
- **可重放性**：`TestInputNotMutated` —— 入参不被修改，同一输入重放两次
  结果完全一致。

未覆盖/说明：`go vet` 因环境权限未获批准执行，未纳入验证；弱引用清空采用
永久性语义（与主流 GC 一致），题面未要求可恢复的弱引用。

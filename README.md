# younggc — 小型托管运行时的复制式年轻代回收

`younggc` 是一个可运行的 Go 1.20 库示例：在一个小型托管堆上实现**半空间复制式（Cheney）年轻代回收**，老年代按固定大小卡片管理，并维护精确的 old→young 写屏障记录。所有对象、根槽、指针写入和批量字段复制都由公开 API 驱动，回收结果（新地址、释放集合、读取过的老卡）以 `MinorStats` 返回，便于断言。

## 公开 API

```go
c, err := younggc.New(younggc.Config{
    SemispaceSize: 2048,   // 每个半空间的字节容量，0 取默认
    OldCapacity:   64 * 64,// 老年代初始字节容量，0 取默认
    CardSize:      64,     // 老卡固定粒度，0 取默认
    PromotionAge:  2,      // 存活 N 次小回收后晋升，>=1
})

// 对象与根
o, err  := c.Alloc(size, []int{...})  // 指针字段的字节偏移，需对齐、去重、落在对象内
o        = c.MustAlloc(size, offs)    // 测试用，出错 panic
slot    := c.NewRoot(o)               // 根槽，回收时自动跟随对象新地址

// 指针更新
err := c.SetRef(owner, offset, ref)          // 单字段写入
err := c.CopyFields(src, dst, srcOff, dstOff, length) // 一段（可重叠）字段复制，memmove 语义

// 回收与观测
st := c.Minor()   // 执行一次小回收
```

`Object` 提供 `Size()`、`Addr()`、`Gen()`、`Age()`、`Alive()`、`PointerOffsets()`、`RefAt(offset)`。`Collector` 提供 `NurseryUsed()`、`OldUsed()`、`CardCount()`、`CardSize()`、`CardOf(addr)`、`RememberedCount()`。

`MinorStats` 字段：

| 字段 | 含义 |
| --- | --- |
| `Moved map[*Object]uint64` | 每个存活的年轻对象 → 新地址（晋升对象给出老年代地址） |
| `Freed []*Object` | 本轮被回收的年轻对象，按分配顺序 |
| `Promoted []*Object` | 本轮晋升的对象 |
| `DirtyCards []int` | 本轮开始时脏、被当作根扫描的老卡号（升序） |
| `ReadCards []int` | 本轮实际读取过指针字段的老卡号，是 `DirtyCards` 的子集，用于证明未扫描整个老堆 |
| `NextDirtyCards []int` | 轮末仍为脏、下一轮需要重扫的卡（存有 old→young 引用） |
| `CleanCards int` | 本轮未被扫描的老卡数量 |
| `ScannedFields int` | 通过脏卡检查过的老年代指针字段数 |
| `NurseryUsedAfter uint64` | 翻转后新半空间的存活字节数 |
| `OldUsedAfter uint64` | 老年代已用字节数 |

错误：`ErrNurseryFull`（半空间不足，调用方应执行一次 `Minor` 后重试）、`Alloc` 与 `SetRef`/`CopyFields` 的参数错误。

## 设计要点

- **复制式回收**：根槽 + 脏卡作为初始集合，Cheney 扫描 to-space，只搬运可达对象；不可达年轻对象进入 `Freed`。同轮所有存活对象只搬一次，共享引用与环自然保持（句柄稳定，地址随搬运更新）。
- **晋升**：`age >= PromotionAge` 时直接进入老年代；若半空间放不下，退化为就地晋升（evacuation failure fallback）。
- **跨代引用**：老对象写入年轻引用时（`SetRef` 或 `CopyFields`），把字段所在卡标脏并加入 remembered set。**晋升对象若仍持有年轻引用，其字段按偏移逐卡索引并标脏**，因此下一次小回收能从脏卡找到它们，无需扫描整个老堆。
- **卡片与跨卡对象**：对象可跨越任意多张固定大小卡片；只有含指针字段的卡被索引，字段按 `offset` 而非对象下标定位，扫描某张卡只访问该卡内字段。
- **重叠复制**：`CopyFields` 先快照全部源值再写入，提供 memmove 语义，源/目标区间即使在同一对象内重叠也正确。

## 运行方法

```sh
go test ./...
```

（无外部依赖，`go.mod` 仅声明 `module younggc` / `go 1.20`。）

## 验证范围

测试文件：

- `collector_test.go` — 定向用例：
  - `Alloc` 参数校验（非正大小、越界/未对齐/重复偏移）、`ErrNurseryFull`；
  - 存活对象搬运、死亡对象按分配顺序进入 `Freed`；
  - 菱形共享引用只搬一次、双方句柄一致；
  - 可达环存活（两侧边保持）、不可达环整体释放；
  - 恰好在阈值 `PromotionAge` 晋升，之后不再移动；
  - **晋升对象→年轻对象的边在下一轮被脏卡发现**（核心跨代用例）；
  - 跨多卡片的大对象：只有被写入字段所在的卡变脏，其余卡保持 clean；
  - `CopyFields` 重叠复制、批量写老对象时正确置脏并可被下一轮找到、跳过非指针槽与负长度报错；
  - 根槽在多次回收后始终指向对象当前地址；
  - 大量老对象铺满堆后只触碰一个：断言 `ReadCards` 恰为 1、`ScannedFields` 约 1、`CleanCards` 接近 `CardCount`。
- `model_test.go` — 随机阴影模型（3 组配置 × 400 步，含分配/单写/批量复制/根变更/回收），每轮断言：
  - `Moved` 恰为回收前可达的年轻对象集合，`Freed` 恰为不可达年轻对象集合（老对象被视为根）；
  - 老对象地址不变、不死亡；存活对象地址互不重复；
  - 晋升阈值与代际一致；`ReadCards ⊆ DirtyCards`，`CleanCards = CardCount - |ReadCards|`；
  - 每一条 old→young 边在轮末所在卡都处于 `NextDirtyCards`，保证下一轮能找到。

**未覆盖/限制**：不模拟并发回收、不含真正的位图标记、老年代不做回收（无 major GC），也不提供指针压缩或真实内存读写；对象数据仅以句柄与显式偏移建模。

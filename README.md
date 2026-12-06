# tensorplan

Go 1.20 实现的原地视图到视图复制规划库。它把带形状、起点和带符号步长的
张量视图展开为逻辑行主序地址对，压缩“同址最后一次写入”的语义，然后生成由
以下三类标量操作组成的有序计划：

- `copy[from] -> [to]`：复制后备数组中的值，源地址不清空；
- `store[address] -> temp[slot]`：把物理地址中的当前值存入临时槽；
- `load temp[slot] -> [address]`：把临时槽中的值写回物理地址。

库只使用合成整数标号和本地离线测试，不访问网络、真实账户或外部系统。

## 运行

要求 Go 1.20+（开发环境使用 `go version go1.20.2 darwin/arm64`）。模块没有
第三方依赖：

```sh
go test ./... -count=1
```

只运行某个测试：

```sh
go test ./... -run TestComplexCycleBroadcastDuplicates -count=1 -v
```

检查格式：

```sh
gofmt -l *.go
```

上述 `gofmt -l` 在当前工作区无输出；`go test ./... -count=1` 通过。

## 公开 API

### 视图与地址枚举

```go
type View struct {
    Shape   []int // 各维逻辑长度；行主序中最后一维变化最快
    Offset  int   // 逻辑坐标全为 0 时的物理元素下标
    Strides []int // 每维带符号元素步长，长度与 Shape 相同
}

type Pair struct {
    Source      int // 源物理地址
    Destination int // 目标物理地址
}

func EnumeratePairs(source, destination View) ([]Pair, error)
```

`EnumeratePairs` 按逻辑行主序生成 `Pair`。负步长表示翻转，零步长表示广播/
重复地址；形状不同但可广播时按右侧对齐规则处理。`View.Bounds` 和
`View.AddressAt` 也可单独使用。

### 规划入口

```go
func PlanViewCopy(source, destination tensorplan.View, tempQuota int) (*Plan, error)

func PlanPairs(pairs []tensorplan.Pair, tempQuota int) (*Plan, error)
```

`tempQuota` 是允许同时使用的临时元素槽上限。规划器先最小化实际需要的槽数，
再最小化操作数；如果图论下界要求的槽数超过配额，返回可通过
`errors.Is(err, tensorplan.ErrTempQuota)` 识别的 `*QuotaError`。

返回的 `Plan` 包含：

```go
type Plan struct {
    Operations       []Operation
    Addresses        []int // 排序后的全部源/目标物理地址
    Quota            int
    RequiredSlots    int   // 本计划达到的最低槽数：0 或 1
    UsedSlots        []int // 实际使用的槽 ID；纯 Copy 计划为空
    ActiveWrites     int   // D：需要最终写入的不同目标地址数
    Cycles           int   // 非平凡地址环数量
    IsolatedCycles   int   // 没有外部广播读者直接携带环标签的环数 I
    CopyCount        int
    StoreCount       int
    LoadCount        int
    MoveCount        int   // len(Operations)
    MinimumMoveCount int   // D + I
    Optimal          bool
}
```

操作构造函数：

```go
tensorplan.CopyOp(from, to)
tensorplan.StoreTempOp(address, slot)
tensorplan.LoadTempOp(slot, address)
```

`AnalyzePairs(pairs)` 暴露最后写入归属、`F` 来源函数、反向孩子、环和优化
下界，便于外部检查规划依据。

### 离线验证器

```go
labels := tensorplan.DistinctLabels(plan.Addresses) // 每个物理地址一个互不相同的合成标号
simulator := tensorplan.NewSimulator(labels)
err := simulator.Run(plan.Operations)

report, err := tensorplan.VerifyPlan(pairs, plan, nil)
// report.OK == true 表示最终状态等价于“先读全部原始标号，再按行主序最后写入”。
```

`VerifyPlan` 始终用原始 `labels[source]` 计算每个行主序赋值的目标值，因此
不会把中间写入误当成“已读出的原值”。

## 示例

```go
package main

import (
    "fmt"

    "tensorplan"
)

func main() {
    source := tensorplan.View{Shape: []int{3}, Offset: 0, Strides: []int{1}}
    destination := tensorplan.View{Shape: []int{3}, Offset: 2, Strides: []int{-1}}

    pairs, err := tensorplan.EnumeratePairs(source, destination)
    if err != nil {
        panic(err)
    }

    plan, err := tensorplan.PlanPairs(pairs, 1)
    if err != nil {
        panic(err)
    }

    for _, op := range plan.Operations {
        fmt.Println(op.String())
    }

    report, err := tensorplan.VerifyPlan(pairs, plan, nil)
    if err != nil || !report.OK {
        panic("plan verification failed")
    }
    fmt.Printf("slots=%d moves=%d\n", plan.RequiredSlots, plan.MoveCount)
}
```

该翻转示例生成：

```text
store[0] -> temp[0]
copy[2] -> [0]
load temp[0] -> [2]
slots=1 moves=3
```

## 规划与优化依据

设行主序赋值流为 `(s_i, d_i)`。对每个目标地址 `d`，只保留最后一次写入的
源地址 `owner[d]`；这是题面“先读所有原值，再按行主序写回，同址最后写入
胜出”的精确压缩。定义来源函数：

- `F[d] = owner[d]`（`d` 是目标地址）；
- 未出现在目标集合中的地址 `a` 令 `F[a] = a`。

每个 `F[d] != d` 的目标地址都需要一次最终写入，记数量为 `D`。`F` 的功能图
由自环根、树和长度至少为 2 的地址环组成。

关键调度规则是：地址 `x` 的所有读出边必须在覆盖 `x` 的写入之前执行。树边
按孩子先于父节点的后序顺序发出；环无法仅靠直接 `Copy` 闭合时需要一个断点。

优化目标按题面字典序处理：

1. **最低临时槽数**
   - 没有非平凡环：不需要槽，全部用 `Copy` 按依赖顺序完成。
   - 存在环，但至少有一个活动树/广播地址在环外：可把必需的广播复制本身作为
     环标签的载体，或把树目标当作可复用的物理 scratch。此时可以输出
     `RequiredSlots=0` 的纯 `Copy` 计划。
   - 所有活动地址都属于封闭环（没有环外活动读者）：纯 `Copy` 无法解开循环
     覆盖，最低需要 1 个槽；多个环顺序执行并复用槽 0，因此槽数不随环数增长。

2. **最少搬运次数**
   - 有外部直接广播读者的环称为 assisted ring：该读者的必需最终写入会把环
     断点标签复制到环外，环的最后一条边从该读者地址路由，不增加额外操作。
   - 没有外部直接读者的环称为 isolated ring：每个这样的环至少需要一次额外
     逃逸/保存操作（一次 `StoreTemp` 或一次额外 `Copy` 到树 scratch）。记
     数量为 `I`，最优操作数为 `D + I`。
   - 对 14 个地址的边界，测试覆盖了一个含 10 个广播读者的四环（`D=14,I=0`，
     14 次 Copy、0 槽）和七个封闭交换环（`D=14,I=7`，1 个复用槽、21 次
     操作）。

库的图分解和上下界不依赖地址总数；题面要求的至多 14 个不同物理地址由测试
和独立穷举验证覆盖。规划器不会使用 `Addresses` 集合之外的无关后备单元；
可用存储只有这些视图地址和调用方提供的临时槽。

## 验证范围

`*_test.go` 使用互不相同的合成标号，覆盖：

- 行主序坐标、负步长翻转、转置步长排列、零步长广播和重复地址；
- 不相交视图的普通复制；
- 重叠翻转、转置交换形成的封闭地址环及槽位复用；
- 重复目标地址的最后写入语义；
- 5 地址“三环 + 广播读者 + 重复目标 + 早期冗余写入”交错场景，断言广播读
  发生在环地址被覆盖之前；
- 封闭交换环借用树目标做零槽 scratch；
- assisted ring 与 isolated ring 跨组件交错；
- 恰好 14 个不同地址的广播环零槽计划；
- 恰好 14 个地址组成七个封闭交换环的配额边界和计数；
- 300 个固定种子的随机功能图（`n <= 14`），逐一模拟并核对最终标号、槽数、
  环数和 `D+I` 操作下界；
- 对 `n=1..5` 的全部 `n^n` 个来源函数（共 3413 个小图）运行独立 BFS，
  BFS 枚举全部 `Copy/Store/Load` 状态转移，先求可达所需的最少槽数，再求
  最短操作序列；规划器的 `RequiredSlots` 与 `len(Operations)` 对全部用例
  与 BFS 最优结果一致；
- 非法视图秩、不可广播形状、负配额、空槽读取等防御性错误。

这些验证全部是本地合成功能测试；没有生成或执行攻击、利用或绕过载荷，也没有
访问真实设备、账户或外部服务。

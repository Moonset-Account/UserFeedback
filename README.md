# archivevalid

`archivevalid` 是一个纯 Go 标准库实现的归档页逻辑校验层。它把“按样本逐字存储”的旧布局和“按位平面存储”的新布局还原为同一条规范有效位流，再按调用方给定的固定位数切分逻辑校验段，并为每一段计算调用方指定的 CRC 余数。

模块无第三方依赖，使用 Go 1.20 语法和标准库；开发与实测工具链为 `go1.20.2 darwin/arm64`。

## 1. 逻辑模型

### 页元数据

每个 `Page` 携带：

```go
type Page struct {
    Version      uint32 // 调用方给定的版本号，随页保留并出现在报告语境中
    WordBits     int    // 字宽，支持 1..64
    ValidSamples int    // 有效样本数，允许为 0
    Layout       Layout // LayoutSampleWords 或 LayoutBitPlanes
    Data         []byte // 页体；允许包含尾部填充
}
```

两种布局都还原为同一条规范位流：

1. 按页在归档中的顺序连接；
2. 每页内按样本顺序；
3. 每个样本按 `WordBits-1 ... 0`，即高位在前。

### 两种物理布局

- `LayoutSampleWords`（旧控制器，样本主序）：每个样本按大端固定宽度字写入，字长为 `ceil(WordBits/8)` 字节。若字宽不是 8 的整数倍，未使用的高位填充位会被掩码忽略；有效样本区之后的额外字节视为尾填充。
- `LayoutBitPlanes`（新控制器，位平面）：按显著性平面从 `WordBits-1` 到 `0` 依次存储。每个平面包含 `ValidSamples` 个 bit，按样本顺序以 MSB-first 打包到 `ceil(ValidSamples/8)` 字节中。每个平面最后一个字节的未用低位、以及必需平面区之后的额外字节均视为填充。

因此，只要两个页的有效样本和字宽相同，即使物理布局、物理长度或填充模式不同，`EffectiveBits` 也完全相同，分段 CRC 组也完全相同。

### 固定位分段与 CRC

```go
type SegmentSpec struct {
    SegmentBits int
    CRC         CRCConfig
}

type CRCConfig struct {
    Width         int
    Poly          uint64 // 不含隐式 x^Width 项的宽度位多项式
    Init          uint64
    BitOrder      BitOrder // BitOrderMSBFirst 或 BitOrderLSBFirst
    ReflectOutput bool
    XorOut        uint64
}
```

- 分段边界位于全局逻辑位坐标：第 `j` 段为 `[j*SegmentBits, min((j+1)*SegmentBits, TotalBits))`。
- 最后一段可以短于 `SegmentBits`，结果中用 `Complete=false` 标记。
- 页边界不参与分段；一个逻辑段可以跨越任意多个页。
- `BitOrderMSBFirst` 使用普通高位在先 CRC 更新；`BitOrderLSBFirst` 使用反射式右移更新，并把调用方给出的常规形式多项式内部反射。
- `SegmentResult.Remainder` 是未做最终反射/异或的原始寄存器余数；`SegmentResult.Checksum` 是应用 `ReflectOutput` 和 `XorOut` 后的值。逻辑布局等价性比较使用同一配置下的整组结果。

## 2. 公开 API

### 归档与读取回执

```go
archive, err := av.NewArchive(av.SegmentSpec{
    SegmentBits: 13,
    CRC: av.CRCConfig{
        Width:    16,
        Poly:     0x1021,
        Init:     0xFFFF,
        BitOrder: av.BitOrderMSBFirst,
    },
})

id, err := archive.AddPage(page)                 // 自动分配非零 ID
err = archive.AddPageWithID(1, page)             // 使用调用方 ID
page, ok := archive.GetPage(1)
pages := archive.ListPages()
count := archive.PageCount()
totalBits, err := archive.TotalBits()

bits, receipt, err := archive.ReadRange(20, 30)  // 半开全局逻辑位区间
```

`ReadReceipt` 记录实际读取范围：

```go
type ReadReceipt struct {
    Operation string
    StartBit  int
    EndBit    int
    BitsRead  int
    PagesRead []uint64
    Reads     []PageRead
}

type PageRead struct {
    PageID         uint64
    Layout         Layout
    GlobalStartBit int // 在整卷规范位流中的位置
    GlobalEndBit   int
    LocalStartBit  int // 在该页规范位流中的位置
    LocalEndBit    int
    Bits           int
    ByteRanges     []ByteRange // 实际检查到的 Data 字节区间（已合并相邻偏移）
}
```

### 分段重算

```go
allSegments, err := archive.BuildSegments()
allSegments, receipt, err := archive.BuildSegmentsWithReceipt()

segment, receipt, err := archive.RecomputeSegment(1)

report, err := archive.RecomputePage(2)
// report.Segments 是所有与第 2 页逻辑区间相交的全局段；
// report.Receipt 记录为闭合这些跨页段而读取的相邻页范围。
```

`RecomputePage` 会一次性读取“所有相交段的并集”，然后切分并计算各段。它不会读取与这些段无关的页。若页边界恰好位于段内部，回执会同时包含提供该段剩余位的相邻页。

### 同长度原位替换

```go
report, err := archive.ReplacePageBytes(2, newData)
// len(newData) 必须等于旧页 len(Data)，否则返回 errors.Is(err, av.ErrLengthMismatch)

report, err := archive.ReplacePage(2, newPage)
// 同样要求 newPage.Data 与旧页 Data 等长；新页会先经过 Validate。
```

替换安装后，接口自动重算与该页相交的分段，并在 `ReplaceReport.Recomputed` 中返回新的 `[]SegmentResult` 和读取回执。测试验证：当分段与页边界对齐时，回执可以只包含被替换页；当段跨页时，回执只包含闭合受影响段所需的邻页。

### 无损布局转换

```go
conversion, err := archive.ConvertPage(2, av.LayoutBitPlanes)
// conversion.Equivalent == true
// conversion.Receipt.PagesRead == []uint64{2}
```

转换路径为：解码旧页有效样本 → 按目标布局重新编码 → 再次比较规范位流 → 替换归档中的页。转换只触碰指定页；因为有效位流不变，全局分段 CRC 组不变，不会触发整卷重读。物理填充不具有逻辑含义，因此转换结果的编码填充位归一化为零。

### 无状态编解码与分段函数

```go
page, err := av.EncodePage(version, wordBits, layout, samples)
samples, err := av.DecodeSamples(page)
bits, err := page.EffectiveBits()

converted, err := av.ConvertPageLayout(page, av.LayoutBitPlanes)
equivalent, err := av.PagesHaveSameEffectiveBits(a, b)

buffer, err := av.SamplesToBitBuffer(samples, wordBits)
segments, err := av.ComputeSegments(buffer, spec)
pageSegments, err := av.ComputePageSegments(page, spec)

packed := av.PackMSB(bitSequence)
unpacked := av.UnpackMSB(data, n)
```

错误均提供可 `errors.Is` 判定的哨兵值：`ErrInvalidPage`、`ErrInvalidConfig`、`ErrPageNotFound`、`ErrLengthMismatch`、`ErrRangeOutOfBounds`、`ErrDuplicatePageID`。

## 3. 快速示例

```go
package main

import (
    "fmt"

    av "archivevalid"
)

func main() {
    spec := av.SegmentSpec{
        SegmentBits: 13,
        CRC: av.CRCConfig{Width: 16, Poly: 0x1021, Init: 0xFFFF, BitOrder: av.BitOrderMSBFirst},
    }
    archive, _ := av.NewArchive(spec)

    oldPage, _ := av.EncodePage(1, 8, av.LayoutSampleWords, []uint64{1, 2, 3})
    id, _ := archive.AddPage(oldPage)

    segments, _ := archive.BuildSegments()
    converted, _ := archive.ConvertPage(id, av.LayoutBitPlanes)

    fmt.Println(len(segments), converted.Equivalent, converted.Receipt.PagesRead)
}
```

## 4. 运行方法

在当前工作区执行：

```bash
go test ./...
go test -count=1 -v ./...
go test -race ./...
go test -cover ./...
```

本实现没有任何第三方依赖，也不需要网络或凭据；所有测试数据均由固定种子的本地随机数和手工构造的合成样本生成。

## 5. 已验证范围

实际执行结果：

- `go test -count=1 -v ./...`：全部测试通过，`ok archivevalid`。
- `go test -count=1 -vet=all ./...`：通过。
- `go test -race ./...`：通过，未报告数据竞争。
- `go test -cover ./...`：通过，语句覆盖率约 `80%`（未覆盖分支主要是防御性错误路径和少量复制辅助路径）。

测试文件覆盖的题面场景包括：

1. **两种布局等价与往返**：字宽 `1,2,3,7,8,9,12,15,16,17,31,32,33,64`，有效样本数 `0,1,2,7,8,9,15,16,17,33`；使用固定种子合成数据，验证样本解码、规范位流、双向布局转换全部一致。
2. **同一 CRC 分段组**：12 位样本、非整除段长 `11/7/13`，覆盖 MSB-first 与 LSB-first、8 位与 16 位 CRC、不同多项式和初值；两种布局的 `[]SegmentResult` 使用 `reflect.DeepEqual` 比较。
3. **已知 CRC 向量**：CRC-8/SMBUS 对 `123456789` 得 `0xF4`；CRC-16/CCITT-FALSE 得 `0x29B1`；按 LSB 串行输入的 CRC-16/ARC 得 `0xBB3D`。
4. **填充不变性**：修改 12 位样本字中不属于有效字宽的高 nibble、修改位平面尾字节的低 5 个填充位，并追加随机尾字节；有效位流和全部分段余数不变。
5. **页界落在逻辑段内部**：两页有效长度分别为 24 和 16 bit，段长 13；段 `[13,26)` 跨越位于 bit 24 的页界。验证全卷分段、`RecomputeSegment`、`RecomputePage`、跨页 `ReadRange` 与精确字节回执。
6. **同长度原位替换**：4 个 8 样本/8 位页、段长 32 且与页界对齐；替换一页后只重算该页相交的段 2、3，回执只读取页 2；全量重建确认其他段不变；长度不同的替换返回 `ErrLengthMismatch`。
7. **布局转换不触发整卷重读**：转换回执的 `PagesRead` 仅包含目标页；转换为位平面后和转回样本布局后，全部分段结果与转换前 `DeepEqual`。带尾填充的 12 位样本页转换同样保持分段值不变。
8. **交错布局**：同一归档中交替放置 `LayoutSampleWords` 与 `LayoutBitPlanes`，共享全局段网格；全卷结果与手工拼接规范位流后计算的结果一致，逐页重算结果也与全局结果一致。
9. **边界与错误处理**：空归档、零有效样本页、任意位区间读取、越界段索引、非法字宽/样本数/布局/数据长度、超大计数整数溢出、非法 CRC 宽度/多项式/初值/位序、可选输出反射/XorOut、重复页 ID 等。

## 6. 语义边界

- 本包实现题面要求的本地逻辑编码、分段 CRC 与读取审计；CRC 用于校验/一致性比较，不提供密码学认证或抗恶意篡改保证。
- 仓库不读取凭据、不访问网络或真实归档系统，不包含攻击、利用或规避载荷。
- 布局字节序和平面顺序在本包中采用上文明确记录的规范约定；调用方通过 CRC 参数控制多项式、位序和初值。若未来需要兼容其他厂商的布局字节序，可在不改变 `SegmentSpec` 逻辑层的前提下扩展编解码选项。

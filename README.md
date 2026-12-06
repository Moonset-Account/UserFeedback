# bodysig — 邮件正文签名复核器

按题面要求实现的 Go 包（module `bodysig`，Go 1.20）：输入是保全的原始正文
字节块（可任意切分），按签名声明的正文模式做规范化，在可选签名字节上限下
计算 SHA-256 并与预期摘要比对，同时给出签名实际覆盖的原始字节区间。

所有验证只用本地合成数据，无网络、无外部依赖。

## 公开 API

```go
type Mode string
const (
    Strict  Mode = "strict"   // 仅收敛结尾连续空行
    Relaxed Mode = "relaxed"  // 额外折叠行内空格/TAB、删除行尾空白
)

type Span struct{ Start, End int }        // [Start, End)，拼接输入的绝对偏移
type ChunkSpan struct{ Chunk, Start, End int }
type Segment struct {
    Canon []byte   // 该段产生的规范化字节
    Source []Span  // 来源原始区间；合成段为 nil
    Folded bool    // 被折叠的空白串（Source 覆盖整个串的全部来源字节）
    Deleted bool   // 未产生规范字节的原始字节（行尾空白、被收敛的多余行尾）
    Synthesized bool // 无来源的规范化行尾（仅零字节正文的 strict 编码）
    SourceBytes int
}

type Request struct {
    Chunks [][]byte  // 保全的原始字节块，可为 0 块或含空块
    Mode   Mode
    Limit  *int      // 可选签名字节上限，nil 表示不限；作用于规范化结果
    Expected [32]byte
}
type Result struct {
    Mode Mode
    Canonical []byte
    Segments []Segment
    NormalizedLen int
    Covered []Span      // 实际参与哈希的原始字节区间（绝对偏移）
    CoveredBytes int    // min(NormalizedLen, Limit)
    Limit *int
    LimitExceeded bool
    ActualSHA256 [32]byte
    Match bool
}

func Verify(Request) (*Result, error)
func VerifyHex(chunks [][]byte, mode Mode, limit *int, expectedHex string) (*Result, error)
func Canonicalize(chunks [][]byte, mode Mode) (*Body, error)
func DecodeDigest(s string) ([32]byte, error)
func ChunkSpans(s Span, sizes []int) []ChunkSpan
func (r *Result) ActualHex() string
func (r *Result) CoveredSegments() []Segment  // 覆盖前缀对应的段视图
```

错误：`ErrUnknownMode`、`ErrNegativeLimit`、`ErrInvalidDigest`。

## 规范化语义

- 先把所有块拼成一串，因此任何切分（包括 CRLF 的 CR 与 LF 落在不同块）
  都与连续读入完全一致；结果与 `Covered` 都与块长无关。
- 正文内部字节原样保留，不转换行尾。
- **结尾连续空行**：正文最后一个“内容字节”之后最长的行尾串
  （CRLF、单独 CR 或单独 LF 的任意组合）收敛为恰好一个 `CRLF`；
  最后一个行尾保持其来源，其余行尾记为 `Deleted`。以内容结尾且无行尾的
  正文不添加行尾。
- **宽松模式**额外：行内两个非空格字符之间的连续 SP/TAB 折叠为一个空格；
  每行行尾的 SP/TAB 全部删除。被删成空白的行参与结尾空行收敛。
- **全空正文**（零字节、或只有行尾字节，或宽松模式下只有空白与行尾）：
  strict 编码为一个 `CRLF`（零字节时该行尾为合成段，无来源），
  relaxed 编码为空串。
- 不在行尾的单独 LF 保持为 LF（不做行尾统一）。
- 输入切片不会被修改。

## 覆盖区间语义

`Result.Covered` 是哈希实际覆盖的规范化前缀所对应的原始字节区间（已按升序
合并相邻/重叠区间）：

- 原样拷贝段按字节精确裁剪（规范化第 k 字节映射到来源第 k 字节）。
- 折叠段一旦其空格被覆盖，整段空白串的全部来源字节都报告为覆盖，
  满足“折叠的一串空白要能追到其全部来源”。
- 被收敛的行尾、被重写的单独 LF、合成行尾为原子段：覆盖其任一规范字节
 即报告其整个来源区间。
- `Deleted` 段不进入 `Covered`（没有规范字节被哈希）。

`Result.Segments` 给出完整映射：每个原始字节恰好属于一个段（
`TestEverySourceByteAccounted` 验证），包括被折叠与删除的字节。

## 运行

```sh
go test ./...
```

## 测试与验证范围

- `canonical_test.go`：规范化对照表（strict/relaxed 两模式），含结尾空行
  收敛、全空/零字节正文、混合行尾、行内与行尾空白、内部空行保留等边界。
- `mapping_test.go`：逐字节来源分区、折叠串完整来源、所有切分方式与连续读
  一致（含跨块 CRLF）、限长裁剪（折叠段、拷贝段、CRLF 中途）、零限长、
  `CoveredSegments` 视图。
- `verify_test.go`：匹配/不匹配、`VerifyHex`、摘要解析、负限长拒绝、
  限长作用于规范化结果（原始比限长更长仍可匹配）、限长截断、全空正文与限
  长、跨块验证一致性、`ChunkSpans`。
- `invariant_test.go`：随机合成正文（固定种子，覆盖 CR/LF/CRLF、空白串、
  内容），对每个切分点和每个限长验证规范化、摘要、覆盖区间与连续读一致。

以上均为本地合成数据的实测断言；`go test ./...` 通过。

// Package forensic 实现“录音机向前借位”场景下的取证摘录模块。
//
// 题面场景：法务调取一段录音中获准披露的样本区间；录音机把某一帧的
// 一部分编码位寄存到前一帧的空余区。本包在只使用本地合成/ seized 帧
// 原始字节的前提下，计算获准区间所依赖的全部原始位段、逐段来源、
// 字节共享掩码，并把“仅供内部复核的前件依赖”与“可直接外发的摘录”
// 严格分开；前件缺失/截断时精确标出受影响帧。
//
// 位布局约定（MSB 优先，与 README 一致）：
//
//   - 帧按输入顺序排列。帧 i 含 Samples[i] 个顺序样本，其原始镜像为
//     FrameSpec.Data（可缺省/nil，表示该帧原件缺失）。
//   - 每个样本占 PayloadBits 个连续逻辑位；全局样本 s 拥有逻辑位
//     [s*PayloadBits, (s+1)*PayloadBits)。
//   - 帧 i 的样本从累计样本 A_i 开始，其逻辑段为
//     [A_i*P, (A_i+Samples[i])*P)，记 Q_i = Samples[i]*P。
//   - 借位规则：对每个 i>=1，帧 i 逻辑段最前的 BorrowBits 位被寄存到
//     帧 i-1 空余区的起始处（即帧 i-1 载荷区之后的位）；帧 i 剩余的
//     后缀紧凑打包在帧 i 自身载荷区起始处。帧 0 无前件，恒等映射。
//   - 帧内位编号从字节最高位开始：帧位 p 位于字节 p/8，字节内掩码位
//     为 1 << (7 - p%8)。
package forensic

import "encoding/hex"

// Classification 表示原始位段的披露级别。
type Classification string

const (
	// ClassExportable：宿主帧与获准样本区间相交；段内字节已把无关位清零，
	// 仅含获准区间依赖的位，可作为外发原材料。
	ClassExportable Classification = "exportable"
	// ClassInternalOnly：宿主帧不与获准样本区间相交，但承载了重建获准
	// 样本所必需的借位前件。仅用于内部逐位复核，不得进入外发包。
	ClassInternalOnly Classification = "internal-only"
)

// Region 常量标识位段在帧内的区域。
const (
	RegionPayload     = "payload"      // 帧自身样本载荷区
	RegionSpareBorrow = "spare-borrow" // 前一帧空余区中的借位寄存
)

// FrameSpec 描述一个顺序帧及其 seize 到的原始字节。
type FrameSpec struct {
	// Label 为可选的人类可读帧名（如 "frame-0049"），仅用于报告。
	Label string
	// Samples 为本帧包含的顺序样本数，必须 > 0。
	Samples int
	// Data 为本帧原始镜像；nil 或长度不足表示原件缺失/截断。
	Data []byte
}

// Request 是摘录模块的完整输入，对应题面五项输入加原始帧字节。
type Request struct {
	// Frames 为顺序帧（含每帧采样数与原始字节）。
	Frames []FrameSpec
	// PayloadBits 为每个样本的载荷位数 P，必须 > 0。
	PayloadBits int
	// BorrowBits 为向前（寄存到前帧空余区）借用的位数 B，>= 0。
	BorrowBits int
	// LogicalLen 为逻辑数据总位数 L，用作完整性边界与复核基准。
	LogicalLen int
	// ApprovedStart 为获准披露的起始全局样本下标（含）。
	ApprovedStart int
	// ApprovedEnd 为获准披露的结束全局样本下标（不含，可为总样本数）。
	ApprovedEnd int
}

// SampleSpan 是半开样本区间 [Start, End)。
type SampleSpan struct {
	Start int `json:"start"`
	End   int `json:"end"`
}

// SourceRef 逐段记录一个原始位段在原件中的精确来源。
type SourceRef struct {
	// FrameIndex 为宿主帧在 Request.Frames 中的下标（0 起）。
	FrameIndex int `json:"frame_index"`
	// FrameLabel 为宿主帧标签（可能为空）。
	FrameLabel string `json:"frame_label"`
	// Region 为 RegionPayload 或 RegionSpareBorrow。
	Region string `json:"region"`
	// BitStart/BitLength 为帧镜像内的绝对位区间 [BitStart, BitStart+BitLength)。
	BitStart  int `json:"bit_start"`
	BitLength int `json:"bit_length"`
	// ByteStart/ByteEnd 为覆盖到的字节区间 [ByteStart, ByteEnd)。
	ByteStart int `json:"byte_start"`
	ByteEnd   int `json:"byte_end"`
	// LogicalStart/LogicalEnd 为该段服务的绝对逻辑位区间（半开）。
	LogicalStart int `json:"logical_start"`
	LogicalEnd   int `json:"logical_end"`
	// SampleStart/SampleEnd 为该段触及的全局样本区间（半开）。
	SampleStart int `json:"sample_start"`
	SampleEnd   int `json:"sample_end"`
}

// RawSegment 是从原件中切出的一个原始位段。
//
// Bytes 为覆盖字节的拷贝，凡不属于本段位区间的位均已清零；Mask 与
// Bytes 等长，置位处即本段真正依赖的位。逐位复核恒等式：
//
//	seg.Bytes[j] == original[ByteStart+j] & seg.Mask[j]
//	seg.Bytes[j] &^ seg.Mask[j] == 0
type RawSegment struct {
	// ID 为段编号，按逻辑顺序分配，如 "S001"。
	ID string `json:"id"`
	// Classification 为披露级别。
	Classification Classification `json:"classification"`
	// Source 为逐段来源。
	Source SourceRef `json:"source"`
	// Bytes 为掩码清零后的原始字节（长度 ByteEnd-ByteStart；JSON 按 base64 编码，
	// 人工交接请使用 DisclosureSegment.BytesHex）。
	Bytes []byte `json:"bytes_b64"`
	// Mask 为每字节的位掩码（JSON 按 base64；另有 MaskHex 十六进制注明）。
	Mask []byte `json:"mask_b64"`
	// MaskHex 为 Mask 的大写十六进制表示。
	MaskHex string `json:"mask_hex"`
	// MaskNote 为掩码的人类可读注明。
	MaskNote string `json:"mask_note"`
}

// MissingDependency 精确描述无法从原件解析的前件/原始位。
type MissingDependency struct {
	// Kind 为 "missing-frame"（帧数据为 nil/空）、"truncated-frame"
	// （字节长度不足）或 "out-of-range"。
	Kind string `json:"kind"`
	// HostFrame 为应承载这些位的帧下标。
	HostFrame int `json:"host_frame"`
	// HostLabel 为宿主帧标签。
	HostLabel string `json:"host_label"`
	// DependentFrame 为依赖该前件的逻辑帧下标；不适用时为 -1。
	DependentFrame int `json:"dependent_frame"`
	// DependentLabel 为依赖帧标签。
	DependentLabel string `json:"dependent_label"`
	// Region 为缺失位所在区域。
	Region string `json:"region"`
	// BitStart/BitLength 为帧镜像内缺失的位区间 [BitStart, BitStart+BitLength)。
	BitStart  int `json:"bit_start"`
	BitLength int `json:"bit_length"`
	// AvailableBits 为该运行中实际可解析的位数（缺失尾部时 >0）。
	AvailableBits int `json:"available_bits"`
	// AffectedSamples 为受影响的全局样本区间列表。
	AffectedSamples []SampleSpan `json:"affected_samples"`
	// Detail 为精确的文字说明。
	Detail string `json:"detail"`
}

// Issue 为非致命的元数据一致性观察。
type Issue struct {
	Code    string `json:"code"`
	Message string `json:"message"`
}

// BitBuffer 是 MSB 优先打包的位串（JSON 中 Bytes 按 base64 编码）。
type BitBuffer struct {
	Bytes  []byte `json:"bytes_b64"`
	BitLen int    `json:"bit_len"`
}

// Extraction 为 Extract 的完整结果。
type Extraction struct {
	// Approved 为输入的获准样本区间。
	Approved SampleSpan `json:"approved"`
	// LogicalRange 为获准区间对应的绝对逻辑位区间 [LB, RB)。
	LogicalRange [2]int `json:"logical_range"`
	// TouchedFrames 为与获准样本区间相交的帧下标（升序）。
	TouchedFrames []int `json:"touched_frames"`
	// Segments 为按逻辑顺序排列的全部原始位段（含内部前件）。
	Segments []RawSegment `json:"segments"`
	// ExportableSegments 为宿主帧属于 TouchedFrames 的段。
	ExportableSegments []RawSegment `json:"exportable_segments"`
	// InternalSegments 为宿主帧不属于 TouchedFrames 的内部复核依赖。
	InternalSegments []RawSegment `json:"internal_segments"`
	// Excerpt 为把全部可用段按逻辑位序重组出的获准逻辑摘录；
	// Complete=false 时其中缺失位为零，需结合 Missing 判读。
	Excerpt *BitBuffer `json:"excerpt"`
	// Missing 为无法解析的前件/位段，已精确到帧与位区间。
	Missing []MissingDependency `json:"missing"`
	// Issues 为非致命一致性问题。
	Issues []Issue `json:"issues"`
	// Complete 为 true 当且仅当获准区间依赖的全部原始位均已解析。
	Complete bool `json:"complete"`
}

// SegmentCheck 是单个段的逐位复核结果。
type SegmentCheck struct {
	SegmentID      string `json:"segment_id"`
	OK             bool   `json:"ok"`
	MaskConsistent bool   `json:"mask_consistent"`
	OriginalMatch  bool   `json:"original_match"`
	Reason         string `json:"reason,omitempty"`
}

// VerificationReport 为 Verify 的复核报告。
type VerificationReport struct {
	// Verified 为严格结论：所有段掩码/原件一致、重组位串与 Excerpt 一致、
	// 且没有缺失依赖。
	Verified bool `json:"verified"`
	// IntegrityOK 表示所有已解析段自身与原件逐位相符（即使存在缺失）。
	IntegrityOK bool `json:"integrity_ok"`
	// ReconstructOK 表示用原件 Source 位独立重组的位串与 Excerpt 逐位一致。
	ReconstructOK bool `json:"reconstruct_ok"`
	// LogicalMatch 表示 Excerpt 与调用方提供的期望逻辑位串一致（仅
	// VerifyAgainstLogical 时填充，其余为 false 且 LogicalCompared=false）。
	LogicalMatch    bool           `json:"logical_match"`
	LogicalCompared bool           `json:"logical_compared"`
	SegmentChecks   []SegmentCheck `json:"segment_checks"`
	Problems        []string       `json:"problems,omitempty"`
}

// DisclosureSegment 是可外发包中的段视图（字节/掩码为 hex 字符串，
// 便于 JSON 序列化与人工交接）。
type DisclosureSegment struct {
	ID             string         `json:"id"`
	Classification Classification `json:"classification"`
	Source         SourceRef      `json:"source"`
	BytesHex       string         `json:"bytes_hex"`
	MaskHex        string         `json:"mask_hex"`
	MaskNote       string         `json:"mask_note"`
}

// DisclosurePackage 是“能直接外发的摘录”的自描述包：只含获准逻辑摘录
// 与宿主帧落在批准范围内的掩码段；InternalOnly 前件绝不进入此包。
type DisclosurePackage struct {
	Module       string              `json:"module"`
	Approved     SampleSpan          `json:"approved_samples"`
	LogicalRange [2]int              `json:"logical_bits"`
	ExcerptHex   string              `json:"excerpt_hex"`
	ExcerptBits  int                 `json:"excerpt_bits"`
	Segments     []DisclosureSegment `json:"segments"`
	ExportRule   string              `json:"export_rule"`
	ExcludedNote string              `json:"excluded_note"`
}

// hexEncode 供本包内部统一编码。
func hexEncode(b []byte) string { return hex.EncodeToString(b) }

package forensic

import (
	"encoding/hex"
	"fmt"
	"strings"
)

// Extract 按 Request 计算获准样本区间依赖的原始位段与逐段来源，
// 完成字节共享掩码清零、披露分级、缺失前件标注与逻辑摘录重组。
//
// 结构性输入非法时返回 error；证据缺失/截断不返回 error，而在
// Extraction.Missing 中精确报告并将 Complete 置为 false。
func Extract(req Request) (*Extraction, error) {
	l, err := buildLayout(req)
	if err != nil {
		return nil, err
	}
	lb := req.ApprovedStart * l.p
	rb := req.ApprovedEnd * l.p
	touched := l.touchedFrames(req.ApprovedStart, req.ApprovedEnd)
	touchedSet := make(map[int]bool, len(touched))
	for _, f := range touched {
		touchedSet[f] = true
	}

	ex := &Extraction{
		Approved:      SampleSpan{Start: req.ApprovedStart, End: req.ApprovedEnd},
		LogicalRange:  [2]int{lb, rb},
		TouchedFrames: touched,
		Complete:      true,
	}

	// 元数据一致性观察：声明逻辑长度与样本派生容量不一致。
	if req.LogicalLen != l.totalLogical {
		ex.Issues = append(ex.Issues, Issue{
			Code: "logical-length-mismatch",
			Message: fmt.Sprintf(
				"LogicalLen=%d 与采样派生逻辑长度 totalSamples*PayloadBits=%d 不一致；"+
					"映射以样本时间轴为准，LogicalLen 作为边界基准",
				req.LogicalLen, l.totalLogical),
		})
	}
	if l.n == 1 && l.b > 0 {
		ex.Issues = append(ex.Issues, Issue{
			Code:    "borrow-ignored-single-frame",
			Message: fmt.Sprintf("仅 1 个帧，没有前帧可寄存 BorrowBits=%d，借位规则不生效，按恒等映射处理", l.b),
		})
	}

	runs := l.plan(lb, rb)
	segSeq := 0
	for _, run := range runs {
		segSeq++
		segID := fmt.Sprintf("S%03d", segSeq)
		host := req.Frames[run.hostFrame]
		imgBits := 8 * len(host.Data)

		// 对照原件可用性切分运行：完整 / 部分截断 / 完全缺失。
		availLo := run.physLo
		availHi := run.physHi
		if run.physLo >= imgBits {
			// 整个运行不可用：物理与逻辑区间均为整段。
			ex.Complete = false
			ex.Missing = append(ex.Missing, l.newMissing(run,
				run.physLo, run.physHi, run.logicalLo, run.logicalHi, 0, host, req.Frames))
			continue
		}
		if run.physHi > imgBits {
			// 尾部截断：可解析前缀成段，缺失尾部入 Missing。
			availHi = imgBits
			availLen := imgBits - run.physLo
			missPhysLo := imgBits
			missLogLo := run.logicalLo + availLen
			ex.Complete = false
			ex.Missing = append(ex.Missing, l.newMissing(run,
				missPhysLo, run.physHi, missLogLo, run.logicalHi, availLen, host, req.Frames))
		}

		// 可解析子运行对应的逻辑区间（顺序保持，长度与物理子运行一致）。
		subLen := availHi - availLo
		subLogHi := run.logicalLo + subLen
		seg, err := buildSegment(segID, req, l, run, availLo, availHi, run.logicalLo, subLogHi, touchedSet)
		if err != nil {
			return nil, err
		}
		ex.Segments = append(ex.Segments, seg)
		if seg.Classification == ClassExportable {
			ex.ExportableSegments = append(ex.ExportableSegments, seg)
		} else {
			ex.InternalSegments = append(ex.InternalSegments, seg)
		}
	}

	// 按逻辑位序把全部已解析段重组为获准摘录；缺失位保持零。
	ex.Excerpt = assembleExcerpt(ex.Segments, lb, rb)
	return ex, nil
}

// buildSegment 依据物理子运行与原件字节构造掩码段。
func buildSegment(
	segID string,
	req Request,
	l *layout,
	run planRun,
	physLo, physHi, logLo, logHi int,
	touchedSet map[int]bool,
) (RawSegment, error) {
	hostFrame := req.Frames[run.hostFrame]
	b0 := physLo / 8
	b1 := (physHi - 1) / 8 // 覆盖的最后一个字节
	nBytes := b1 - b0 + 1
	if b1 >= len(hostFrame.Data) {
		return RawSegment{}, fmt.Errorf("forensic: 内部错误：段 %s 字节越界", segID)
	}
	raw := hostFrame.Data
	bytesOut := make([]byte, nBytes)
	mask := make([]byte, nBytes)
	for j := 0; j < nBytes; j++ {
		bytePos := b0 + j
		m := byte(0)
		pLo := maxInt(physLo, bytePos*8)
		pHi := minInt(physHi, bytePos*8+8)
		for p := pLo; p < pHi; p++ {
			m |= 1 << (7 - uint(p%8))
		}
		mask[j] = m
		// 共享同一字节时把无关位清零，仅保留本运行依赖的位。
		bytesOut[j] = raw[bytePos] & m
	}
	span := l.sampleSpanOfLogical(logLo, logHi)
	class := ClassExportable
	if !touchedSet[run.hostFrame] {
		class = ClassInternalOnly
	}
	note := buildMaskNote(run.hostFrame, hostFrame.Label, b0, b1, physLo, physHi, mask)
	return RawSegment{
		ID:             segID,
		Classification: class,
		Source: SourceRef{
			FrameIndex:   run.hostFrame,
			FrameLabel:   hostFrame.Label,
			Region:       run.region,
			BitStart:     physLo,
			BitLength:    physHi - physLo,
			ByteStart:    b0,
			ByteEnd:      b1 + 1,
			LogicalStart: logLo,
			LogicalEnd:   logHi,
			SampleStart:  span.Start,
			SampleEnd:    span.End,
		},
		Bytes:    bytesOut,
		Mask:     mask,
		MaskHex:  strings.ToUpper(hex.EncodeToString(mask)),
		MaskNote: note,
	}, nil
}

// buildMaskNote 生成掩码的人类可读注明。
func buildMaskNote(frame int, label string, b0, b1, pLo, pHi int, mask []byte) string {
	name := fmt.Sprintf("frame %d", frame)
	if label != "" {
		name = fmt.Sprintf("frame %d(%s)", frame, label)
	}
	parts := make([]string, 0, len(mask))
	for j, m := range mask {
		parts = append(parts, fmt.Sprintf("byte %d=0x%02X", b0+j, m))
	}
	return fmt.Sprintf("%s 物理位区间 [%d,%d) 跨字节 [%d,%d)；掩码 %s（MSB 优先，置位为依赖位），"+
		"同字节无关位已清零，逐位复核等式 bytes[j]==original[%d+j]&mask[j]",
		name, pLo, pHi, b0, b1+1, strings.Join(parts, " "), b0)
}

// newMissing 构造精确的缺失依赖报告。物理缺失区间与逻辑缺失区间分别
// 给出；受影响样本区间由逻辑缺失区间换算，避免把帧内物理偏移误当逻辑位。
func (l *layout) newMissing(run planRun, missPhysLo, missPhysHi, missLogLo, missLogHi, availableBits int, host FrameSpec, frames []FrameSpec) MissingDependency {
	kind := "missing-frame"
	if len(host.Data) > 0 {
		kind = "truncated-frame"
	}
	hostLabel := host.Label
	depLabel := ""
	if run.depFrame >= 0 && run.depFrame < len(frames) {
		depLabel = frames[run.depFrame].Label
	}
	span := l.sampleSpanOfLogical(run.logicalLo, run.logicalHi)
	missSpan := l.sampleSpanOfLogical(missLogLo, missLogHi)
	var detail string
	if kind == "truncated-frame" {
		detail = fmt.Sprintf("宿主帧 %d%s 原始镜像仅 %d 字节（%d 位），%s 运行需要物理位 [%d,%d)；"+
			"已解析 %d 位，物理缺失 [%d,%d)（%d 位），对应逻辑位 [%d,%d)。受影响逻辑帧 %d%s，缺失波及样本 [%d,%d)，整段依赖样本 [%d,%d)",
			run.hostFrame, labelOrEmpty(hostLabel), len(host.Data), 8*len(host.Data),
			run.region, run.physLo, run.physHi, availableBits,
			missPhysLo, missPhysHi, missPhysHi-missPhysLo, missLogLo, missLogHi,
			run.depFrame, labelOrEmpty(depLabel), missSpan.Start, missSpan.End,
			span.Start, span.End)
	} else {
		detail = fmt.Sprintf("宿主帧 %d%s 原始帧缺失（Data 为空），%s 需要物理位 [%d,%d)（%d 位）；"+
			"该前件服务逻辑帧 %d%s 的逻辑位 [%d,%d)，受影响样本区间 [%d,%d)",
			run.hostFrame, labelOrEmpty(hostLabel), run.region,
			run.physLo, run.physHi, run.physHi-run.physLo,
			run.depFrame, labelOrEmpty(depLabel), run.logicalLo, run.logicalHi,
			span.Start, span.End)
	}
	return MissingDependency{
		Kind:            kind,
		HostFrame:       run.hostFrame,
		HostLabel:       hostLabel,
		DependentFrame:  run.depFrame,
		DependentLabel:  depLabel,
		Region:          run.region,
		BitStart:        missPhysLo,
		BitLength:       missPhysHi - missPhysLo,
		AvailableBits:   availableBits,
		AffectedSamples: []SampleSpan{missSpan},
		Detail:          detail,
	}
}

func labelOrEmpty(label string) string {
	if label == "" {
		return ""
	}
	return "(" + label + ")"
}

// assembleExcerpt 把段内已清零的掩码位按逻辑位置放入紧凑位串。
func assembleExcerpt(segments []RawSegment, lb, rb int) *BitBuffer {
	w := rb - lb
	out := make([]byte, (w+7)/8)
	for _, seg := range segments {
		src := seg.Source
		byteBase := src.ByteStart
		for k := 0; k < src.BitLength; k++ {
			p := src.BitStart + k // 段内物理位按序对应逻辑位按序
			byteIdx := p / 8
			inByte := p % 8
			bitVal := (seg.Bytes[byteIdx-byteBase] >> (7 - uint(inByte))) & 1
			logOff := src.LogicalStart - lb + k
			if logOff < 0 || logOff >= w {
				continue
			}
			if bitVal == 1 {
				out[logOff/8] |= 1 << (7 - uint(logOff%8))
			}
		}
	}
	return &BitBuffer{Bytes: out, BitLen: w}
}

// DisclosurePackage 生成可直接外发的自描述包：仅含获准逻辑摘录与
// 宿主帧落在批准范围（TouchedFrames）内的掩码段；InternalOnly 依赖排除。
func (ex *Extraction) DisclosurePackage() DisclosurePackage {
	pkg := DisclosurePackage{
		Module:       "forensic-excerpt",
		Approved:     ex.Approved,
		LogicalRange: ex.LogicalRange,
		ExcerptHex:   strings.ToUpper(hex.EncodeToString(ex.Excerpt.Bytes)),
		ExcerptBits:  ex.Excerpt.BitLen,
		ExportRule: "仅包含获准样本区间对应的重组逻辑位，以及宿主帧与批准区间相交的掩码原始段；" +
			"所有段均按 Mask 清除同字节无关位",
		ExcludedNote: "宿主帧不与批准区间相交的借位前件（internal-only 依赖）已从本包排除，" +
			"仅保留在内部复核结果 Extraction.InternalSegments / Missing 中",
	}
	for _, seg := range ex.ExportableSegments {
		pkg.Segments = append(pkg.Segments, DisclosureSegment{
			ID:             seg.ID,
			Classification: seg.Classification,
			Source:         seg.Source,
			BytesHex:       strings.ToUpper(hex.EncodeToString(seg.Bytes)),
			MaskHex:        seg.MaskHex,
			MaskNote:       seg.MaskNote,
		})
	}
	if pkg.Segments == nil {
		pkg.Segments = []DisclosureSegment{}
	}
	return pkg
}

// BitEquals 以位为单位比较 BitBuffer 与紧凑打包的期望位串。
// want 为 MSB 优先打包，wantLen 为有效位数（末尾字节多余位忽略）。
func BitEquals(b *BitBuffer, want []byte, wantLen int) bool {
	if b == nil || b.BitLen != wantLen {
		return false
	}
	if len(want) < (wantLen+7)/8 {
		return false
	}
	for i := 0; i < wantLen; i++ {
		got := (b.Bytes[i/8] >> (7 - uint(i%8))) & 1
		exp := (want[i/8] >> (7 - uint(i%8))) & 1
		if got != exp {
			return false
		}
	}
	return true
}

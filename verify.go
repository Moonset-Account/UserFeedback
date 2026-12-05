package forensic

import (
	"bytes"
	"fmt"
)

// Verify 依据 Request 中的原始帧对 Extraction 做逐位复核：
//
//  1. 每段掩码必须能由 Source 位区间重算得到；
//  2. 段内清零字节必须满足 seg.Bytes[j] == original[ByteStart+j]&Mask[j]，
//     且 seg.Bytes 不含掩码外置位；
//  3. 直接从原件 Source 位独立重组获准位串，必须与 ex.Excerpt 逐位一致；
//  4. ex.Complete 为真（无缺失前件）时 Verified 才为严格 true。
//
// 该函数不依赖 Extract 的组装结果，复核路径独立读取原件。
func Verify(req Request, ex *Extraction) *VerificationReport {
	rep := &VerificationReport{}
	if ex == nil {
		rep.Problems = append(rep.Problems, "Extraction 为 nil")
		return rep
	}
	rep.IntegrityOK = true
	rep.ReconstructOK = true

	for _, seg := range ex.Segments {
		check := SegmentCheck{SegmentID: seg.ID}
		hostIdx := seg.Source.FrameIndex
		if hostIdx < 0 || hostIdx >= len(req.Frames) {
			check.OK = false
			check.Reason = fmt.Sprintf("宿主帧下标 %d 超出 Request.Frames", hostIdx)
			rep.SegmentChecks = append(rep.SegmentChecks, check)
			rep.IntegrityOK = false
			rep.Problems = append(rep.Problems, seg.ID+": "+check.Reason)
			continue
		}
		orig := req.Frames[hostIdx].Data
		src := seg.Source

		// 重算期望掩码。
		wantMask := recomputeMask(src.BitStart, src.BitLength, src.ByteStart, src.ByteEnd)
		check.MaskConsistent = bytes.Equal(wantMask, seg.Mask)
		if !check.MaskConsistent {
			rep.IntegrityOK = false
			rep.Problems = append(rep.Problems, fmt.Sprintf(
				"%s: 掩码与 Source 位区间不符 want=%X got=%X", seg.ID, wantMask, seg.Mask))
		}

		// 逐字节复核原件恒等式与清零性质。
		match := true
		if src.ByteEnd > len(orig) {
			match = false
			check.Reason = fmt.Sprintf("原件长度 %d 字节，不足以覆盖 ByteEnd=%d", len(orig), src.ByteEnd)
		} else if len(seg.Bytes) != len(seg.Mask) || len(seg.Bytes) != src.ByteEnd-src.ByteStart {
			match = false
			check.Reason = "段 Bytes/Mask 长度与 Source 字节区间不一致"
		} else {
			for j := 0; j < len(seg.Bytes); j++ {
				ob := orig[src.ByteStart+j]
				m := seg.Mask[j]
				if seg.Bytes[j] != ob&m {
					match = false
					check.Reason = fmt.Sprintf("byte %d: seg=0x%02X original=0x%02X mask=0x%02X，复核等式不成立",
						src.ByteStart+j, seg.Bytes[j], ob, m)
					break
				}
				if seg.Bytes[j]&^m != 0 {
					match = false
					check.Reason = fmt.Sprintf("byte %d: 清零不彻底，掩码外仍有置位 0x%02X",
						src.ByteStart+j, seg.Bytes[j]&^m)
					break
				}
			}
		}
		check.OriginalMatch = match
		check.OK = check.MaskConsistent && match
		if !check.OK {
			rep.IntegrityOK = false
			if check.Reason == "" {
				check.Reason = "掩码或原件比对失败"
			}
			rep.Problems = append(rep.Problems, seg.ID+": "+check.Reason)
		}
		rep.SegmentChecks = append(rep.SegmentChecks, check)
	}

	// 独立重组：直接从原件按各段 Source 取位，不使用 seg.Bytes。
	rebuilt := rebuildFromOriginals(req, ex)
	if ex.Excerpt == nil {
		rep.ReconstructOK = false
		rep.Problems = append(rep.Problems, "Excerpt 为 nil")
	} else if !bitBuffersEqual(rebuilt, ex.Excerpt) {
		rep.ReconstructOK = false
		rep.Problems = append(rep.Problems,
			fmt.Sprintf("独立重组位串与 Excerpt 不一致：rebuiltLen=%d excerptLen=%d",
				rebuilt.BitLen, ex.Excerpt.BitLen))
	}

	rep.Verified = rep.IntegrityOK && rep.ReconstructOK && ex.Complete && len(ex.Missing) == 0
	if !ex.Complete || len(ex.Missing) > 0 {
		rep.Problems = append(rep.Problems, fmt.Sprintf(
			"存在 %d 项缺失/截断前件，严格结论 Verified=false（已解析段本身仍可逐位复核）", len(ex.Missing)))
	}
	return rep
}

// VerifyAgainstLogical 在 Verify 基础上把 Excerpt 与调用方持有的
// 独立期望逻辑位串（如合成编码器的原始逻辑流窗口）逐位比较。
func VerifyAgainstLogical(req Request, ex *Extraction, want []byte, wantLen int) *VerificationReport {
	rep := Verify(req, ex)
	rep.LogicalCompared = true
	if ex.Excerpt != nil && BitEquals(ex.Excerpt, want, wantLen) {
		rep.LogicalMatch = true
	} else {
		rep.LogicalMatch = false
		rep.Verified = false
		rep.Problems = append(rep.Problems, "Excerpt 与期望逻辑位串逐位不一致")
	}
	return rep
}

// recomputeMask 按位区间 [bitStart, bitStart+bitLength) 重算每字节掩码，
// 字节范围以 [byteStart,byteEnd) 为准（与段输出等长）。
func recomputeMask(bitStart, bitLength, byteStart, byteEnd int) []byte {
	mask := make([]byte, byteEnd-byteStart)
	pHi := bitStart + bitLength
	for p := bitStart; p < pHi; p++ {
		j := p/8 - byteStart
		if j >= 0 && j < len(mask) {
			mask[j] |= 1 << (7 - uint(p%8))
		}
	}
	return mask
}

// rebuildFromOriginals 绕过段内已清零字节，直接从原件按 Source 位重组。
func rebuildFromOriginals(req Request, ex *Extraction) *BitBuffer {
	lb, rb := ex.LogicalRange[0], ex.LogicalRange[1]
	w := rb - lb
	out := &BitBuffer{Bytes: make([]byte, (w+7)/8), BitLen: w}
	for _, seg := range ex.Segments {
		src := seg.Source
		orig := req.Frames[src.FrameIndex].Data
		for k := 0; k < src.BitLength; k++ {
			p := src.BitStart + k
			byteIdx := p / 8
			if byteIdx >= len(orig) {
				continue // 缺失位：保持零，与 Excerpt 的空洞语义一致
			}
			bitVal := (orig[byteIdx] >> (7 - uint(p%8))) & 1
			logOff := src.LogicalStart - lb + k
			if logOff < 0 || logOff >= w {
				continue
			}
			if bitVal == 1 {
				out.Bytes[logOff/8] |= 1 << (7 - uint(logOff%8))
			}
		}
	}
	return out
}

func bitBuffersEqual(a, b *BitBuffer) bool {
	if a == nil || b == nil || a.BitLen != b.BitLen {
		return false
	}
	n := (a.BitLen + 7) / 8
	if len(a.Bytes) < n || len(b.Bytes) < n {
		return false
	}
	return bytes.Equal(a.Bytes[:n], b.Bytes[:n])
}

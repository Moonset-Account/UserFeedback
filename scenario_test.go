package forensic_test

import (
	"bytes"
	"encoding/json"
	"math/rand"
	"testing"

	"forensic-excerpt"
)

// ---------------------------------------------------------------------------
// 6. 题面“调取录音中的五秒钟”的合成规模验证：
//    8 kHz × 5 s = 40000 样本；20 ms 帧 = 160 样本/帧 × 250 帧；
//    P=16（每样本 16 载荷位），B=11（非字节对齐，强制样本跨帧拆分）。
//    获准披露 1.0s–1.5s（样本 [8000,12000)，恰为帧 50..74 的边界）。
// ---------------------------------------------------------------------------

func TestFiveSecondRecordingWindow(t *testing.T) {
	const (
		rate         = 8000
		durationSec  = 5
		frameSamples = 160 // 20 ms
		p            = 16
		b            = 11
	)
	totalSamples := rate * durationSec // 40000
	nFrames := totalSamples / frameSamples
	if totalSamples%frameSamples != 0 {
		t.Fatal("测试参数应为整帧")
	}
	samples := make([]int, nFrames)
	for i := range samples {
		samples[i] = frameSamples
	}
	logical := makeLogicalStream(20261206, totalSamples*p) // 80000 字节确定性伪随机流
	req := encodeRecording(samples, p, b, logical)
	req.ApprovedStart = 8000 // 1.0 s
	req.ApprovedEnd = 12000  // 1.5 s

	ex, err := forensic.Extract(req)
	if err != nil {
		t.Fatalf("Extract 错误: %v", err)
	}
	if !ex.Complete {
		t.Fatalf("完整合成原件应 Complete=true，Missing=%+v", ex.Missing)
	}

	wantTouched := make([]int, 25)
	for i := 0; i < 25; i++ {
		wantTouched[i] = 50 + i
	}
	if !intsEqual(ex.TouchedFrames, wantTouched) {
		t.Fatalf("触及帧错误: %v（期望 50..74）", ex.TouchedFrames)
	}

	// 25 个逻辑帧各产生“借位前缀 + 自身后缀”两个运行 = 50 段；
	// 仅帧50 的前缀宿主是未批准帧 49 → 唯一 InternalOnly。
	if len(ex.Segments) != 50 {
		t.Fatalf("段总数错误: %d（期望 50）", len(ex.Segments))
	}
	if len(ex.InternalSegments) != 1 || len(ex.ExportableSegments) != 49 {
		t.Fatalf("分级数量错误 internal=%d export=%d",
			len(ex.InternalSegments), len(ex.ExportableSegments))
	}
	internal := ex.InternalSegments[0]
	if internal.Source.FrameIndex != 49 || internal.Source.Region != forensic.RegionSpareBorrow {
		t.Fatalf("唯一内部前件应为帧49 空余区: %+v", internal.Source)
	}
	if internal.Source.BitStart != 2560 || internal.Source.BitLength != 11 {
		t.Fatalf("帧49 借位坐标错误: start=%d len=%d（期望 2560/11）",
			internal.Source.BitStart, internal.Source.BitLength)
	}
	if !bytes.Equal(internal.Mask, []byte{0xFF, 0xE0}) || internal.MaskHex != "FFE0" {
		t.Fatalf("11 位跨字节掩码错误: mask=%X hex=%s（期望 FF E0 / FFE0）",
			internal.Mask, internal.MaskHex)
	}
	// 段字节必须等于原件掩码结果，且无关位清零。
	orig49 := req.Frames[49].Data
	if internal.Bytes[0] != orig49[320]&0xFF || internal.Bytes[1] != orig49[321]&0xE0 {
		t.Fatalf("内部段字节与原件掩码不符: %X vs %02X %02X",
			internal.Bytes, orig49[320], orig49[321])
	}
	if internal.Bytes[1]&^internal.Mask[1] != 0 {
		t.Fatal("内部段共享字节无关位未清零")
	}
	// 49 个导出段宿主全部在 50..74。
	for _, seg := range ex.ExportableSegments {
		if seg.Source.FrameIndex < 50 || seg.Source.FrameIndex > 74 {
			t.Fatalf("导出段宿主越界: frame=%d", seg.Source.FrameIndex)
		}
		if seg.Classification != forensic.ClassExportable {
			t.Fatalf("导出列表中混入级别 %s", seg.Classification)
		}
	}

	// 重组摘录必须逐位等于已知逻辑流的 [128000,192000) 位窗口
	// （即逻辑字节 [16000,24000)，8000 字节 = 1.0s..1.5s 的 4000 样本×16 位）。
	wantWindow, wantLen := windowBits(logical, 8000*p, 12000*p)
	if wantLen != 64000 || len(wantWindow) != 8000 {
		t.Fatalf("测试期望窗口尺寸错误: len=%d bits=%d", len(wantWindow), wantLen)
	}
	if !forensic.BitEquals(ex.Excerpt, wantWindow, wantLen) {
		t.Fatalf("5 秒场景窗口重组与独立逻辑流不一致")
	}

	// 独立复核 + 与期望逻辑位串比对。
	rep := forensic.VerifyAgainstLogical(req, ex, wantWindow, wantLen)
	if !rep.Verified || !rep.LogicalMatch {
		t.Fatalf("复核失败 verified=%v logical=%v problems=%v",
			rep.Verified, rep.LogicalMatch, rep.Problems)
	}

	// 外发包：49 个导出段、hex 摘录、JSON 中不得出现帧49 / S001 内部段。
	pkg := ex.DisclosurePackage()
	if len(pkg.Segments) != 49 {
		t.Fatalf("外发包段数错误: %d（期望 49）", len(pkg.Segments))
	}
	if len(pkg.ExcerptHex) != 16000 {
		t.Fatalf("外发包摘录 hex 长度错误: %d", len(pkg.ExcerptHex))
	}
	pkgJSON, _ := json.Marshal(pkg)
	if bytes.Contains(pkgJSON, []byte(`"frame_index":49`)) {
		t.Fatalf("外发包泄漏未批准帧 49:\n%s", pkgJSON)
	}
	if bytes.Contains(pkgJSON, []byte(`"classification":"internal-only"`)) {
		t.Fatalf("外发包段列表混入 internal-only 级别:\n%s", pkgJSON)
	}

	// 全量 5 秒区间：所有帧均被批准 → 无内部依赖，499 段，摘录等于整条逻辑流。
	full := req
	full.ApprovedStart, full.ApprovedEnd = 0, totalSamples
	exFull, err := forensic.Extract(full)
	if err != nil {
		t.Fatalf("全量 Extract 错误: %v", err)
	}
	if len(exFull.InternalSegments) != 0 || len(exFull.Segments) != 499 {
		t.Fatalf("全量段数/分级错误: segments=%d internal=%d",
			len(exFull.Segments), len(exFull.InternalSegments))
	}
	if !forensic.BitEquals(exFull.Excerpt, logical, totalSamples*p) {
		t.Fatal("全量重组与逻辑流不一致")
	}
	if rep := forensic.VerifyAgainstLogical(full, exFull, logical, totalSamples*p); !rep.Verified {
		t.Fatalf("全量复核失败: %v", rep.Problems)
	}

	// 末端边界：仅批准最后一帧（样本 [39840,40000)），其借位前缀在帧248。
	last := req
	last.ApprovedStart, last.ApprovedEnd = totalSamples-frameSamples, totalSamples
	exLast, err := forensic.Extract(last)
	if err != nil {
		t.Fatalf("末帧 Extract 错误: %v", err)
	}
	if len(exLast.InternalSegments) != 1 || exLast.InternalSegments[0].Source.FrameIndex != 248 {
		t.Fatalf("末帧边界内部前件标注错误: %+v", exLast.InternalSegments)
	}
	wantLast, lastLen := windowBits(logical, (totalSamples-frameSamples)*p, totalSamples*p)
	if !forensic.BitEquals(exLast.Excerpt, wantLast, lastLen) {
		t.Fatal("末帧窗口重组不一致")
	}
	if rep := forensic.VerifyAgainstLogical(last, exLast, wantLast, lastLen); !rep.Verified {
		t.Fatalf("末帧复核失败: %v", rep.Problems)
	}
}

// ---------------------------------------------------------------------------
// 7. 随机交错往返：多种帧数/样本数/位宽/借位宽度/区间，独立编码器造数，
//    断言重组逐位等于已知逻辑窗口、段区间无缝平铺、分级规则与掩码性质。
// ---------------------------------------------------------------------------

func TestRandomRoundTripInterleaving(t *testing.T) {
	rng := rand.New(rand.NewSource(48041))
	pChoices := []int{1, 2, 3, 4, 5, 7, 8, 12, 16}
	for iter := 0; iter < 300; iter++ {
		n := 1 + rng.Intn(6)
		samples := make([]int, n)
		acc := make([]int, n)
		total := 0
		for i := 0; i < n; i++ {
			samples[i] = 1 + rng.Intn(5)
			acc[i] = total
			total += samples[i]
		}
		p := pChoices[rng.Intn(len(pChoices))]
		minQ := 1 << 30
		for _, s := range samples {
			if q := s * p; q < minQ {
				minQ = q
			}
		}
		b := rng.Intn(minQ + 1) // 含 0 与 minQ 边界
		logical := makeLogicalStream(int64(iter+1), total*p)
		req := encodeRecording(samples, p, b, logical)
		a := rng.Intn(total)
		e := a + 1 + rng.Intn(total-a)
		req.ApprovedStart, req.ApprovedEnd = a, e

		ex, err := forensic.Extract(req)
		if err != nil {
			t.Fatalf("iter=%d Extract 错误: %v (samples=%v p=%d b=%d [%d,%d))",
				iter, err, samples, p, b, a, e)
		}
		if !ex.Complete {
			t.Fatalf("iter=%d 完整数据不应有缺失: %+v", iter, ex.Missing)
		}

		want, wantLen := windowBits(logical, a*p, e*p)
		if !forensic.BitEquals(ex.Excerpt, want, wantLen) {
			t.Fatalf("iter=%d 重组位串不一致 samples=%v p=%d b=%d [%d,%d)",
				iter, samples, p, b, a, e)
		}
		rep := forensic.VerifyAgainstLogical(req, ex, want, wantLen)
		if !rep.Verified || !rep.LogicalMatch {
			t.Fatalf("iter=%d 复核失败 verified=%v logical=%v problems=%v",
				iter, rep.Verified, rep.LogicalMatch, rep.Problems)
		}

		// 段逻辑区间必须按序无缝平铺获准逻辑窗口。
		if len(ex.Segments) == 0 {
			t.Fatalf("iter=%d 未产生任何段", iter)
		}
		if ex.Segments[0].Source.LogicalStart != a*p {
			t.Fatalf("iter=%d 首段逻辑起点错误: %d", iter, ex.Segments[0].Source.LogicalStart)
		}
		if last := ex.Segments[len(ex.Segments)-1]; last.Source.LogicalEnd != e*p {
			t.Fatalf("iter=%d 末段逻辑终点错误: %d", iter, last.Source.LogicalEnd)
		}
		for i := 1; i < len(ex.Segments); i++ {
			prev := ex.Segments[i-1].Source
			cur := ex.Segments[i].Source
			if prev.LogicalEnd != cur.LogicalStart {
				t.Fatalf("iter=%d 段区间未平铺: 段%d end=%d 段%d start=%d",
					iter, i-1, prev.LogicalEnd, i, cur.LogicalStart)
			}
		}

		// 分级必须严格等于“宿主帧是否与样本区间相交”。
		for _, seg := range ex.Segments {
			host := seg.Source.FrameIndex
			hostTouches := acc[host] < e && acc[host]+samples[host] > a
			wantClass := forensic.ClassExportable
			if !hostTouches {
				wantClass = forensic.ClassInternalOnly
			}
			if seg.Classification != wantClass {
				t.Fatalf("iter=%d 段 %s 分级 %s，期望 %s（host=%d interval=[%d,%d)）",
					iter, seg.ID, seg.Classification, wantClass, host, a, e)
			}
			// 掩码清零性质。
			for j := range seg.Bytes {
				if seg.Bytes[j]&^seg.Mask[j] != 0 {
					t.Fatalf("iter=%d 段 %s 字节 %d 掩码外有置位", iter, seg.ID, j)
				}
				ob := req.Frames[host].Data[seg.Source.ByteStart+j]
				if seg.Bytes[j] != ob&seg.Mask[j] {
					t.Fatalf("iter=%d 段 %s 掩码复核等式失败", iter, seg.ID)
				}
			}
		}

		// 外发包不得包含任何 InternalOnly 段。
		pkg := ex.DisclosurePackage()
		if len(pkg.Segments) != len(ex.ExportableSegments) {
			t.Fatalf("iter=%d 外发包段数 %d != 导出段数 %d",
				iter, len(pkg.Segments), len(ex.ExportableSegments))
		}
	}
}

// ---------------------------------------------------------------------------
// 8. 随机缺失/截断：任意截短某个宿主帧后，必须精确报告且已解析段仍可复核。
// ---------------------------------------------------------------------------

func TestRandomMissingAndTruncation(t *testing.T) {
	rng := rand.New(rand.NewSource(98765))
	pChoices := []int{1, 3, 7, 8, 12, 16}
	for iter := 0; iter < 120; iter++ {
		n := 2 + rng.Intn(5)
		samples := make([]int, n)
		total := 0
		minQ := 1 << 30
		p := pChoices[rng.Intn(len(pChoices))]
		for i := range samples {
			samples[i] = 1 + rng.Intn(4)
			total += samples[i]
			if q := samples[i] * p; q < minQ {
				minQ = q
			}
		}
		b := rng.Intn(minQ + 1)
		logical := makeLogicalStream(int64(1000+iter), total*p)
		req := encodeRecording(samples, p, b, logical)
		a := rng.Intn(total)
		e := a + 1 + rng.Intn(total-a)
		req.ApprovedStart, req.ApprovedEnd = a, e

		// 先在完整原件上基线提取，从“实际被依赖的段”中选一个宿主帧注入损伤，
		// 保证截短必然落在本区间的依赖链上。
		baseline, err := forensic.Extract(req)
		if err != nil {
			t.Fatalf("iter=%d 基线 Extract 错误: %v", iter, err)
		}
		seg0 := baseline.Segments[rng.Intn(len(baseline.Segments))]
		h := seg0.Source.FrameIndex
		if rng.Intn(4) == 0 {
			req.Frames[h].Data = nil // 整帧前件丢失
		} else {
			// 截到所选段字节区间内部：至少删掉该段最后一个覆盖字节。
			span := seg0.Source.ByteEnd - seg0.Source.ByteStart
			cut := seg0.Source.ByteStart + rng.Intn(span) // [ByteStart, ByteEnd-1]
			req.Frames[h].Data = req.Frames[h].Data[:cut]
		}

		ex, err := forensic.Extract(req)
		if err != nil {
			t.Fatalf("iter=%d 缺失场景不应返回 error: %v", iter, err)
		}
		if ex.Complete {
			t.Fatalf("iter=%d 注入缺失后 Complete 必须 false", iter)
		}
		if len(ex.Missing) == 0 {
			t.Fatalf("iter=%d 应产生缺失报告", iter)
		}
		for _, m := range ex.Missing {
			if m.HostFrame < 0 || m.HostFrame >= n {
				t.Fatalf("iter=%d 缺失宿主帧越界: %+v", iter, m)
			}
			if m.DependentFrame < 0 || m.DependentFrame >= n {
				t.Fatalf("iter=%d 受影响逻辑帧越界: %+v", iter, m)
			}
			if len(m.AffectedSamples) == 0 {
				t.Fatalf("iter=%d 缺失报告缺少受影响样本: %+v", iter, m)
			}
			if m.BitLength <= 0 {
				t.Fatalf("iter=%d 缺失位长必须为正: %+v", iter, m)
			}
		}
		rep := forensic.Verify(req, ex)
		if !rep.IntegrityOK {
			t.Fatalf("iter=%d 已解析段必须仍与原件逐位相符: %v", iter, rep.Problems)
		}
		if rep.Verified {
			t.Fatalf("iter=%d 存在缺失时严格复核必须 false", iter)
		}
	}
}

// ---------------------------------------------------------------------------
// 9. B=0 恒等映射 + 非字节对齐 P=3 的显式边界（无借位、部分字节掩码）。
// ---------------------------------------------------------------------------

func TestZeroBorrowNonByteAlignedPayload(t *testing.T) {
	samples := []int{2, 3, 1}
	p, b := 3, 0
	logical := makeLogicalStream(31, (samples[0]+samples[1]+samples[2])*p) // 6*3=18 位
	req := encodeRecording(samples, p, b, logical)
	req.ApprovedStart, req.ApprovedEnd = 1, 5 // 跨帧0尾/帧1/帧2头
	ex, err := forensic.Extract(req)
	if err != nil {
		t.Fatal(err)
	}
	if len(ex.InternalSegments) != 0 {
		t.Fatalf("B=0 不应有内部前件段: %+v", ex.InternalSegments)
	}
	want, wantLen := windowBits(logical, 1*p, 5*p) // 12 位
	if !forensic.BitEquals(ex.Excerpt, want, wantLen) {
		t.Fatalf("P=3 非字节对齐重组错误: got=%X want=%X", ex.Excerpt.Bytes, want)
	}
	rep := forensic.VerifyAgainstLogical(req, ex, want, wantLen)
	if !rep.Verified {
		t.Fatalf("复核失败: %v", rep.Problems)
	}
	// 至少有一个段只覆盖字节的一部分，证明部分字节掩码路径被走到。
	sawPartialByte := false
	for _, seg := range ex.Segments {
		for _, m := range seg.Mask {
			if m != 0xFF {
				sawPartialByte = true
			}
		}
	}
	if !sawPartialByte {
		t.Fatal("P=3 场景应出现非 0xFF 的字节掩码")
	}
}

func intsEqual(a, b []int) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}

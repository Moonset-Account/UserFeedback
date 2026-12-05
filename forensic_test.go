package forensic_test

import (
	"bytes"
	"encoding/json"
	"math/rand"
	"strings"
	"testing"

	"forensic-excerpt"
)

// ---------------------------------------------------------------------------
// 独立合成工具：按 README 记载的布局逐位放置已知逻辑流。
// 这些函数刻意不调用 forensic 的规划/映射代码，作为交叉验证的独立实现。
// ---------------------------------------------------------------------------

// setTestBit 在 MSB 优先的位串 buf 的 pos 处置位。
func setTestBit(buf []byte, pos int, v int) {
	if v == 0 {
		buf[pos/8] &^= 1 << (7 - uint(pos%8))
	} else {
		buf[pos/8] |= 1 << (7 - uint(pos%8))
	}
}

// getTestBit 读取 MSB 优先位串的 pos 位。
func getTestBit(buf []byte, pos int) int {
	return int((buf[pos/8] >> (7 - uint(pos%8))) & 1)
}

// makeLogicalStream 用固定种子生成 totalBits 位确定性逻辑数据。
func makeLogicalStream(seed int64, totalBits int) []byte {
	rng := rand.New(rand.NewSource(seed))
	buf := make([]byte, (totalBits+7)/8)
	for i := range buf {
		buf[i] = byte(rng.Intn(256))
	}
	return buf
}

// encodeRecording 是题面布局的独立编码器：把已知逻辑位流放入顺序帧，
// 并把每帧前 B 位显式写到前帧空余区。返回的 Request 已填好帧元数据，
// 获准区间由调用方设置。
func encodeRecording(samples []int, p, b int, logical []byte) forensic.Request {
	n := len(samples)
	q := make([]int, n)
	total := 0
	for i, s := range samples {
		q[i] = s * p
		total += q[i]
	}
	frames := make([]forensic.FrameSpec, n)
	logPos := 0
	for i := 0; i < n; i++ {
		spareNeed := 0
		if i+1 < n && b > 0 {
			spareNeed = b
			if q[i+1] < spareNeed {
				spareNeed = q[i+1]
			}
		}
		data := make([]byte, (q[i]+spareNeed+7)/8)
		for within := 0; within < q[i]; within++ {
			v := getTestBit(logical, logPos+within)
			if i > 0 && b > 0 && within < b {
				continue // 借位前缀在第二遍写入前帧空余区
			}
			phys := within
			if i > 0 && b > 0 {
				phys = within - b // 后缀紧凑打包
			}
			setTestBit(data, phys, v)
		}
		frames[i] = forensic.FrameSpec{
			Label:   formatLabel(i),
			Samples: samples[i],
			Data:    data,
		}
		logPos += q[i]
	}
	// 第二遍：把帧 i 的借位前缀逐位写入帧 i-1 空余区起点。
	for i := 1; i < n && b > 0; i++ {
		prefix := b
		if q[i] < prefix {
			prefix = q[i]
		}
		o := 0
		for k := 0; k < i; k++ {
			o += q[k]
		}
		for within := 0; within < prefix; within++ {
			v := getTestBit(logical, o+within)
			setTestBit(frames[i-1].Data, q[i-1]+within, v)
		}
	}
	return forensic.Request{
		Frames:      frames,
		PayloadBits: p,
		BorrowBits:  b,
		LogicalLen:  total,
	}
}

func formatLabel(i int) string {
	return "frame-" + strings.Repeat("0", 3-len(itoa(i))) + itoa(i)
}

func itoa(i int) string {
	if i == 0 {
		return "0"
	}
	var buf [20]byte
	pos := len(buf)
	for i > 0 {
		pos--
		buf[pos] = byte('0' + i%10)
		i /= 10
	}
	return string(buf[pos:])
}

// windowBits 取逻辑位串 [lo,hi) 打包为新的 MSB 优先字节。
func windowBits(logical []byte, lo, hi int) ([]byte, int) {
	n := hi - lo
	out := make([]byte, (n+7)/8)
	for k := 0; k < n; k++ {
		setTestBit(out, k, getTestBit(logical, lo+k))
	}
	return out, n
}

// handRequest 构造手工核对的 2 帧借位用例（数值已逐位算好，见测试断言）。
//
//	P=8, B=3；帧0：1 样本（0xA5）+ 2 字节镜像 {0xA5,0xBF}；
//	帧1：2 样本（0xB2、0x3C），镜像 {0x91,0xE7}，
//	其中 0xBF 低 5 位与 0xE7 低 3 位是与依赖位共享字节的无关残位。
func handRequest() forensic.Request {
	return forensic.Request{
		Frames: []forensic.FrameSpec{
			{Label: "frame-000", Samples: 1, Data: []byte{0xA5, 0xBF}},
			{Label: "frame-001", Samples: 2, Data: []byte{0x91, 0xE7}},
		},
		PayloadBits:   8,
		BorrowBits:    3,
		LogicalLen:    24,
		ApprovedStart: 1,
		ApprovedEnd:   3,
	}
}

// ---------------------------------------------------------------------------
// 1. 手工精确用例：跨帧借位 + 共享字节掩码 + 分级 + 逐位复核 + 外发包
// ---------------------------------------------------------------------------

func TestHandCraftedBorrowMaskAndClassification(t *testing.T) {
	req := handRequest()
	ex, err := forensic.Extract(req)
	if err != nil {
		t.Fatalf("Extract 返回错误: %v", err)
	}
	if !ex.Complete {
		t.Fatalf("完整原件应 Complete=true，Missing=%+v", ex.Missing)
	}
	if len(ex.Segments) != 2 {
		t.Fatalf("期望 2 个段（前件段+自身后缀段），实际 %d: %+v", len(ex.Segments), ex.Segments)
	}
	if len(ex.InternalSegments) != 1 || len(ex.ExportableSegments) != 1 {
		t.Fatalf("分级数量错误 internal=%d export=%d",
			len(ex.InternalSegments), len(ex.ExportableSegments))
	}

	// S001：帧1 的借位前缀（逻辑位 [8,11)）落在帧0 空余区物理位 [8,11)。
	s1 := ex.Segments[0]
	if s1.ID != "S001" || s1.Classification != forensic.ClassInternalOnly {
		t.Fatalf("S001 身份/级别错误: id=%s class=%s", s1.ID, s1.Classification)
	}
	if s1.Source.FrameIndex != 0 || s1.Source.Region != forensic.RegionSpareBorrow {
		t.Fatalf("S001 来源区域错误: %+v", s1.Source)
	}
	if s1.Source.BitStart != 8 || s1.Source.BitLength != 3 ||
		s1.Source.ByteStart != 1 || s1.Source.ByteEnd != 2 {
		t.Fatalf("S001 物理坐标错误: %+v", s1.Source)
	}
	if s1.Source.LogicalStart != 8 || s1.Source.LogicalEnd != 11 {
		t.Fatalf("S001 逻辑坐标错误: %+v", s1.Source)
	}
	if s1.Source.SampleStart != 1 || s1.Source.SampleEnd != 2 {
		t.Fatalf("S001 样本区间错误: [%d,%d)", s1.Source.SampleStart, s1.Source.SampleEnd)
	}
	// 原 byte1=0xBF = 101_11111；依赖高 3 位 101，掩码 0xE0，清零低 5 位 → 0xA0。
	if !bytes.Equal(s1.Mask, []byte{0xE0}) {
		t.Fatalf("S001 掩码错误: %X（期望 E0）", s1.Mask)
	}
	if s1.MaskHex != "E0" {
		t.Fatalf("S001 MaskHex 错误: %s", s1.MaskHex)
	}
	if !bytes.Equal(s1.Bytes, []byte{0xA0}) {
		t.Fatalf("S001 清零字节错误: %X（期望 A0）", s1.Bytes)
	}
	if s1.Bytes[0]&^s1.Mask[0] != 0 {
		t.Fatalf("S001 存在掩码外置位未清零")
	}
	if !strings.Contains(s1.MaskNote, "byte 1=0xE0") || !strings.Contains(s1.MaskNote, "frame 0(frame-000)") {
		t.Fatalf("S001 掩码注明不完整: %s", s1.MaskNote)
	}

	// S002：帧1 后缀 13 位在自身载荷物理位 [0,13)，跨 byte0/byte1。
	s2 := ex.Segments[1]
	if s2.ID != "S002" || s2.Classification != forensic.ClassExportable {
		t.Fatalf("S002 身份/级别错误: %+v", s2)
	}
	if s2.Source.FrameIndex != 1 || s2.Source.Region != forensic.RegionPayload {
		t.Fatalf("S002 来源错误: %+v", s2.Source)
	}
	if s2.Source.BitStart != 0 || s2.Source.BitLength != 13 ||
		s2.Source.ByteStart != 0 || s2.Source.ByteEnd != 2 {
		t.Fatalf("S002 物理坐标错误: %+v", s2.Source)
	}
	if s2.Source.LogicalStart != 11 || s2.Source.LogicalEnd != 24 {
		t.Fatalf("S002 逻辑坐标错误: %+v", s2.Source)
	}
	if !bytes.Equal(s2.Mask, []byte{0xFF, 0xF8}) {
		t.Fatalf("S002 掩码错误: %X（期望 FF F8）", s2.Mask)
	}
	if s2.MaskHex != "FFF8" {
		t.Fatalf("S002 MaskHex 错误: %s", s2.MaskHex)
	}
	// byte0 整字节依赖 → 0x91；byte1 高 5 位依赖，原 0xE7 低 3 位残位清零 → 0xE0。
	if !bytes.Equal(s2.Bytes, []byte{0x91, 0xE0}) {
		t.Fatalf("S002 清零字节错误: %X（期望 91 E0）", s2.Bytes)
	}
	if s2.Bytes[1]&^s2.Mask[1] != 0 {
		t.Fatalf("S002 byte1 无关位未清零: %02X", s2.Bytes[1])
	}

	// 重组摘录必须等于独立手算的逻辑窗口：样本1=0xB2、样本2=0x3C。
	if !forensic.BitEquals(ex.Excerpt, []byte{0xB2, 0x3C}, 16) {
		t.Fatalf("Excerpt 错误: %X len=%d（期望 B23C/16）", ex.Excerpt.Bytes, ex.Excerpt.BitLen)
	}

	// 逐位复核（独立路径读原件）。
	rep := forensic.Verify(req, ex)
	if !rep.Verified {
		t.Fatalf("Verify 未通过: %+v\nproblems=%v", rep.SegmentChecks, rep.Problems)
	}
	if len(rep.SegmentChecks) != 2 {
		t.Fatalf("复核段数错误: %d", len(rep.SegmentChecks))
	}

	// 外发包只含可外发段（宿主帧 1），内部前件段被排除。
	pkg := ex.DisclosurePackage()
	if pkg.ExcerptHex != "B23C" || pkg.ExcerptBits != 16 {
		t.Fatalf("外发包摘录错误: hex=%s bits=%d", pkg.ExcerptHex, pkg.ExcerptBits)
	}
	if len(pkg.Segments) != 1 || pkg.Segments[0].Source.FrameIndex != 1 {
		t.Fatalf("外发包段应仅含 frame1 的导出段: %+v", pkg.Segments)
	}
	raw, err := json.Marshal(pkg)
	if err != nil {
		t.Fatalf("外发包 JSON 序列化失败: %v", err)
	}
	if bytes.Contains(raw, []byte(`"frame_index":0`)) {
		t.Fatalf("外发包 JSON 泄漏内部宿主帧 0:\n%s", raw)
	}
	if bytes.Contains(raw, []byte("S001")) {
		t.Fatalf("外发包 JSON 泄漏内部段 ID S001:\n%s", raw)
	}
}

// ---------------------------------------------------------------------------
// 2. 结构校验：非法输入必须返回明确错误
// ---------------------------------------------------------------------------

func TestRequestValidation(t *testing.T) {
	base := func() forensic.Request {
		return forensic.Request{
			Frames:        []forensic.FrameSpec{{Label: "f0", Samples: 1, Data: []byte{0xFF}}},
			PayloadBits:   8,
			BorrowBits:    0,
			LogicalLen:    8,
			ApprovedStart: 0,
			ApprovedEnd:   1,
		}
	}
	cases := []struct {
		name   string
		mutate func(*forensic.Request)
		want   string
	}{
		{"无帧", func(r *forensic.Request) { r.Frames = nil }, "Frames 不能为空"},
		{"载荷位数为0", func(r *forensic.Request) { r.PayloadBits = 0 }, "PayloadBits"},
		{"借位为负", func(r *forensic.Request) { r.BorrowBits = -1 }, "BorrowBits"},
		{"逻辑长度为0", func(r *forensic.Request) { r.LogicalLen = 0 }, "LogicalLen"},
		{"帧样本数为0", func(r *forensic.Request) { r.Frames[0].Samples = 0 }, "Samples"},
		{"区间起点为负", func(r *forensic.Request) { r.ApprovedStart = -1 }, "ApprovedStart"},
		{"区间起点>=终点", func(r *forensic.Request) { r.ApprovedStart = 2; r.ApprovedEnd = 1 }, "获准区间非法"},
		{"终点超总样本", func(r *forensic.Request) { r.ApprovedEnd = 2 }, "超出总样本数"},
		{"区间超逻辑长度", func(r *forensic.Request) { r.LogicalLen = 4 }, "超出 LogicalLen"},
		{"借位超过后继帧载荷", func(r *forensic.Request) {
			r.Frames = []forensic.FrameSpec{{Samples: 1, Data: []byte{0xFF}}, {Samples: 1, Data: []byte{0xFF}}}
			r.LogicalLen = 16
			r.BorrowBits = 9
		}, "超过帧 1"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			r := base()
			tc.mutate(&r)
			_, err := forensic.Extract(r)
			if err == nil {
				t.Fatalf("期望错误包含 %q，实际成功", tc.want)
			}
			if !strings.Contains(err.Error(), tc.want) {
				t.Fatalf("错误 %q 不包含 %q", err.Error(), tc.want)
			}
		})
	}
}

// ---------------------------------------------------------------------------
// 3. 前件丢失：精确标明缺失宿主帧与受影响逻辑帧/样本
// ---------------------------------------------------------------------------

func TestMissingPredecessorExactMarking(t *testing.T) {
	req := handRequest()
	req.Frames[0].Data = nil // 前件帧整体丢失
	ex, err := forensic.Extract(req)
	if err != nil {
		t.Fatalf("证据缺失不应返回 error: %v", err)
	}
	if ex.Complete {
		t.Fatalf("前件丢失时 Complete 必须为 false")
	}
	if len(ex.Missing) != 1 {
		t.Fatalf("期望 1 条缺失报告，实际 %+v", ex.Missing)
	}
	m := ex.Missing[0]
	if m.Kind != "missing-frame" {
		t.Fatalf("Kind 期望 missing-frame，实际 %s", m.Kind)
	}
	if m.HostFrame != 0 || m.DependentFrame != 1 {
		t.Fatalf("帧标注错误 host=%d dependent=%d", m.HostFrame, m.DependentFrame)
	}
	if m.Region != forensic.RegionSpareBorrow || m.BitStart != 8 || m.BitLength != 3 {
		t.Fatalf("缺失位坐标错误: %+v", m)
	}
	if len(m.AffectedSamples) != 1 ||
		m.AffectedSamples[0] != (forensic.SampleSpan{Start: 1, End: 2}) {
		t.Fatalf("受影响样本标注错误: %+v", m.AffectedSamples)
	}
	if !strings.Contains(m.Detail, "帧 0") || !strings.Contains(m.Detail, "帧 1") {
		t.Fatalf("缺失说明未精确标注帧: %s", m.Detail)
	}
	// 自身后缀段仍可提取且可复核。
	if len(ex.ExportableSegments) != 1 || len(ex.InternalSegments) != 0 {
		t.Fatalf("可用段分级错误 export=%d internal=%d",
			len(ex.ExportableSegments), len(ex.InternalSegments))
	}
	// 摘录前 3 位为缺失零洞，其余为 S002 的 13 位 → 0x12 0x3C。
	if !forensic.BitEquals(ex.Excerpt, []byte{0x12, 0x3C}, 16) {
		t.Fatalf("含洞摘录错误: %X（期望 123C）", ex.Excerpt.Bytes)
	}
	rep := forensic.Verify(req, ex)
	if rep.Verified {
		t.Fatalf("存在缺失时严格复核必须不通过")
	}
	if !rep.IntegrityOK {
		t.Fatalf("已解析段自身仍应逐位相符，problems=%v", rep.Problems)
	}
}

// ---------------------------------------------------------------------------
// 4. 前件截断：部分可用 + 缺失尾部精确到位
// ---------------------------------------------------------------------------

func TestTruncatedPredecessor(t *testing.T) {
	// 用独立编码器造 B=10/P=8/[1,3) 场景，再把前帧截到 2 字节（16 位）。
	samples := []int{1, 2}
	p, b := 8, 10
	logical := makeLogicalStream(7, (samples[0]+samples[1])*p)
	req := encodeRecording(samples, p, b, logical)
	req.ApprovedStart, req.ApprovedEnd = 1, 3
	// 编码后帧0 镜像为 ceil((8 + min(10,Q1=16))/8)=ceil(18/8)=3 字节；
	// 截断为 2 字节（16 位），借位运行物理 [8,18) 的末 2 位缺失。
	req.Frames[0].Data = req.Frames[0].Data[:2]

	ex, err := forensic.Extract(req)
	if err != nil {
		t.Fatalf("Extract 错误: %v", err)
	}
	if ex.Complete || len(ex.Missing) != 1 {
		t.Fatalf("期望截断缺失 1 条且 Complete=false，complete=%v missing=%+v",
			ex.Complete, ex.Missing)
	}
	m := ex.Missing[0]
	if m.Kind != "truncated-frame" || m.HostFrame != 0 || m.DependentFrame != 1 {
		t.Fatalf("截断标注错误: %+v", m)
	}
	if m.BitStart != 16 || m.BitLength != 2 || m.AvailableBits != 8 {
		t.Fatalf("截断位精度错误: start=%d len=%d avail=%d",
			m.BitStart, m.BitLength, m.AvailableBits)
	}
	// 缺失的 2 逻辑位对应样本2 的前 2 位，故受影响样本为 [1,3)（整段触及）
	// 且缺失子区间换算为样本 2（ceil(18/8)=3）。
	if len(m.AffectedSamples) != 1 || m.AffectedSamples[0].Start != 2 || m.AffectedSamples[0].End != 3 {
		t.Fatalf("截断波及样本错误: %+v", m.AffectedSamples)
	}
	rep := forensic.Verify(req, ex)
	if !rep.IntegrityOK || rep.Verified {
		t.Fatalf("已解析段应完整相符但严格结论 false；integrity=%v verified=%v problems=%v",
			rep.IntegrityOK, rep.Verified, rep.Problems)
	}
}

// ---------------------------------------------------------------------------
// 5. 原件被篡改时复核必须发现
// ---------------------------------------------------------------------------

func TestVerifyDetectsTamperedOriginal(t *testing.T) {
	req := handRequest()
	ex, err := forensic.Extract(req)
	if err != nil {
		t.Fatal(err)
	}
	if rep := forensic.Verify(req, ex); !rep.Verified {
		t.Fatalf("基线复核应通过: %v", rep.Problems)
	}
	// 篡改帧1 byte0（S002 覆盖的原件字节）。
	req.Frames[1].Data[0] ^= 0xFF
	rep := forensic.Verify(req, ex)
	if rep.Verified || rep.IntegrityOK {
		t.Fatalf("篡改后复核必须失败，得到 verified=%v integrity=%v", rep.Verified, rep.IntegrityOK)
	}
	found := false
	for _, c := range rep.SegmentChecks {
		if c.SegmentID == "S002" && !c.OriginalMatch {
			found = true
		}
	}
	if !found {
		t.Fatalf("应定位 S002 原件比对失败: %+v", rep.SegmentChecks)
	}
}

// ---------------------------------------------------------------------------
// 10. 非致命元数据问题：LogicalLen 与采样容量不符、单帧却声明借位
//     —— 不阻断提取，但必须在 Issues 中留痕且结果仍正确。
// ---------------------------------------------------------------------------

func TestMetadataConsistencyIssues(t *testing.T) {
	t.Run("logical-length-mismatch", func(t *testing.T) {
		req := handRequest()
		req.LogicalLen = 32 // 采样派生长度为 24；获准窗口 [8,24) 仍在界内
		ex, err := forensic.Extract(req)
		if err != nil {
			t.Fatalf("不应因声明长度偏大而报错: %v", err)
		}
		found := false
		for _, is := range ex.Issues {
			if is.Code == "logical-length-mismatch" && strings.Contains(is.Message, "24") {
				found = true
			}
		}
		if !found {
			t.Fatalf("应报告 logical-length-mismatch 且注明派生长度 24: %+v", ex.Issues)
		}
		if !forensic.BitEquals(ex.Excerpt, []byte{0xB2, 0x3C}, 16) {
			t.Fatalf("元数据不符时映射结果不应改变: %X", ex.Excerpt.Bytes)
		}
		if rep := forensic.Verify(req, ex); !rep.Verified {
			t.Fatalf("证据本身完整，复核应通过（Issue 不影响 Verified）: %v", rep.Problems)
		}
	})

	t.Run("single-frame-borrow-ignored", func(t *testing.T) {
		req := forensic.Request{
			Frames:        []forensic.FrameSpec{{Label: "only", Samples: 2, Data: []byte{0xCA, 0xFE}}},
			PayloadBits:   8,
			BorrowBits:    5, // 只有一帧，无前件可借
			LogicalLen:    16,
			ApprovedStart: 0,
			ApprovedEnd:   2,
		}
		ex, err := forensic.Extract(req)
		if err != nil {
			t.Fatalf("单帧借位应降级为 Issue 而非报错: %v", err)
		}
		found := false
		for _, is := range ex.Issues {
			if is.Code == "borrow-ignored-single-frame" {
				found = true
			}
		}
		if !found {
			t.Fatalf("应报告 borrow-ignored-single-frame: %+v", ex.Issues)
		}
		// 恒等映射：摘录即原件两字节。
		if !forensic.BitEquals(ex.Excerpt, []byte{0xCA, 0xFE}, 16) {
			t.Fatalf("单帧恒等映射摘录错误: %X", ex.Excerpt.Bytes)
		}
		if len(ex.InternalSegments) != 0 || len(ex.Segments) != 1 {
			t.Fatalf("单帧应只有 1 个导出段: segments=%d internal=%d",
				len(ex.Segments), len(ex.InternalSegments))
		}
		if rep := forensic.Verify(req, ex); !rep.Verified {
			t.Fatalf("复核应通过: %v", rep.Problems)
		}
	})
}

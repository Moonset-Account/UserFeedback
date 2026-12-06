package tapearchive

import (
	"bytes"
	"crypto/sha256"
	"testing"
)

func TestDataBodyCodecRoundTripIncludingEmpty(t *testing.T) {
	for _, content := range [][]byte{nil, []byte{}, []byte("x"), bytes.Repeat([]byte("abc"), 1000)} {
		body, err := encodeDataBody("ORDER/1", "键-⌘", content)
		if err != nil {
			t.Fatalf("encodeDataBody: %v", err)
		}
		decoded, err := decodeDataBody(body)
		if err != nil {
			t.Fatalf("decodeDataBody: %v", err)
		}
		if decoded.OrderID != "ORDER/1" || decoded.Key != "键-⌘" {
			t.Fatalf("identity round trip mismatch: %+v", decoded)
		}
		if decoded.ContentLen != uint64(len(content)) {
			t.Fatalf("length field=%d want %d", decoded.ContentLen, len(content))
		}
		wantDigest := sha256.Sum256(content)
		if decoded.Digest != wantDigest {
			t.Fatal("digest round trip mismatch")
		}
		if !bytes.Equal(decoded.Content, content) {
			t.Fatal("content round trip mismatch")
		}
	}
}

func TestCatalogAndTailCodecRoundTrip(t *testing.T) {
	digest := sha256.Sum256([]byte("payload"))
	catBody, err := encodeCatalogBody("O", "k", 12345, 99, 7, digest)
	if err != nil {
		t.Fatal(err)
	}
	cat, err := decodeCatalogBody(catBody)
	if err != nil {
		t.Fatal(err)
	}
	if cat.OrderID != "O" || cat.Key != "k" || cat.DataOffset != 12345 ||
		cat.DataFrameLen != 99 || cat.ContentLen != 7 || cat.Digest != digest {
		t.Fatalf("catalog round trip mismatch: %+v", cat)
	}

	prev := sha256.Sum256([]byte("prev-tail"))
	groupHash := sha256.Sum256([]byte("catalog-concat"))
	tailBody, err := encodeTailBody("O", 42, prev, groupHash, 3)
	if err != nil {
		t.Fatal(err)
	}
	tail, err := decodeTailBody(tailBody)
	if err != nil {
		t.Fatal(err)
	}
	if tail.OrderID != "O" || tail.Generation != 42 || tail.PrevTailHash != prev ||
		tail.CatalogHash != groupHash || tail.CatalogCount != 3 {
		t.Fatalf("tail round trip mismatch: %+v", tail)
	}
}

func TestScanBytesRegionsCoverImageAndResyncs(t *testing.T) {
	body1, err := encodeDataBody("O", "k1", []byte("first"))
	if err != nil {
		t.Fatal(err)
	}
	f1, err := encodeFrame(KindData, body1)
	if err != nil {
		t.Fatal(err)
	}
	body2, err := encodeDataBody("O", "k2", []byte("second"))
	if err != nil {
		t.Fatal(err)
	}
	f2, err := encodeFrame(KindData, body2)
	if err != nil {
		t.Fatal(err)
	}
	body3, err := encodeDataBody("O", "k3", []byte("third"))
	if err != nil {
		t.Fatal(err)
	}
	f3, err := encodeFrame(KindData, body3)
	if err != nil {
		t.Fatal(err)
	}

	// 两条完整帧 + 第三条帧的 7 字节前缀（模拟末笔前缀且其后暂无新写入）。
	img := make([]byte, 0, len(f1)+len(f2)+7)
	img = append(img, f1...)
	img = append(img, f2...)
	img = append(img, f3[:7]...)

	scan := scanBytes(DataPartitionName, img)
	if len(scan.Frames) != 2 {
		t.Fatalf("expected 2 valid frames, got %d", len(scan.Frames))
	}
	if len(scan.Regions) != 3 {
		t.Fatalf("expected 3 regions (2 frames + 1 gap), got %d: %+v", len(scan.Regions), scan.Regions)
	}
	var covered int64
	for i, r := range scan.Regions {
		if r.Start != covered {
			t.Fatalf("region %d starts at %d, expected %d", i, r.Start, covered)
		}
		covered = r.End
	}
	if covered != int64(len(img)) {
		t.Fatalf("regions cover %d, image size %d", covered, len(img))
	}
	last := scan.Regions[2]
	if last.Kind != KindUnknown || last.Length() != 7 {
		t.Fatalf("last region should be a 7-byte stranded gap, got %+v", last)
	}

	// 同一残缺前缀之后再追加一条完整帧（模拟重试后的交错布局）：
	// 扫描必须跳过缺口并重新同步到 f4。
	img2 := append(append([]byte{}, img...), f2...) // 用 f2 作为“下一条”完整帧
	scan2 := scanBytes(DataPartitionName, img2)
	if len(scan2.Frames) != 3 {
		t.Fatalf("resync should recover 3 frames, got %d", len(scan2.Frames))
	}
	var covered2 int64
	for _, r := range scan2.Regions {
		if r.Start != covered2 {
			t.Fatalf("resync regions not contiguous at %d (want %d): %+v", r.Start, covered2, r)
		}
		covered2 = r.End
	}
	if covered2 != int64(len(img2)) {
		t.Fatalf("resync regions cover %d, image %d", covered2, len(img2))
	}
}

// TestTamperedDataFrameBreaksChainVisibility 验证防御性判断：
// 已提交数据帧被篡改导致 CRC 失败后，挂载不得再展示该提交；
// 链条在被拒尾标处断开并写入恢复报告。
func TestTamperedDataFrameBreaksChainVisibility(t *testing.T) {
	tape := NewMemTape()
	a, err := Open(tape)
	if err != nil {
		t.Fatal(err)
	}
	_, err = a.AppendOrder(Order{ID: "TAMPER", Objects: []Object{
		{Key: "k1", Content: []byte("sensitive-content")},
		{Key: "k2", Content: bytes.Repeat([]byte("z"), 256)},
	}})
	if err != nil {
		t.Fatal(err)
	}
	g := a.Generations()[0]

	dp := tape.Data.(*MemPartition)
	dp.mu.Lock()
	target := g.Objects[0].DataOffset + int64(g.Objects[0].DataFrameLength)/2
	if target >= int64(len(dp.buf)) {
		dp.mu.Unlock()
		t.Fatalf("tamper offset %d out of range %d", target, len(dp.buf))
	}
	dp.buf[target] ^= 0xff
	dp.mu.Unlock()

	a2, err := Open(tape)
	if err != nil {
		t.Fatalf("remount after tamper: %v", err)
	}
	if gens := a2.Generations(); len(gens) != 0 {
		t.Fatalf("tampered commit must be hidden, got %d generations", len(gens))
	}
	rep := a2.Report()
	if !rep.ChainBroken || len(rep.RejectedTails) != 1 {
		t.Fatalf("expected chain break with one rejected tail, report=%+v", rep)
	}
	if rep.RejectedTails[0].Offset != g.TailOffset {
		t.Fatalf("rejected tail offset=%d want %d", rep.RejectedTails[0].Offset, g.TailOffset)
	}
}

// TestFrameWrapParseDecodeRoundTrip 覆盖“body -> 帧封装 -> 严格解析 ->
// body 解码”整条路径，防止帧封装漏拷贝 body 之类的回归。
func TestFrameWrapParseDecodeRoundTrip(t *testing.T) {
	content := []byte("frame-level payload with 中文")
	body, err := encodeDataBody("ORD-X", "key-1", content)
	if err != nil {
		t.Fatal(err)
	}
	frame, err := encodeFrame(KindData, body)
	if err != nil {
		t.Fatal(err)
	}
	parsed, err := parseFrameAtBytes(frame, 0)
	if err != nil {
		t.Fatalf("parseFrameAtBytes: %v", err)
	}
	if parsed.Kind != KindData || len(parsed.Raw) != len(frame) {
		t.Fatalf("parsed frame mismatch: kind=%v len=%d want %d", parsed.Kind, len(parsed.Raw), len(frame))
	}
	decoded, err := decodeDataBody(parsed.Body())
	if err != nil {
		t.Fatalf("decode parsed body: %v", err)
	}
	if decoded.OrderID != "ORD-X" || decoded.Key != "key-1" || !bytes.Equal(decoded.Content, content) {
		t.Fatalf("frame round trip content mismatch: %+v", decoded)
	}

	// 尾标帧同样走完整帧路径。
	tailBody, err := encodeTailBody("ORD-X", 1, [32]byte{}, sha256.Sum256(frame), 1)
	if err != nil {
		t.Fatal(err)
	}
	tailFrame, err := encodeFrame(KindTail, tailBody)
	if err != nil {
		t.Fatal(err)
	}
	parsedTail, err := parseFrameAtBytes(tailFrame, 0)
	if err != nil {
		t.Fatalf("parse tail frame: %v", err)
	}
	tail, err := decodeTailBody(parsedTail.Body())
	if err != nil {
		t.Fatalf("decode tail from frame: %v", err)
	}
	if tail.OrderID != "ORD-X" || tail.Generation != 1 || tail.CatalogCount != 1 {
		t.Fatalf("tail frame round trip mismatch: %+v", tail)
	}
}

// TestEncodeFrameRejectsOversizedBody 确保帧编码对超长输入报错而非截断。
func TestEncodeFrameRejectsOversizedBody(t *testing.T) {
	oldLimit := maxBodyLen
	maxBodyLen = 16 // 临时把上限调到 16，用 17 字节小切片触发拒绝路径
	t.Cleanup(func() { maxBodyLen = oldLimit })

	big := make([]byte, 17)
	if _, err := encodeFrame(KindData, big); err == nil {
		t.Fatal("expected error for oversized frame body")
	}
}

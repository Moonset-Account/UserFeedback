package segmentlog

import (
	"crypto/rand"
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"testing"
)

// newTestSeed 生成符合长度要求的随机创世密钥（仅测试用，数据完全本地合成）。
func newTestSeed(t *testing.T) []byte {
	t.Helper()
	seed := make([]byte, hashSize)
	if _, err := rand.Read(seed); err != nil {
		t.Fatalf("rand: %v", err)
	}
	// 极端情况下避免全零。
	if isZeroHash(seed) {
		seed[0] = 1
	}
	return seed
}

// deriveSeedAt 复用模块自身的单向演进，派生出第 index 时段的密钥副本。
func deriveSeedAt(genesis []byte, index uint64) []byte {
	seed := append([]byte(nil), genesis...)
	for i := uint64(0); i < index; i++ {
		seed = evolveSeed(seed)
	}
	return seed
}

// expectError 断言 err 链中包含 want。
func expectError(t *testing.T, err error, want error) {
	t.Helper()
	if !errors.Is(err, want) {
		t.Fatalf("expected error %v, got %v", want, err)
	}
}

// expectOK 断言 err 为 nil。
func expectOK(t *testing.T, err error) {
	t.Helper()
	if err != nil {
		t.Fatalf("unexpected error: %v", err)
	}
}

// appendN 向当前时段追加 n 条合成记录并返回这些记录。
func appendN(t *testing.T, w *Writer, n int) []*Record {
	t.Helper()
	out := make([]*Record, 0, n)
	for i := 0; i < n; i++ {
		payload := []byte("payload:" + itoa(uint64(i)) + ":" + itoa(w.segmentIndex))
		r, err := w.Append(payload)
		expectOK(t, err)
		out = append(out, r)
	}
	return out
}

// cloneSegment 深拷贝段数据，供篡改测试使用，避免污染原始磁盘读取结果。
func cloneSegment(sd *SegmentData) *SegmentData {
	cp := &SegmentData{
		SegmentIndex: sd.SegmentIndex,
		TornTail:     sd.TornTail,
		Records:      make([]*Record, 0, len(sd.Records)),
	}
	for _, r := range sd.Records {
		cp.Records = append(cp.Records, &Record{
			SegmentIndex: r.SegmentIndex,
			Sequence:     r.Sequence,
			PrevDigest:   append([]byte(nil), r.PrevDigest...),
			Payload:      append([]byte(nil), r.Payload...),
			Digest:       append([]byte(nil), r.Digest...),
			Mac:          append([]byte(nil), r.Mac...),
		})
	}
	if sd.Receipt != nil {
		rc := *sd.Receipt
		rc.LastRecordDigest = append([]byte(nil), sd.Receipt.LastRecordDigest...)
		rc.PrevReceiptHash = append([]byte(nil), sd.Receipt.PrevReceiptHash...)
		rc.NextKeyCommit = append([]byte(nil), sd.Receipt.NextKeyCommit...)
		rc.Digest = append([]byte(nil), sd.Receipt.Digest...)
		rc.Mac = append([]byte(nil), sd.Receipt.Mac...)
		cp.Receipt = &rc
	}
	return cp
}

// readStateFile 直接读取写端状态文件，用于断言旧密钥不落盘。
func readStateFile(t *testing.T, dir string) writerStateJSON {
	t.Helper()
	raw, err := os.ReadFile(filepath.Join(dir, stateFileName))
	expectOK(t, err)
	var st writerStateJSON
	if err := json.Unmarshal(raw, &st); err != nil {
		t.Fatalf("unmarshal state: %v", err)
	}
	return st
}

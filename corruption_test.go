package segmentlog

import (
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"testing"
)

// corruptFile 翻转指定偏移处的一个字节。
func corruptFile(t *testing.T, path string, offset int64) {
	t.Helper()
	f, err := os.OpenFile(path, os.O_RDWR, 0o600)
	expectOK(t, err)
	buf := make([]byte, 1)
	_, err = f.ReadAt(buf, offset)
	expectOK(t, err)
	buf[0] ^= 0xFF
	_, err = f.WriteAt(buf, offset)
	expectOK(t, err)
	expectOK(t, f.Close())
}

// TestOpenBadStateFile 状态文件缺失、JSON 损坏、字段非法分别给出对应错误。
func TestOpenBadStateFile(t *testing.T) {
	dir := t.TempDir()

	// 完全没有状态文件。
	if _, err := Open(dir); !errors.Is(err, ErrNotInitialized) {
		t.Fatalf("missing state: %v", err)
	}

	// JSON 语法损坏。
	expectOK(t, os.WriteFile(stateFilePath(dir), []byte("{not-json"), 0o600))
	if _, err := Open(dir); !errors.Is(err, ErrCorruptState) {
		t.Fatalf("broken json: %v", err)
	}

	// JSON 合法但字段长度非法（seed 不足 32 字节）。
	bad := writerStateJSON{
		Version:                stateVersion,
		SegmentIndex:           0,
		NextSequence:           1,
		LastRecordDigest:       make([]byte, hashSize),
		Seed:                   make([]byte, 7),
		StartPrevReceiptHash:   make([]byte, hashSize),
		StartExpectedCommitment: make([]byte, hashSize),
	}
	raw, err := json.Marshal(&bad)
	expectOK(t, err)
	expectOK(t, os.WriteFile(stateFilePath(dir), raw, 0o600))
	if _, err := Open(dir); !errors.Is(err, ErrCorruptState) {
		t.Fatalf("invalid state fields: %v", err)
	}

	// 版本号非法。
	bad.Version = 99
	bad.Seed = make([]byte, hashSize)
	raw, err = json.Marshal(&bad)
	expectOK(t, err)
	expectOK(t, os.WriteFile(stateFilePath(dir), raw, 0o600))
	if _, err := Open(dir); !errors.Is(err, ErrCorruptState) {
		t.Fatalf("bad state version: %v", err)
	}
}

// TestOpenRejectsCorruptLogFrames 日志帧魔数被破坏时，Open 拒绝重放。
func TestOpenRejectsCorruptLogFrames(t *testing.T) {
	dir := t.TempDir()
	genesis := newTestSeed(t)
	w, err := Create(dir, genesis)
	expectOK(t, err)
	appendN(t, w, 2)
	expectOK(t, w.Close())

	// 翻转首帧魔数字节，readFrames 应报 ErrCorruptLog。
	corruptFile(t, logPath(dir, 0), 0)
	if _, err := Open(dir); !errors.Is(err, ErrCorruptLog) {
		t.Fatalf("corrupt magic: %v", err)
	}
}

// TestReadSegmentNotExist 读取不存在的时段与回执返回 ErrNotExist。
func TestReadSegmentNotExist(t *testing.T) {
	dir := t.TempDir()
	if _, err := ReadSegment(dir, 7); !errors.Is(err, ErrNotExist) {
		t.Fatalf("read missing segment: %v", err)
	}
	if _, err := ReadReceipt(dir, 7); !errors.Is(err, ErrNotExist) {
		t.Fatalf("read missing receipt: %v", err)
	}
	if SegmentFileExists(dir, 7) {
		t.Fatal("nonexistent segment reported as existing")
	}
}

// TestNilAndEmptyInputs 验证员的 nil 入参与空材料包走用法错误分支。
func TestNilAndEmptyInputs(t *testing.T) {
	genesis := newTestSeed(t)
	bundle, err := BundleFromGenesis(genesis, 1)
	expectOK(t, err)
	v := NewVerifier(bundle)

	if _, err := v.VerifySegment(nil, nil, nil); err == nil {
		t.Fatal("nil segment should return usage error")
	}
	var nilVerifier *Verifier
	if _, err := nilVerifier.VerifySegment(&SegmentData{}, nil, nil); err == nil {
		t.Fatal("nil verifier should return usage error")
	}

	empty, err := BundleFromGenesis(genesis, 0)
	expectOK(t, err)
	if empty.Count() != 0 {
		t.Fatalf("empty bundle count = %d", empty.Count())
	}
	if _, err := NewVerifier(empty).VerifySegment(&SegmentData{SegmentIndex: 0, Receipt: &SealReceipt{}}, nil, nil); !errors.Is(err, ErrMaterialMissing) {
		t.Fatalf("empty bundle: %v", err)
	}
	if _, err := bundle.Material(99); !errors.Is(err, ErrMaterialMissing) {
		t.Fatalf("missing material: %v", err)
	}
}

// TestBundleRejectsBadSeed 材料包派生同样拒绝非法创世密钥。
func TestBundleRejectsBadSeed(t *testing.T) {
	if _, err := BundleFromGenesis(make([]byte, hashSize-1), 1); !errors.Is(err, ErrInvalidSeed) {
		t.Fatal("short seed accepted")
	}
	if _, err := BundleFromGenesis(make([]byte, hashSize), 1); !errors.Is(err, ErrInvalidSeed) {
		t.Fatal("zero seed accepted")
	}
}

// TestVerifyRecordBoundToWrongSegment 记录绑定的时段号与目标段不符 -> 卷接。
func TestVerifyRecordBoundToWrongSegment(t *testing.T) {
	dir, genesis, receipts := buildThreeSegments(t)
	bundle, err := BundleFromGenesis(genesis, 3)
	expectOK(t, err)
	sd, err := ReadSegment(dir, 0)
	expectOK(t, err)

	tampered := cloneSegment(sd)
	tampered.Records[0].SegmentIndex = 5
	rep, err := NewVerifier(bundle).VerifySegment(tampered, nil, receipts[1])
	expectOK(t, err)
	if rep.Status != StatusSpliced {
		t.Fatalf("wrong segment binding: %v", rep.Status)
	}
}

// TestVerifyOverfilledSealedSegment 已封段多出记录（重放/追加）-> 卷接而非截尾。
func TestVerifyOverfilledSealedSegment(t *testing.T) {
	dir, genesis, receipts := buildThreeSegments(t)
	bundle, err := BundleFromGenesis(genesis, 3)
	expectOK(t, err)
	sd, err := ReadSegment(dir, 0)
	expectOK(t, err)

	over := cloneSegment(sd)
	last := *sd.Records[len(sd.Records)-1]
	last.Sequence = uint64(len(sd.Records) + 1)
	over.Records = append(over.Records, &last)
	rep, err := NewVerifier(bundle).VerifySegment(over, nil, receipts[1])
	expectOK(t, err)
	if rep.Status != StatusSpliced {
		t.Fatalf("overfilled: %v", rep.Status)
	}
}

// TestVerifyLastDigestMismatch 条数相同但末尾摘要被替换 -> 卷接。
func TestVerifyLastDigestMismatch(t *testing.T) {
	dir, genesis, receipts := buildThreeSegments(t)
	bundle, err := BundleFromGenesis(genesis, 3)
	expectOK(t, err)
	sd, err := ReadSegment(dir, 0)
	expectOK(t, err)

	swapped := cloneSegment(sd)
	// 颠倒两条记录但保持条数不变，链与末尾摘要都会失配。
	swapped.Records[0], swapped.Records[1] = swapped.Records[1], swapped.Records[0]
	rep, err := NewVerifier(bundle).VerifySegment(swapped, nil, receipts[1])
	expectOK(t, err)
	if rep.Status != StatusSpliced {
		t.Fatalf("reordered records: %v", rep.Status)
	}
}

// TestDecodeRejectsMalformedTLV 规范编码截断与坏帧类型直接报结构损坏。
func TestDecodeRejectsMalformedTLV(t *testing.T) {
	if _, err := parseCanonical([]byte{tagPayload, 0, 5, 1}); !errors.Is(err, ErrCorruptLog) {
		t.Fatalf("truncated TLV: %v", err)
	}
	if _, err := decodeRecord(frame{magic: frameMagicReceipt, body: nil, tail: make([]byte, frameTailSize)}); !errors.Is(err, ErrCorruptLog) {
		t.Fatalf("wrong frame type: %v", err)
	}
	if _, err := decodeReceipt(frame{magic: frameMagicRecord, body: nil, tail: make([]byte, receiptTailSize)}); !errors.Is(err, ErrCorruptLog) {
		t.Fatalf("wrong receipt frame type: %v", err)
	}
	if _, err := loadReceipt(filepath.Join(t.TempDir(), "nope.dat")); !errors.Is(err, ErrNotExist) {
		t.Fatalf("missing receipt file: %v", err)
	}
}

// TestClosedWriterRejectsOperations 关闭后的写端拒绝追加与封段。
func TestClosedWriterRejectsOperations(t *testing.T) {
	dir := t.TempDir()
	w, err := Create(dir, newTestSeed(t))
	expectOK(t, err)
	expectOK(t, w.Close())
	if _, err := w.Append([]byte("x")); !errors.Is(err, ErrClosed) {
		t.Fatalf("append after close: %v", err)
	}
	if _, err := w.SealSegment(); !errors.Is(err, ErrClosed) {
		t.Fatalf("seal after close: %v", err)
	}
	if err := w.Close(); !errors.Is(err, ErrClosed) {
		t.Fatalf("double close: %v", err)
	}
}

// TestGenesisWithSpuriousPrevReceipt 第 0 段不允许存在前回执，否则链接断裂。
func TestGenesisWithSpuriousPrevReceipt(t *testing.T) {
	dir, genesis, receipts := buildThreeSegments(t)
	bundle, err := BundleFromGenesis(genesis, 3)
	expectOK(t, err)
	sd, err := ReadSegment(dir, 0)
	expectOK(t, err)
	// 即便传入的前回执本身合法，首段带前回执也属卷接错误。
	rep, err := NewVerifier(bundle).VerifySegment(sd, receipts[0], receipts[1])
	expectOK(t, err)
	if rep.Status != StatusSpliced || !errors.Is(rep.Reason, ErrLinkBroken) {
		t.Fatalf("spurious genesis prev: status=%v reason=%v", rep.Status, rep.Reason)
	}
}

// TestForgedNextKeyCommitment 回执中的下一段密钥承诺被改 -> 卷接。
func TestForgedNextKeyCommitment(t *testing.T) {
	dir, genesis, _ := buildThreeSegments(t)
	bundle, err := BundleFromGenesis(genesis, 3)
	expectOK(t, err)
	sd, err := ReadSegment(dir, 0)
	expectOK(t, err)
	seed0, err := bundle.Material(0)
	expectOK(t, err)

	forged := cloneSegment(sd)
	forged.Receipt.NextKeyCommit[0] ^= 0x0F
	// 用持有的时段 0 密钥重新签名，使回执 MAC 仍合法，从而走到承诺比对。
	forged.Receipt.Digest = digestBytes(receiptBody(forged.Receipt))
	forged.Receipt.Mac = macBytes(deriveReceiptKey(seed0.Seed), forged.Receipt.Digest)
	rep, err := NewVerifier(bundle).VerifySegment(forged, nil, nil)
	expectOK(t, err)
	if rep.Status != StatusSpliced {
		t.Fatalf("forged commitment: %v", rep.Status)
	}
}

// TestForeignNextReceiptSeedMismatch 目标段及其承诺均真实合法，但后继回执
// 来自另一条密钥链：后继 MAC 用异链材料无法通过，稳定归入卷接。
func TestForeignNextReceiptSeedMismatch(t *testing.T) {
	dir, genesis, receipts := buildThreeSegments(t)
	bundle, err := BundleFromGenesis(genesis, 4)
	expectOK(t, err)
	sd1, err := ReadSegment(dir, 1)
	expectOK(t, err)

	// 另一条独立密钥链，其“时段 2”材料与本链演进结果不同。
	foreignGenesis := newTestSeed(t)
	foreignBundle, err := BundleFromGenesis(foreignGenesis, 3)
	expectOK(t, err)
	foreignSeed2, err := foreignBundle.Material(2)
	expectOK(t, err)

	// 用异链时段 2 密钥签发一个后继回执，前向指针刻意指向真实回执摘要。
	fakeNext := &SealReceipt{
		SegmentIndex:     2,
		RecordCount:      1,
		LastRecordDigest: make([]byte, hashSize),
		PrevReceiptHash:  append([]byte(nil), receipts[1].Digest...),
		NextKeyCommit:    make([]byte, hashSize),
	}
	fakeNext.Digest = digestBytes(receiptBody(fakeNext))
	fakeNext.Mac = macBytes(deriveReceiptKey(foreignSeed2.Seed), fakeNext.Digest)

	// 用本链材料验证目标段，但后继回执是异链签发的 -> 后继认证失败。
	rep, err := NewVerifier(bundle).VerifySegment(sd1, receipts[0], fakeNext)
	expectOK(t, err)
	if rep.Status != StatusSpliced {
		t.Fatalf("foreign next seed: status=%v detail=%s", rep.Status, rep.Detail)
	}
}

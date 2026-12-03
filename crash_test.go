package segmentlog

import (
	"errors"
	"os"
	"testing"
)

// sealWithCrash 在指定故障点封段，返回崩溃前已持久化的回执内容。
func sealWithCrash(t *testing.T, dir string, genesis []byte, hook FaultHooks) *SealReceipt {
	t.Helper()
	w, err := Create(dir, genesis)
	expectOK(t, err)
	appendN(t, w, 3)
	w.SetFaultHooks(hook)
	if _, err := w.SealSegment(); !errors.Is(err, ErrSimulatedCrash) {
		t.Fatalf("expected simulated crash, got %v", err)
	}
	// 崩溃后写端实例必须失效，任何继续写入都被拒绝。
	if _, err := w.Append([]byte("dead")); !errors.Is(err, ErrClosed) {
		t.Fatalf("append after crash: %v", err)
	}
	rc, err := ReadReceipt(dir, 0)
	expectOK(t, err)
	return rc
}

// TestCrashAfterReceiptWritten 断电落在“回执已落盘、状态未安装”之间：
// 重开后必须复用同一回执恢复，而不是向已封段追加。
func TestCrashAfterReceiptWritten(t *testing.T) {
	dir := t.TempDir()
	genesis := newTestSeed(t)
	rc := sealWithCrash(t, dir, genesis, FaultHooks{CrashAfterReceipt: true})

	// 状态文件仍停留在第 0 段，旧密钥尚未从状态中演进（符合断电窗口定义）。
	stBefore := readStateFile(t, dir)
	if stBefore.SegmentIndex != 0 {
		t.Fatalf("state advanced before crash recovery: %d", stBefore.SegmentIndex)
	}

	w, err := Open(dir)
	expectOK(t, err)
	// 恢复后进入下一时段，起始凭证引用的是同一份回执。
	if w.SegmentIndex() != 1 || w.RecordCount() != 0 {
		t.Fatalf("recovery state: idx=%d count=%d", w.SegmentIndex(), w.RecordCount())
	}
	if !equalHash(w.CurrentStartCredential().PrevReceiptHash, rc.Digest) {
		t.Fatal("recovery did not resume from the same receipt")
	}
	// 内存与状态文件中都只剩演进后的新密钥。
	wantNext := evolveSeed(genesis)
	if !equalHash(w.seed, wantNext) {
		t.Fatal("recovered seed mismatch")
	}
	stAfter := readStateFile(t, dir)
	if !equalHash(stAfter.Seed, wantNext) || stAfter.SegmentIndex != 1 {
		t.Fatalf("recovered state wrong: %+v", stAfter)
	}

	// 已封段文件原封不动，新写入只进 segment-1.log。
	sd0, err := ReadSegment(dir, 0)
	expectOK(t, err)
	if len(sd0.Records) != 3 || sd0.Receipt == nil ||
		!equalHash(sd0.Receipt.Digest, rc.Digest) {
		t.Fatal("sealed segment altered during recovery")
	}
	rs := appendN(t, w, 2)
	for _, r := range rs {
		if r.SegmentIndex != 1 {
			t.Fatal("recovery appended into the sealed segment")
		}
	}
	expectOK(t, w.Close())

	// 再开一次，状态保持稳定，恢复是幂等的。
	w2, err := Open(dir)
	expectOK(t, err)
	if w2.SegmentIndex() != 1 || w2.RecordCount() != 2 {
		t.Fatalf("second open unstable: idx=%d count=%d", w2.SegmentIndex(), w2.RecordCount())
	}
	expectOK(t, w2.Close())
}

// TestCrashDuringStateWrite 断电落在状态原子写入过程中（rename 之前）：
// 回执已在、旧状态完好，重开走同一条恢复路径，结果必须完全一致。
func TestCrashDuringStateWrite(t *testing.T) {
	dir := t.TempDir()
	genesis := newTestSeed(t)
	rc := sealWithCrash(t, dir, genesis, FaultHooks{CrashDuringStateWrite: true})

	// rename 之前断电会留下状态 tmp 文件，Open 负责清理并走同一条恢复路径。
	if _, err := os.Stat(stateFilePath(dir) + stateTempSuffix); err != nil {
		t.Fatalf("expected stale tmp before open: %v", err)
	}
	w, err := Open(dir)
	expectOK(t, err)
	if w.SegmentIndex() != 1 {
		t.Fatalf("recovery idx = %d", w.SegmentIndex())
	}
	if !equalHash(w.CurrentStartCredential().PrevReceiptHash, rc.Digest) {
		t.Fatal("resumed receipt differs")
	}
	// 恢复写入完成后 tmp 不应残留。
	if _, err := os.Stat(stateFilePath(dir) + stateTempSuffix); !errors.Is(err, os.ErrNotExist) {
		t.Fatalf("stale tmp left after open: %v", err)
	}
	expectOK(t, w.Close())
}

// TestCrashBeforeReceipt 断电发生在回执写入之前：状态与日志都未封段，
// 重开后在原时段继续追加，不会凭空产生回执。
func TestCrashBeforeReceipt(t *testing.T) {
	dir := t.TempDir()
	genesis := newTestSeed(t)
	w, err := Create(dir, genesis)
	expectOK(t, err)
	rs := appendN(t, w, 2)
	expectOK(t, w.Close())

	// 不注入故障的正常路径重开。
	w2, err := Open(dir)
	expectOK(t, err)
	if w2.SegmentIndex() != 0 || w2.RecordCount() != 2 {
		t.Fatalf("reopen unsealed: idx=%d count=%d", w2.SegmentIndex(), w2.RecordCount())
	}
	r, err := w2.Append([]byte("continue"))
	expectOK(t, err)
	if r.Sequence != 3 || !equalHash(r.PrevDigest, rs[1].Digest) {
		t.Fatal("did not continue the unsealed segment")
	}
	if _, err := ReadReceipt(dir, 0); !errors.Is(err, ErrNotExist) {
		t.Fatalf("phantom receipt: %v", err)
	}
	expectOK(t, w2.Close())
}

// TestTornRecordFrame 模拟断电时最后一条记录只写了一半：
// 撕裂帧被截除，完整记录保留，段可继续追加并正常封存验证。
func TestTornRecordFrame(t *testing.T) {
	dir := t.TempDir()
	genesis := newTestSeed(t)
	w, err := Create(dir, genesis)
	expectOK(t, err)
	rs := appendN(t, w, 3)
	expectOK(t, w.Close())

	path := logPath(dir, 0)
	info, err := os.Stat(path)
	expectOK(t, err)
	// 截掉最后 17 个字节，制造帧尾撕裂（帧头仍完整但帧体/帧尾不完整）。
	tornSize := info.Size() - 17
	if tornSize <= 0 {
		t.Fatal("segment too small to tear")
	}
	expectOK(t, os.Truncate(path, tornSize))

	w2, err := Open(dir)
	expectOK(t, err)
	if w2.RecordCount() != 2 {
		t.Fatalf("torn frame not trimmed: count=%d", w2.RecordCount())
	}
	// 新记录必须链接到撕裂前最后一条完整记录。
	r, err := w2.Append([]byte("replacement"))
	expectOK(t, err)
	if !equalHash(r.PrevDigest, rs[1].Digest) {
		t.Fatal("chain did not anchor at last complete record")
	}
	rc, err := w2.SealSegment()
	expectOK(t, err)
	if rc.RecordCount != 3 {
		t.Fatalf("sealed count = %d", rc.RecordCount)
	}
	expectOK(t, w2.Close())

	// 验证员视角：修复并重新封段后的段应当完整通过。
	bundle, err := BundleFromGenesis(genesis, 2)
	expectOK(t, err)
	sd, err := ReadSegment(dir, 0)
	expectOK(t, err)
	rep, err := NewVerifier(bundle).VerifySegment(sd, nil, nil)
	expectOK(t, err)
	if rep.Status != StatusComplete {
		t.Fatalf("repaired segment status = %v (%s)", rep.Status, rep.Detail)
	}
}

// TestOpenRejectsTamperedSealedReceipt 恢复点上的回执若被篡改，拒绝打开。
func TestOpenRejectsTamperedSealedReceipt(t *testing.T) {
	dir := t.TempDir()
	genesis := newTestSeed(t)
	sealWithCrash(t, dir, genesis, FaultHooks{CrashAfterReceipt: true})

	path := receiptPath(dir, 0)
	raw, err := os.ReadFile(path)
	expectOK(t, err)
	// 翻转回执 MAC 的一个字节，使认证失败。
	raw[len(raw)-1] ^= 0xFF
	expectOK(t, os.WriteFile(path, raw, 0o600))

	if _, err := Open(dir); !errors.Is(err, ErrSpliced) {
		t.Fatalf("tampered recovery receipt: %v", err)
	}
}

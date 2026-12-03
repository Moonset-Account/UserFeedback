package segmentlog

import (
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"sync"
	"testing"
)

// TestCreateRejectsBadSeed 覆盖密钥材料的边界：长度不对或全零都拒绝。
func TestCreateRejectsBadSeed(t *testing.T) {
	dir := t.TempDir()
	if _, err := Create(filepath.Join(dir, "a"), make([]byte, hashSize-1)); !errors.Is(err, ErrInvalidSeed) {
		t.Fatalf("short seed: %v", err)
	}
	if _, err := Create(filepath.Join(dir, "b"), make([]byte, hashSize)); !errors.Is(err, ErrInvalidSeed) {
		t.Fatalf("zero seed: %v", err)
	}
}

// TestCreateIdempotence 非空目录不允许重复初始化。
func TestCreateIdempotence(t *testing.T) {
	dir := t.TempDir()
	w, err := Create(dir, newTestSeed(t))
	expectOK(t, err)
	expectOK(t, w.Close())
	if _, err := Create(dir, newTestSeed(t)); !errors.Is(err, ErrAlreadyInitialized) {
		t.Fatalf("re-create: %v", err)
	}
	if _, err := Open(filepath.Join(dir, "missing")); !errors.Is(err, ErrNotInitialized) {
		t.Fatalf("open missing: %v", err)
	}
}

// TestRecordBindingAndHashChain 验证每条记录绑定的四要素以及段内链接。
func TestRecordBindingAndHashChain(t *testing.T) {
	dir := t.TempDir()
	genesis := newTestSeed(t)
	w, err := Create(dir, genesis)
	expectOK(t, err)

	records := appendN(t, w, 4)
	// 序号从 1 连续，首条 PrevDigest 为全零，后续逐条链接。
	zero := make([]byte, hashSize)
	chain := zero
	recordKey := deriveRecordKey(genesis)
	for i, r := range records {
		if r.SegmentIndex != 0 || r.Sequence != uint64(i)+1 {
			t.Fatalf("binding mismatch: idx=%d seq=%d", r.SegmentIndex, r.Sequence)
		}
		if !equalHash(r.PrevDigest, chain) {
			t.Fatalf("record %d prev digest not chained", i)
		}
		if !equalHash(r.Digest, digestBytes(recordBody(r))) {
			t.Fatalf("record %d digest not over canonical body", i)
		}
		if !equalHash(r.Mac, macBytes(recordKey, r.Digest)) {
			t.Fatalf("record %d mac mismatch", i)
		}
		chain = append(chain[:0], r.Digest...)
	}
	if w.RecordCount() != 4 {
		t.Fatalf("count = %d", w.RecordCount())
	}
	expectOK(t, w.Close())
}

// TestSealEvolvesKeyAndDropsOldKey 是题面核心：封段后写端状态中不能保留旧密钥。
func TestSealEvolvesKeyAndDropsOldKey(t *testing.T) {
	dir := t.TempDir()
	genesis := newTestSeed(t)
	w, err := Create(dir, genesis)
	expectOK(t, err)
	appendN(t, w, 3)

	rc, err := w.SealSegment()
	expectOK(t, err)
	if rc.SegmentIndex != 0 || rc.RecordCount != 3 {
		t.Fatalf("unexpected receipt: %+v", rc)
	}

	// 1. 内存中的当前密钥必须是演进后的新密钥，旧 genesis 已被清零。
	wantNext := evolveSeed(genesis)
	if !equalHash(w.seed, wantNext) {
		t.Fatal("writer did not evolve to next seed")
	}
	if equalHash(w.seed, genesis) {
		t.Fatal("old seed still present in memory")
	}
	// 2. 状态文件只落盘新密钥，任何字节位置都找不到旧密钥。
	st := readStateFile(t, dir)
	if equalHash(st.Seed, genesis) {
		t.Fatal("old seed persisted in state file")
	}
	if !equalHash(st.Seed, wantNext) {
		t.Fatal("state file seed mismatch")
	}
	if st.SegmentIndex != 1 || st.NextSequence != 1 {
		t.Fatalf("state not advanced: %+v", st)
	}
	raw, err := os.ReadFile(stateFilePath(dir))
	expectOK(t, err)
	if containsBytes(raw, genesis) {
		t.Fatal("old seed bytes leaked anywhere in state file")
	}

	// 3. 新时段的起始凭证必须引用刚固定的封段回执。
	start := w.CurrentStartCredential()
	if !equalHash(start.PrevReceiptHash, rc.Digest) {
		t.Fatal("next segment does not reference sealed receipt")
	}
	if !equalHash(start.ExpectedCommitment, rc.NextKeyCommit) {
		t.Fatal("start credential commitment mismatch")
	}

	// 4. 不能向已封段追加：新记录必须落到 segment-1.log。
	more := appendN(t, w, 2)
	for _, r := range more {
		if r.SegmentIndex != 1 {
			t.Fatalf("new record written into sealed segment: %d", r.SegmentIndex)
		}
	}
	if !SegmentFileExists(dir, 0) || !SegmentFileExists(dir, 1) {
		t.Fatal("expected both segment files to exist")
	}
	// 旧段文件行数保持封段时的 3 条，没有被重新打开追加。
	sd0, err := ReadSegment(dir, 0)
	expectOK(t, err)
	if len(sd0.Records) != 3 {
		t.Fatalf("sealed segment changed: %d records", len(sd0.Records))
	}
	expectOK(t, w.Close())
}

// TestSealRejectsDoubleSeal 封段后写端自动进入下一时段；对同一时段的
// 重复封存必须被拒绝（同实例靠内存登记，重开后靠磁盘回执兜底）。
func TestSealRejectsDoubleSeal(t *testing.T) {
	dir := t.TempDir()
	w, err := Create(dir, newTestSeed(t))
	expectOK(t, err)
	appendN(t, w, 2)
	first, err := w.SealSegment()
	expectOK(t, err)
	// 封段后已处于下一时段，封存新时段是合法操作。
	second, err := w.SealSegment()
	expectOK(t, err)
	if second.SegmentIndex != first.SegmentIndex+1 {
		t.Fatalf("second receipt index = %d", second.SegmentIndex)
	}

	// 同一实例内白盒回退到已登记的时段 0：内存集合直接拦截，不触碰磁盘。
	w.mu.Lock()
	w.segmentIndex = 0
	w.mu.Unlock()
	if _, err := w.SealSegment(); !errors.Is(err, ErrAlreadySealed) {
		t.Fatalf("in-memory re-seal: %v", err)
	}
	expectOK(t, w.Close())

	// 重开后内存登记为空，但磁盘回执仍在，由 os.Stat 这道防线拦截。
	w2, err := Open(dir)
	expectOK(t, err)
	if w2.SegmentIndex() != 2 {
		t.Fatalf("unexpected segment index: %d", w2.SegmentIndex())
	}
	w2.mu.Lock()
	w2.segmentIndex = 1
	w2.mu.Unlock()
	if _, err := w2.SealSegment(); !errors.Is(err, ErrAlreadySealed) {
		t.Fatalf("on-disk re-seal: %v", err)
	}
	expectOK(t, w2.Close())
}

// TestReopenRebuildsState 正常关闭后重开，状态完全由磁盘重建，链继续可用。
func TestReopenRebuildsState(t *testing.T) {
	dir := t.TempDir()
	genesis := newTestSeed(t)
	w, err := Create(dir, genesis)
	expectOK(t, err)
	first := appendN(t, w, 3)
	rc, err := w.SealSegment()
	expectOK(t, err)
	second := appendN(t, w, 2)
	expectOK(t, w.Close())

	w2, err := Open(dir)
	expectOK(t, err)
	if w2.SegmentIndex() != 1 || w2.RecordCount() != 2 {
		t.Fatalf("rebuilt state wrong: idx=%d count=%d", w2.SegmentIndex(), w2.RecordCount())
	}
	// 重开后追加的记录序号必须接续，且摘要链接到重开前的最后一条。
	r, err := w2.Append([]byte("after-reopen"))
	expectOK(t, err)
	if r.Sequence != 3 || !equalHash(r.PrevDigest, second[1].Digest) {
		t.Fatal("reopen did not preserve chain position")
	}
	// 起始凭证仍引用同一个回执摘要。
	if !equalHash(w2.CurrentStartCredential().PrevReceiptHash, rc.Digest) {
		t.Fatal("receipt reference lost on reopen")
	}
	expectOK(t, w2.Close())

	// 已封段重放内容与首次写入逐条一致。
	sd0, err := ReadSegment(dir, 0)
	expectOK(t, err)
	for i, r := range sd0.Records {
		if !equalHash(r.Digest, first[i].Digest) {
			t.Fatalf("sealed record %d changed on disk", i)
		}
	}
}

// TestReopenMidSegment 未封段重开：未封存的当前段也能重放并继续。
func TestReopenMidSegment(t *testing.T) {
	dir := t.TempDir()
	w, err := Create(dir, newTestSeed(t))
	expectOK(t, err)
	rs := appendN(t, w, 2)
	expectOK(t, w.Close())

	w2, err := Open(dir)
	expectOK(t, err)
	if w2.SegmentIndex() != 0 || w2.RecordCount() != 2 {
		t.Fatalf("mid-segment reopen: idx=%d count=%d", w2.SegmentIndex(), w2.RecordCount())
	}
	r, err := w2.Append([]byte("third"))
	expectOK(t, err)
	if r.Sequence != 3 || !equalHash(r.PrevDigest, rs[1].Digest) {
		t.Fatal("chain not continued mid-segment")
	}
	expectOK(t, w2.Close())
}

// TestEmptySegment 允许封存 0 条记录的空段，末尾摘要为全零，下一段照常链接。
func TestEmptySegment(t *testing.T) {
	dir := t.TempDir()
	genesis := newTestSeed(t)
	w, err := Create(dir, genesis)
	expectOK(t, err)
	rc, err := w.SealSegment()
	expectOK(t, err)
	if rc.RecordCount != 0 || !isZeroHash(rc.LastRecordDigest) {
		t.Fatalf("empty receipt wrong: %+v", rc)
	}
	if w.SegmentIndex() != 1 || w.RecordCount() != 0 {
		t.Fatal("state did not advance past empty segment")
	}
	rs := appendN(t, w, 1)
	if rs[0].Sequence != 1 || rs[0].SegmentIndex != 1 {
		t.Fatal("append after empty segment wrong")
	}
	expectOK(t, w.Close())

	w2, err := Open(dir)
	expectOK(t, err)
	if w2.SegmentIndex() != 1 {
		t.Fatalf("reopen after empty segment: %d", w2.SegmentIndex())
	}
	expectOK(t, w2.Close())
}

// TestPayloadSizeLimit 超过上限的载荷被拒绝。
func TestPayloadSizeLimit(t *testing.T) {
	dir := t.TempDir()
	w, err := Create(dir, newTestSeed(t))
	expectOK(t, err)
	defer w.Close()
	if _, err := w.Append(make([]byte, maxPayloadSize+1)); !errors.Is(err, ErrPayloadTooLarge) {
		t.Fatalf("oversize: %v", err)
	}
	// 边界值允许写入。
	_, err = w.Append(make([]byte, maxPayloadSize))
	expectOK(t, err)
}

// TestConcurrentAppend 并发追加仍然产生连续无缺口的段内序号。
func TestConcurrentAppend(t *testing.T) {
	dir := t.TempDir()
	w, err := Create(dir, newTestSeed(t))
	expectOK(t, err)
	const goroutines, perG = 8, 25
	var wg sync.WaitGroup
	errs := make(chan error, goroutines*perG)
	for g := 0; g < goroutines; g++ {
		wg.Add(1)
		go func(g int) {
			defer wg.Done()
			for i := 0; i < perG; i++ {
				if _, err := w.Append([]byte(fmt.Sprintf("g%d-i%d", g, i))); err != nil {
					errs <- err
				}
			}
		}(g)
	}
	wg.Wait()
	close(errs)
	for err := range errs {
		t.Fatalf("concurrent append: %v", err)
	}
	if w.RecordCount() != goroutines*perG {
		t.Fatalf("count = %d want %d", w.RecordCount(), goroutines*perG)
	}
	expectOK(t, w.Close())

	// 重开放射重放：序号必须 1..N 连续且摘要链完整，Open 内部会强校验。
	w2, err := Open(dir)
	expectOK(t, err)
	if w2.RecordCount() != goroutines*perG {
		t.Fatalf("replayed count = %d", w2.RecordCount())
	}
	expectOK(t, w2.Close())
}

// containsBytes 在 raw 中查找子串 needle，用于确认旧密钥没有任何残留。
func containsBytes(raw, needle []byte) bool {
	if len(needle) == 0 || len(raw) < len(needle) {
		return false
	}
	for i := 0; i+len(needle) <= len(raw); i++ {
		match := true
		for j := range needle {
			if raw[i+j] != needle[j] {
				match = false
				break
			}
		}
		if match {
			return true
		}
	}
	return false
}

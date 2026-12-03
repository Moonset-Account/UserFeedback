package segmentlog

import (
	"errors"
	"os"
	"testing"
)

// buildThreeSegments 构造 3 个已封时段，返回目录、创世密钥与各回执。
func buildThreeSegments(t *testing.T) (string, []byte, []*SealReceipt) {
	t.Helper()
	dir := t.TempDir()
	genesis := newTestSeed(t)
	w, err := Create(dir, genesis)
	expectOK(t, err)
	receipts := make([]*SealReceipt, 3)
	counts := []int{3, 2, 4}
	for i, n := range counts {
		appendN(t, w, n)
		rc, err := w.SealSegment()
		expectOK(t, err)
		receipts[i] = rc
	}
	expectOK(t, w.Close())
	return dir, genesis, receipts
}

// TestVerifyAllComplete 多时段链上每一段都应判为完整，首段/中段/尾段覆盖不同邻接形态。
func TestVerifyAllComplete(t *testing.T) {
	dir, genesis, receipts := buildThreeSegments(t)
	bundle, err := BundleFromGenesis(genesis, 3)
	expectOK(t, err)
	v := NewVerifier(bundle)

	cases := []struct {
		index uint64
		prev  *SealReceipt
		next  *SealReceipt
	}{
		{0, nil, receipts[1]},
		{1, receipts[0], receipts[2]},
		{2, receipts[1], nil},
	}
	for _, tc := range cases {
		sd, err := ReadSegment(dir, tc.index)
		expectOK(t, err)
		rep, err := v.VerifySegment(sd, tc.prev, tc.next)
		expectOK(t, err)
		if rep.Status != StatusComplete || rep.RecordCount != rep.Expected {
			t.Fatalf("segment %d: status=%v reason=%v detail=%s",
				tc.index, rep.Status, rep.Reason, rep.Detail)
		}
	}
}

// TestVerifyGenesisNeedsNoAdjacency 第 0 段在没有任何邻接回执时也能独立验真。
func TestVerifyGenesisNeedsNoAdjacency(t *testing.T) {
	dir, genesis, _ := buildThreeSegments(t)
	bundle, err := BundleFromGenesis(genesis, 3)
	expectOK(t, err)
	sd, err := ReadSegment(dir, 0)
	expectOK(t, err)
	rep, err := NewVerifier(bundle).VerifySegment(sd, nil, nil)
	expectOK(t, err)
	if rep.Status != StatusComplete {
		t.Fatalf("genesis standalone: %v %s", rep.Status, rep.Detail)
	}
}

// TestRepeatedVerificationKeepsMaterial 同一验证员重复验证同一时段：
// 内部密钥清零只能作用于本地副本，材料包中的长期材料必须保持可用。
func TestRepeatedVerificationKeepsMaterial(t *testing.T) {
	dir, genesis, _ := buildThreeSegments(t)
	bundle, err := BundleFromGenesis(genesis, 3)
	expectOK(t, err)
	wantSeed, err := bundle.Material(0)
	expectOK(t, err)
	v := NewVerifier(bundle)
	sd, err := ReadSegment(dir, 0)
	expectOK(t, err)
	for i := 0; i < 3; i++ {
		rep, err := v.VerifySegment(sd, nil, nil)
		expectOK(t, err)
		if rep.Status != StatusComplete {
			t.Fatalf("repeat %d: %v %s", i, rep.Status, rep.Detail)
		}
	}
	gotSeed, err := bundle.Material(0)
	expectOK(t, err)
	if !equalHash(gotSeed.Seed, wantSeed.Seed) || isZeroHash(gotSeed.Seed) {
		t.Fatal("bundle material was zeroized by verification")
	}
}

// TestVerifyTruncation 截去尾部记录必须判为 StatusTruncated，而不是卷接。
func TestVerifyTruncation(t *testing.T) {
	dir, genesis, receipts := buildThreeSegments(t)
	bundle, err := BundleFromGenesis(genesis, 3)
	expectOK(t, err)

	sd, err := ReadSegment(dir, 2)
	expectOK(t, err)
	// 物理截去最后一条记录（回执仍声明 4 条）。
	sd.Records = sd.Records[:3]
	rep, err := NewVerifier(bundle).VerifySegment(sd, receipts[1], nil)
	expectOK(t, err)
	if rep.Status != StatusTruncated || !errors.Is(rep.Reason, ErrTruncated) {
		t.Fatalf("truncation: status=%v reason=%v", rep.Status, rep.Reason)
	}
	if rep.Expected != 4 || rep.RecordCount != 3 {
		t.Fatalf("truncation counts: got=%d want=%d", rep.RecordCount, rep.Expected)
	}

	// 只截剩 1 条也同样判截尾。
	sd2, err := ReadSegment(dir, 2)
	expectOK(t, err)
	sd2.Records = sd2.Records[:1]
	rep2, err := NewVerifier(bundle).VerifySegment(sd2, receipts[1], nil)
	expectOK(t, err)
	if rep2.Status != StatusTruncated {
		t.Fatalf("heavy truncation: %v", rep2.Status)
	}
}

// TestVerifyTornTail 尾部撕裂帧独立呈现为截尾结论。
func TestVerifyTornTail(t *testing.T) {
	dir, genesis, receipts := buildThreeSegments(t)
	// 已封段不能重新打开追加，直接在段日志末尾追加半个帧模拟撕裂。
	path := logPath(dir, 2)
	garbage := append([]byte(frameMagicRecord), 0, 0, 0, 40, 1, 2, 3)
	expectOK(t, appendToFile(path, garbage))

	bundle, err := BundleFromGenesis(genesis, 3)
	expectOK(t, err)
	sd, err := ReadSegment(dir, 2)
	expectOK(t, err)
	if !sd.TornTail {
		t.Fatal("expected torn tail flag")
	}
	rep, err := NewVerifier(bundle).VerifySegment(sd, receipts[1], nil)
	expectOK(t, err)
	if rep.Status != StatusTruncated {
		t.Fatalf("torn tail: %v", rep.Status)
	}
}

// TestVerifySpliceVariants 各类前后卷接与篡改必须判为 StatusSpliced。
func TestVerifySpliceVariants(t *testing.T) {
	dir, genesis, receipts := buildThreeSegments(t)
	otherGenesis := newTestSeed(t)
	otherDir := t.TempDir()
	ow, err := Create(otherDir, otherGenesis)
	expectOK(t, err)
	appendN(t, ow, 2)
	otherReceipt0, err := ow.SealSegment()
	expectOK(t, err)
	expectOK(t, ow.Close())

	bundle, err := BundleFromGenesis(genesis, 4)
	expectOK(t, err)
	otherBundle, err := BundleFromGenesis(otherGenesis, 2)
	expectOK(t, err)
	v := NewVerifier(bundle)

	// 1. 篡改载荷但保留旧摘要：重算摘要不一致 -> 卷接。
	sd, err := ReadSegment(dir, 0)
	expectOK(t, err)
	tampered := cloneSegment(sd)
	tampered.Records[0].Payload[0] ^= 0x01
	rep, err := v.VerifySegment(tampered, nil, receipts[1])
	expectOK(t, err)
	if rep.Status != StatusSpliced {
		t.Fatalf("payload tamper: %v %s", rep.Status, rep.Detail)
	}

	// 2. 删除中间记录制造序号缺口与断链 -> 卷接。
	gapped := cloneSegment(sd)
	gapped.Records = append(gapped.Records[:1], gapped.Records[2:]...)
	rep, err = v.VerifySegment(gapped, nil, receipts[1])
	expectOK(t, err)
	if rep.Status != StatusSpliced {
		t.Fatalf("gap splice: %v", rep.Status)
	}

	// 3. 伪造记录 MAC -> 卷接。
	badMac := cloneSegment(sd)
	badMac.Records[1].Mac[0] ^= 0xAA
	rep, err = v.VerifySegment(badMac, nil, receipts[1])
	expectOK(t, err)
	if rep.Status != StatusSpliced {
		t.Fatalf("mac forgery: %v", rep.Status)
	}

	// 4. 替换回执但 MAC 不合法 -> 卷接。
	badReceipt := cloneSegment(sd)
	badReceipt.Receipt.RecordCount = 99
	rep, err = v.VerifySegment(badReceipt, nil, receipts[1])
	expectOK(t, err)
	if rep.Status != StatusSpliced {
		t.Fatalf("forged receipt: %v", rep.Status)
	}

	// 5. 前回执引用对不上（传入另一条链的回执）-> 链接断裂，归类卷接。
	rep, err = v.VerifySegment(sd, otherReceipt0, receipts[1])
	expectOK(t, err)
	if rep.Status != StatusSpliced || !errors.Is(rep.Reason, ErrLinkBroken) {
		t.Fatalf("foreign prev receipt: status=%v reason=%v", rep.Status, rep.Reason)
	}

	// 6. 用错误材料包验证（另一条链的密钥），回执 MAC 失败 -> 卷接。
	rep, err = NewVerifier(otherBundle).VerifySegment(cloneSegment(sd), nil, nil)
	expectOK(t, err)
	if rep.Status != StatusSpliced {
		t.Fatalf("wrong bundle: %v", rep.Status)
	}

	// 7. 后继回执本身认证合法、但前向指针被改 -> 链接断裂。
	//    用持有的时段 2 密钥重新签名，确保能通过回执认证、走到指针比对。
	sd1, err := ReadSegment(dir, 1)
	expectOK(t, err)
	seed2, err := bundle.Material(2)
	expectOK(t, err)
	brokenNext := *receipts[2]
	brokenNext.PrevReceiptHash = make([]byte, hashSize)
	brokenNext.Digest = digestBytes(receiptBody(&brokenNext))
	brokenNext.Mac = macBytes(deriveReceiptKey(seed2.Seed), brokenNext.Digest)
	rep, err = v.VerifySegment(sd1, receipts[0], &brokenNext)
	expectOK(t, err)
	if rep.Status != StatusSpliced || !errors.Is(rep.Reason, ErrLinkBroken) {
		t.Fatalf("broken next pointer: status=%v reason=%v", rep.Status, rep.Reason)
	}

	// 8. 非首段缺少可信前回执 -> 无法确认前向链接。
	rep, err = v.VerifySegment(sd1, nil, receipts[2])
	expectOK(t, err)
	if rep.Status != StatusSpliced || !errors.Is(rep.Reason, ErrLinkBroken) {
		t.Fatalf("missing prev: status=%v reason=%v", rep.Status, rep.Reason)
	}

	// 9. 向已封段多塞一条记录（重放/追加）-> 条数超出，判卷接。
	overfilled := cloneSegment(sd)
	extra := *sd.Records[len(sd.Records)-1]
	extra.Sequence = uint64(len(sd.Records) + 1)
	overfilled.Records = append(overfilled.Records, &extra)
	rep, err = v.VerifySegment(overfilled, nil, receipts[1])
	expectOK(t, err)
	if rep.Status != StatusSpliced {
		t.Fatalf("overfilled sealed segment: %v", rep.Status)
	}

	// 10. 缺少对应时段材料属于用法错误，返回 error 而非报告。
	smallBundle, err := BundleFromGenesis(genesis, 1)
	expectOK(t, err)
	if _, err = NewVerifier(smallBundle).VerifySegment(sd1, receipts[0], receipts[2]); !errors.Is(err, ErrMaterialMissing) {
		t.Fatalf("missing material: %v", err)
	}
}

// TestVerifyUnsealedSegment 没有回执的段无法封存验真，单独给出未封段结论。
func TestVerifyUnsealedSegment(t *testing.T) {
	dir := t.TempDir()
	genesis := newTestSeed(t)
	w, err := Create(dir, genesis)
	expectOK(t, err)
	appendN(t, w, 2)
	expectOK(t, w.Close())

	bundle, err := BundleFromGenesis(genesis, 1)
	expectOK(t, err)
	sd, err := ReadSegment(dir, 0)
	expectOK(t, err)
	rep, err := NewVerifier(bundle).VerifySegment(sd, nil, nil)
	expectOK(t, err)
	if rep.Status != StatusSpliced || !errors.Is(rep.Reason, ErrUnsealed) {
		t.Fatalf("unsealed: status=%v reason=%v", rep.Status, rep.Reason)
	}
}

// TestReceiptChainAcrossSegments 验证跨段回执摘要链与密钥承诺逐环咬合。
func TestReceiptChainAcrossSegments(t *testing.T) {
	_, genesis, receipts := buildThreeSegments(t)
	zero := make([]byte, hashSize)
	seed := append([]byte(nil), genesis...)
	for i, rc := range receipts {
		// 前回执链接。
		wantPrev := zero
		if i > 0 {
			wantPrev = receipts[i-1].Digest
		}
		if !equalHash(rc.PrevReceiptHash, wantPrev) {
			t.Fatalf("segment %d receipt chain broken", i)
		}
		// 下一时段密钥承诺与真实演进结果一致。
		nextSeed := evolveSeed(seed)
		if !equalHash(rc.NextKeyCommit, keyCommitment(nextSeed)) {
			t.Fatalf("segment %d key commitment broken", i)
		}
		zeroBytes(seed)
		seed = nextSeed
	}
}

// appendToFile 测试辅助：向文件末尾追加原始字节。
func appendToFile(path string, data []byte) error {
	f, err := os.OpenFile(path, os.O_APPEND|os.O_WRONLY, 0o600)
	if err != nil {
		return err
	}
	defer f.Close()
	_, err = f.Write(data)
	return err
}

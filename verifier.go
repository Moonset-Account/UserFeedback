package segmentlog

import (
	"errors"
)

// VerificationStatus 是验证结论的分类，对应题面要求的三种可区分情形。
type VerificationStatus int

const (
	// StatusComplete 段完整：记录条数、末尾摘要、前后链接全部吻合。
	StatusComplete VerificationStatus = iota
	// StatusTruncated 尾部被截去：现存有效记录少于回执固定条数，或尾部撕裂。
	StatusTruncated
	// StatusSpliced 卷接/篡改：MAC、摘要链、密钥承诺或前后回执链接错误。
	StatusSpliced
)

// SegmentMaterial 是验证员离线持有的单个时段验证材料，
// 可由创世密钥经单向演进确定性派生，无需在线联系写端。
type SegmentMaterial struct {
	SegmentIndex uint64
	Seed         []byte
}

// MaterialBundle 是覆盖若干连续时段的验证材料包。
type MaterialBundle struct {
	materials map[uint64]*SegmentMaterial
}

// BundleFromGenesis 从 32 字节创世密钥派生时段 [0, segmentCount) 的材料。
// 写端与验证员使用相同的单向演进函数，因此离线即可独立生成。
func BundleFromGenesis(genesisSeed []byte, segmentCount uint64) (*MaterialBundle, error) {
	if len(genesisSeed) != hashSize || isZeroHash(genesisSeed) {
		return nil, ErrInvalidSeed
	}
	if segmentCount == 0 {
		return &MaterialBundle{materials: map[uint64]*SegmentMaterial{}}, nil
	}
	b := &MaterialBundle{materials: make(map[uint64]*SegmentMaterial, segmentCount)}
	seed := append([]byte(nil), genesisSeed...)
	for i := uint64(0); i < segmentCount; i++ {
		b.materials[i] = &SegmentMaterial{
			SegmentIndex: i,
			Seed:         append([]byte(nil), seed...),
		}
		seed = evolveSeed(seed)
	}
	zeroBytes(seed)
	return b, nil
}

// Material 返回某一时段材料的独立副本；不存在时返回 ErrMaterialMissing。
func (b *MaterialBundle) Material(segmentIndex uint64) (*SegmentMaterial, error) {
	m, ok := b.materials[segmentIndex]
	if !ok {
		return nil, ErrMaterialMissing
	}
	return &SegmentMaterial{
		SegmentIndex: m.SegmentIndex,
		Seed:         append([]byte(nil), m.Seed...),
	}, nil
}

// Count 返回材料包覆盖的时段数量。
func (b *MaterialBundle) Count() int { return len(b.materials) }

// VerificationReport 是一次离线验证的结构化结论。
type VerificationReport struct {
	Status       VerificationStatus
	SegmentIndex uint64
	RecordCount  uint64 // 现存有效记录数
	Expected     uint64 // 回执固定的记录条数
	Reason       error  // 指向 ErrSpliced / ErrTruncated / ErrLinkBroken 等哨兵
	Detail       string // 人类可读的判定说明
}

// Verifier 是持有离线材料包的验证员。
type Verifier struct {
	bundle *MaterialBundle
}

// NewVerifier 用材料包构造验证员。
func NewVerifier(bundle *MaterialBundle) *Verifier {
	return &Verifier{bundle: bundle}
}

// VerifySegment 对单独拿到的一段数据做离线验证。
//
// prev / next 是可信的相邻时段封段回执（由可信渠道获得）：
//   - 第 0 段允许两者均为 nil（prev 必须为 nil）；
//   - 中间时段必须提供 prev；存在后继时段时提供 next；
//   - 传入的可信回执会先用对应时段材料重新认证，防止假回执参与链接。
//
// 数据层面的任何问题都通过 VerificationReport.Status 区分；
// 只有用法错误（nil 入参、缺少材料）才返回非 nil 的 error。
func (v *Verifier) VerifySegment(seg *SegmentData, prev, next *SealReceipt) (*VerificationReport, error) {
	if seg == nil || v == nil || v.bundle == nil {
		return nil, errors.New("segmentlog: nil verifier or segment")
	}
	rep := &VerificationReport{SegmentIndex: seg.SegmentIndex}

	// 1. 未封段无法给出“完整/截尾/卷接”结论。
	rc := seg.Receipt
	if rc == nil {
		rep.Status = StatusSpliced
		rep.Reason = ErrUnsealed
		rep.Detail = "segment has no seal receipt"
		return rep, nil
	}
	mat, err := v.bundle.Material(seg.SegmentIndex)
	if err != nil {
		return nil, err
	}
	// 使用本地拷贝并在返回前清零，避免擦除材料包内部的长期密钥。
	seed := append([]byte(nil), mat.Seed...)
	defer zeroBytes(seed)

	// 2. 认证目标段回执。
	if err := authenticateReceipt(rc, seg.SegmentIndex, seed); err != nil {
		return v.spliced(rep, "target receipt authentication failed", err)
	}

	// 3. 认证并核对可信的前后回执链接。
	if err := v.checkAdjacent(seg.SegmentIndex, rc, seed, prev, next); err != nil {
		return v.spliced(rep, "adjacent receipt linkage failed", err)
	}

	// 4. 重放记录链：序号连续、摘要链接、记录 MAC、载荷摘要全部核对。
	chain := make([]byte, hashSize)
	for i, r := range seg.Records {
		if r.SegmentIndex != seg.SegmentIndex {
			return v.spliced(rep, "record bound to a different segment", ErrSpliced)
		}
		if r.Sequence != uint64(i)+1 {
			return v.spliced(rep, "record sequence gap or reorder", ErrSpliced)
		}
		if !equalHash(r.PrevDigest, chain) {
			return v.spliced(rep, "record digest chain broken", ErrSpliced)
		}
		if !equalHash(r.Digest, digestBytes(recordBody(r))) {
			return v.spliced(rep, "record payload digest mismatch", ErrSpliced)
		}
		if !equalHash(r.Mac, macBytes(deriveRecordKey(seed), r.Digest)) {
			return v.spliced(rep, "record MAC verification failed", ErrSpliced)
		}
		chain = append(chain[:0], r.Digest...)
	}
	rep.RecordCount = uint64(len(seg.Records))
	rep.Expected = rc.RecordCount

	// 5. 固定条数核对：缺记录即“被截去尾部”；尾部撕裂优先报截尾。
	if seg.TornTail {
		rep.Status = StatusTruncated
		rep.Reason = ErrTruncated
		rep.Detail = "torn partial frame at segment end"
		return rep, nil
	}
	if rep.RecordCount < rep.Expected {
		rep.Status = StatusTruncated
		rep.Reason = ErrTruncated
		rep.Detail = "record count smaller than sealed count"
		return rep, nil
	}
	if rep.RecordCount > rep.Expected {
		// 已封段不允许追加：多出的记录只能是向已封段卷接/重放。
		return v.spliced(rep, "more records than sealed count", ErrSpliced)
	}

	// 6. 末尾摘要必须与回执固定值一致，否则记录集被整体替换。
	wantLast := make([]byte, hashSize)
	if len(seg.Records) > 0 {
		wantLast = seg.Records[len(seg.Records)-1].Digest
	}
	if !equalHash(wantLast, rc.LastRecordDigest) {
		return v.spliced(rep, "last record digest does not match receipt", ErrSpliced)
	}

	rep.Status = StatusComplete
	rep.Reason = nil
	rep.Detail = "segment complete and linkage verified"
	return rep, nil
}

// checkAdjacent 验证前后回执的可信性及三向链接关系。
// curSeed 是目标时段材料中的密钥副本，函数结束时清零演进得到的临时密钥。
func (v *Verifier) checkAdjacent(index uint64, rc *SealReceipt, curSeed []byte, prev, next *SealReceipt) error {
	if index == 0 {
		if prev != nil {
			return ErrLinkBroken
		}
		if !isZeroHash(rc.PrevReceiptHash) {
			return ErrLinkBroken
		}
	} else {
		if prev == nil {
			// 非首段缺少可信前回执，无法确认前向链接。
			return ErrLinkBroken
		}
		prevMat, err := v.bundle.Material(index - 1)
		if err != nil {
			return err
		}
		if err := authenticateReceipt(prev, index-1, prevMat.Seed); err != nil {
			return err
		}
		if !equalHash(rc.PrevReceiptHash, prev.Digest) {
			return ErrLinkBroken
		}
	}

	// 验证下一时段密钥承诺与单向演进链自洽。
	nextSeed := evolveSeed(append([]byte(nil), curSeed...))
	defer zeroBytes(nextSeed)
	if !equalHash(rc.NextKeyCommit, keyCommitment(nextSeed)) {
		return ErrSpliced
	}

	if next != nil {
		nextMat, err := v.bundle.Material(index + 1)
		if err != nil {
			return err
		}
		if err := authenticateReceipt(next, index+1, nextMat.Seed); err != nil {
			return err
		}
		if !equalHash(next.PrevReceiptHash, rc.Digest) {
			return ErrLinkBroken
		}
		// 把别的链上的时段卷接进来时，后继密钥无法与承诺匹配。
		if !equalHash(nextMat.Seed, nextSeed) {
			return ErrSpliced
		}
	}
	return nil
}

// authenticateReceipt 用指定时段材料重新计算回执摘要与 MAC。
func authenticateReceipt(rc *SealReceipt, wantIndex uint64, seed []byte) error {
	if rc.SegmentIndex != wantIndex {
		return ErrLinkBroken
	}
	if len(rc.LastRecordDigest) != hashSize || len(rc.PrevReceiptHash) != hashSize ||
		len(rc.NextKeyCommit) != hashSize || len(rc.Digest) != hashSize || len(rc.Mac) != hashSize {
		return ErrSpliced
	}
	wantDigest := digestBytes(receiptBody(rc))
	if !equalHash(rc.Digest, wantDigest) {
		return ErrSpliced
	}
	if !equalHash(rc.Mac, macBytes(deriveReceiptKey(seed), rc.Digest)) {
		return ErrSpliced
	}
	return nil
}

func (v *Verifier) spliced(rep *VerificationReport, detail string, reason error) (*VerificationReport, error) {
	rep.Status = StatusSpliced
	rep.Reason = reason
	rep.Detail = detail
	return rep, nil
}

package segmentlog

import (
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"sync"
)

// stateVersion 是写端状态文件的格式版本。
const stateVersion = 1

// writerStateJSON 是写端状态文件的磁盘表示。
// 注意：文件中只保留当前时段的 seed，已封时段的旧密钥绝不落盘保留。
type writerStateJSON struct {
	Version                  int    `json:"version"`
	SegmentIndex             uint64 `json:"segment_index"`
	NextSequence             uint64 `json:"next_sequence"`
	LastRecordDigest         []byte `json:"last_record_digest"`
	Seed                     []byte `json:"seed"`
	StartPrevReceiptHash     []byte `json:"start_prev_receipt_hash"`
	StartExpectedCommitment  []byte `json:"start_expected_commitment"`
}

// FaultHooks 是断电故障注入点，仅用于测试“回执已写、状态未装”窗口。
// 生产代码应保持零值（不注入任何故障）。
type FaultHooks struct {
	// CrashAfterReceipt 在封段回执已原子落盘后、安装下一段状态前模拟断电。
	CrashAfterReceipt bool
	// CrashDuringStateWrite 在下一段状态原子写入过程中（rename 之前）模拟断电。
	CrashDuringStateWrite bool
}

// Writer 是分段日志写端。单进程使用，内部用互斥锁保证方法串行。
type Writer struct {
	mu     sync.Mutex
	dir    string
	closed bool

	segmentIndex uint64
	nextSequence uint64
	lastDigest   []byte // 当前时段最后一条记录摘要；空时段为全零
	seed         []byte // 当前时段密钥；封段演进后旧值清零
	start        StartCredential

	logFile *os.File // 当前时段日志句柄，懒打开
	hooks   FaultHooks

	// sealedIndexes 记录本写端实例已经封存过的时段号。
	// 封段成功后内存段号立即前进，仅靠磁盘文件检查会把“重复封旧段”
	// 误判成“封存新的空段”，因此必须在内存中显式登记。
	sealedIndexes map[uint64]struct{}
}

// Create 在空目录中初始化写端，genesisSeed 是第 0 时段的 32 字节密钥。
func Create(dir string, genesisSeed []byte) (*Writer, error) {
	if len(genesisSeed) != hashSize {
		return nil, ErrInvalidSeed
	}
	if isZeroHash(genesisSeed) {
		return nil, ErrInvalidSeed
	}
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return nil, err
	}
	entries, err := os.ReadDir(dir)
	if err != nil {
		return nil, err
	}
	if len(entries) != 0 {
		return nil, ErrAlreadyInitialized
	}
	w := &Writer{
		dir:           dir,
		segmentIndex:  0,
		nextSequence:  1,
		lastDigest:    make([]byte, hashSize),
		seed:          append([]byte(nil), genesisSeed...),
		sealedIndexes: map[uint64]struct{}{},
		start: StartCredential{
			PrevReceiptHash:    make([]byte, hashSize),
			ExpectedCommitment: make([]byte, hashSize),
		},
	}
	if err := w.persistState(false); err != nil {
		return nil, err
	}
	return w, nil
}

// Open 重新打开写端目录并重建状态：
//   - 重放当前时段全部记录，核对序号、摘要链与 MAC；
//   - 撕裂的尾部帧被截除；
//   - 若发现当前时段回执已存在而状态仍旧（断电窗口），幂等恢复到下一时段，
//     复用同一份回执，不会向已封段追加任何记录。
func Open(dir string) (*Writer, error) {
	statePath := stateFilePath(dir)
	data, err := os.ReadFile(statePath)
	if err != nil {
		if errors.Is(err, os.ErrNotExist) {
			return nil, ErrNotInitialized
		}
		return nil, err
	}
	var st writerStateJSON
	if err := json.Unmarshal(data, &st); err != nil {
		return nil, ErrCorruptState
	}
	if st.Version != stateVersion || len(st.Seed) != hashSize ||
		len(st.LastRecordDigest) != hashSize ||
		len(st.StartPrevReceiptHash) != hashSize ||
		len(st.StartExpectedCommitment) != hashSize ||
		st.NextSequence == 0 {
		return nil, ErrCorruptState
	}
	if err := cleanupTempFiles(dir); err != nil {
		return nil, err
	}
	w := &Writer{
		dir:           dir,
		segmentIndex:  st.SegmentIndex,
		nextSequence:  st.NextSequence,
		lastDigest:    append([]byte(nil), st.LastRecordDigest...),
		seed:          append([]byte(nil), st.Seed...),
		sealedIndexes: map[uint64]struct{}{},
		start: StartCredential{
			PrevReceiptHash:    append([]byte(nil), st.StartPrevReceiptHash...),
			ExpectedCommitment: append([]byte(nil), st.StartExpectedCommitment...),
		},
	}

	// 1. 重放当前时段日志。
	//    状态文件中的序号/末尾摘要只是检查点（Append 不重写状态），
	//    当前时段的权威状态一律由日志重放重建。
	recordKey := deriveRecordKey(w.seed)
	frames, validBytes, torn, err := readFrames(logPath(dir, w.segmentIndex))
	var replayed []*Record
	switch {
	case err == nil:
		replayed, err = decodeAndVerifyFrames(frames, w.segmentIndex, recordKey)
		if err != nil {
			return nil, err
		}
		if torn {
			// 截除断电时写了一半的帧；已完整帧全部保留。
			if err := truncateFile(logPath(dir, w.segmentIndex), validBytes); err != nil {
				return nil, err
			}
		}
		w.nextSequence = uint64(len(replayed)) + 1
		w.lastDigest = make([]byte, hashSize)
		if len(replayed) > 0 {
			w.lastDigest = append([]byte(nil), replayed[len(replayed)-1].Digest...)
		}
	case errors.Is(err, ErrNotExist):
		// 新时段尚未产生任何记录：保持序号 1、全零末尾摘要。
		w.nextSequence = 1
		w.lastDigest = make([]byte, hashSize)
	default:
		return nil, err
	}

	// 2. 检查当前时段回执是否已存在（封段与状态安装之间断电的恢复点）。
	receipt, err := loadReceipt(receiptPath(dir, w.segmentIndex))
	switch {
	case err == nil:
		if err := w.verifyCrashWindowReceipt(receipt, replayed); err != nil {
			return nil, err
		}
		if err := w.advanceAfterSealed(receipt); err != nil {
			return nil, err
		}
	case errors.Is(err, ErrNotExist):
		// 正常的未封段状态：为继续追加打开日志句柄。
		if err := w.openLogForAppend(); err != nil {
			return nil, err
		}
	default:
		return nil, err
	}
	return w, nil
}

// verifyCrashWindowReceipt 用当前持有的时段密钥认证回执，并与磁盘重放出的
// 真实记录、起始凭证、密钥演进链互校，确保恢复的是同一份回执，
// 且已封段内容在断电期间没有被增删或替换。
func (w *Writer) verifyCrashWindowReceipt(rc *SealReceipt, replayed []*Record) error {
	receiptKey := deriveReceiptKey(w.seed)
	if !equalHash(rc.Mac, macBytes(receiptKey, rc.Digest)) {
		return ErrSpliced
	}
	if rc.SegmentIndex != w.segmentIndex {
		return ErrLinkBroken
	}
	// 回执固定的条数与末尾摘要必须和磁盘上的真实记录一致。
	if rc.RecordCount != uint64(len(replayed)) {
		return ErrTruncated
	}
	diskLast := make([]byte, hashSize)
	if len(replayed) > 0 {
		diskLast = replayed[len(replayed)-1].Digest
	}
	if !equalHash(rc.LastRecordDigest, diskLast) {
		return ErrSpliced
	}
	if !equalHash(rc.PrevReceiptHash, w.start.PrevReceiptHash) {
		return ErrLinkBroken
	}
	nextSeed := evolveSeed(w.seed)
	if !equalHash(rc.NextKeyCommit, keyCommitment(nextSeed)) {
		return ErrSpliced
	}
	return nil
}

// advanceAfterSealed 执行幂等的时段前进：旧密钥清零、安装下一段状态，
// 并把新状态原子落盘。旧时段日志文件保持原样、永不重新打开追加。
func (w *Writer) advanceAfterSealed(rc *SealReceipt) error {
	oldSeed := w.seed
	nextSeed := evolveSeed(oldSeed)
	w.seed = nextSeed
	w.sealedIndexes[rc.SegmentIndex] = struct{}{}
	w.segmentIndex++
	w.nextSequence = 1
	w.lastDigest = make([]byte, hashSize)
	w.start = StartCredential{
		PrevReceiptHash:    append([]byte(nil), rc.Digest...),
		ExpectedCommitment: append([]byte(nil), rc.NextKeyCommit...),
	}
	if err := w.persistState(false); err != nil {
		return err
	}
	zeroBytes(oldSeed)
	return nil
}

// Append 向当前时段追加一条记录，返回完整的签名记录。
// 记录绑定：时段号、段内连续序号、上条记录摘要、原始载荷。
func (w *Writer) Append(payload []byte) (*Record, error) {
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.closed {
		return nil, ErrClosed
	}
	if len(payload) > maxPayloadSize {
		return nil, ErrPayloadTooLarge
	}
	if w.logFile == nil {
		if err := w.openLogForAppend(); err != nil {
			return nil, err
		}
	}
	r := &Record{
		SegmentIndex: w.segmentIndex,
		Sequence:     w.nextSequence,
		PrevDigest:   append([]byte(nil), w.lastDigest...),
		Payload:      append([]byte(nil), payload...),
	}
	body := recordBody(r)
	r.Digest = digestBytes(body)
	r.Mac = macBytes(deriveRecordKey(w.seed), r.Digest)

	frameBody, frameTail, err := encodeRecord(r)
	if err != nil {
		return nil, err
	}
	hdr := make([]byte, frameHeaderSize)
	copy(hdr, frameMagicRecord)
	putUint32BE(hdr[len(frameMagicRecord):], uint32(len(frameBody)))
	if _, err := w.logFile.Write(hdr); err != nil {
		return nil, err
	}
	if _, err := w.logFile.Write(frameBody); err != nil {
		return nil, err
	}
	if _, err := w.logFile.Write(frameTail); err != nil {
		return nil, err
	}
	if err := w.logFile.Sync(); err != nil {
		return nil, err
	}

	w.nextSequence++
	w.lastDigest = append([]byte(nil), r.Digest...)
	return r, nil
}

// SealSegment 封存当前时段：
//  1. 固定当前记录条数与末尾摘要，生成引用上一段回执的封段回执；
//  2. 回执先原子落盘（tmp+fsync+rename+目录fsync）；
//  3. 单向演进密钥并原子安装下一段状态，旧密钥随即清零；
//  4. 已封时段的日志不再打开，下一次 Append 只会写入新时段文件。
func (w *Writer) SealSegment() (*SealReceipt, error) {
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.closed {
		return nil, ErrClosed
	}
	receiptFile := receiptPath(w.dir, w.segmentIndex)
	if _, sealed := w.sealedIndexes[w.segmentIndex]; sealed {
		return nil, ErrAlreadySealed
	}
	if _, err := os.Stat(receiptFile); err == nil {
		return nil, ErrAlreadySealed
	} else if !errors.Is(err, os.ErrNotExist) {
		return nil, err
	}

	nextSeed := evolveSeed(w.seed)
	commit := keyCommitment(nextSeed)
	rc := &SealReceipt{
		SegmentIndex:     w.segmentIndex,
		RecordCount:      w.nextSequence - 1,
		LastRecordDigest: append([]byte(nil), w.lastDigest...),
		PrevReceiptHash:  append([]byte(nil), w.start.PrevReceiptHash...),
		NextKeyCommit:    append([]byte(nil), commit...),
	}
	body := receiptBody(rc)
	rc.Digest = digestBytes(body)
	rc.Mac = macBytes(deriveReceiptKey(w.seed), rc.Digest)
	frameBody, frameTail, err := encodeReceipt(rc)
	if err != nil {
		return nil, err
	}
	// 步骤 2：回执先持久化，这是断电窗口的左边界。
	if err := writeFrameAtomic(receiptFile, frameMagicReceipt, frameBody, frameTail); err != nil {
		return nil, err
	}
	if w.hooks.CrashAfterReceipt {
		w.markDead()
		return nil, ErrSimulatedCrash
	}

	// 步骤 3：关闭旧时段句柄，演进密钥并安装下一段状态。
	if w.logFile != nil {
		_ = w.logFile.Close()
		w.logFile = nil
	}
	oldSeed := w.seed
	w.seed = nextSeed
	w.segmentIndex++
	w.nextSequence = 1
	w.lastDigest = make([]byte, hashSize)
	w.start = StartCredential{
		PrevReceiptHash:    append([]byte(nil), rc.Digest...),
		ExpectedCommitment: append([]byte(nil), commit...),
	}
	if err := w.persistState(w.hooks.CrashDuringStateWrite); err != nil {
		if errors.Is(err, ErrSimulatedCrash) {
			w.markDead()
		}
		return nil, err
	}
	w.sealedIndexes[rc.SegmentIndex] = struct{}{}
	zeroBytes(oldSeed)
	return rc, nil
}

// SetFaultHooks 安装断电故障注入钩子，仅供测试使用。
func (w *Writer) SetFaultHooks(h FaultHooks) {
	w.mu.Lock()
	defer w.mu.Unlock()
	w.hooks = h
}

// Close 释放写端资源。关闭后写端不可再用。
func (w *Writer) Close() error {
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.closed {
		return ErrClosed
	}
	w.closed = true
	if w.logFile != nil {
		err := w.logFile.Close()
		w.logFile = nil
		return err
	}
	return nil
}

// markDead 在模拟断电后使实例失效，强制调用方重新 Open。
func (w *Writer) markDead() {
	w.closed = true
	if w.logFile != nil {
		_ = w.logFile.Close()
		w.logFile = nil
	}
}

// SegmentIndex 返回写端当前打开的时段号。
func (w *Writer) SegmentIndex() uint64 {
	w.mu.Lock()
	defer w.mu.Unlock()
	return w.segmentIndex
}

// RecordCount 返回当前时段内已追加的记录条数。
func (w *Writer) RecordCount() uint64 {
	w.mu.Lock()
	defer w.mu.Unlock()
	return w.nextSequence - 1
}

// CurrentStartCredential 返回当前时段的起始凭证（引用上一段封段回执）。
func (w *Writer) CurrentStartCredential() StartCredential {
	w.mu.Lock()
	defer w.mu.Unlock()
	return StartCredential{
		PrevReceiptHash:    append([]byte(nil), w.start.PrevReceiptHash...),
		ExpectedCommitment: append([]byte(nil), w.start.ExpectedCommitment...),
	}
}

func (w *Writer) openLogForAppend() error {
	f, err := os.OpenFile(logPath(w.dir, w.segmentIndex),
		os.O_CREATE|os.O_WRONLY|os.O_APPEND, 0o600)
	if err != nil {
		return err
	}
	w.logFile = f
	return nil
}

// persistState 以原子写入安装状态文件。simulateCrash=true 时在 tmp 已
// fsync 但 rename 之前模拟断电，用于测试状态写入窗口。
func (w *Writer) persistState(simulateCrash bool) error {
	st := writerStateJSON{
		Version:                 stateVersion,
		SegmentIndex:            w.segmentIndex,
		NextSequence:            w.nextSequence,
		LastRecordDigest:        append([]byte(nil), w.lastDigest...),
		Seed:                    append([]byte(nil), w.seed...),
		StartPrevReceiptHash:    append([]byte(nil), w.start.PrevReceiptHash...),
		StartExpectedCommitment: append([]byte(nil), w.start.ExpectedCommitment...),
	}
	raw, err := json.Marshal(&st)
	if err != nil {
		return err
	}
	path := stateFilePath(w.dir)
	tmp := path + stateTempSuffix
	f, err := os.OpenFile(tmp, os.O_CREATE|os.O_WRONLY|os.O_TRUNC, 0o600)
	if err != nil {
		return err
	}
	if _, err := f.Write(raw); err != nil {
		f.Close()
		return err
	}
	if err := f.Sync(); err != nil {
		f.Close()
		return err
	}
	if err := f.Close(); err != nil {
		return err
	}
	if simulateCrash {
		return ErrSimulatedCrash
	}
	if err := os.Rename(tmp, path); err != nil {
		return err
	}
	return syncDir(w.dir)
}

// decodeAndVerifyFrames 解码当前时段的全部完整帧，并核对：
// 帧类型、时段号、连续序号、摘要链接关系、摘要值与 record MAC。
func decodeAndVerifyFrames(frames []frame, segmentIndex uint64, recordKey []byte) ([]*Record, error) {
	out := make([]*Record, 0, len(frames))
	chain := make([]byte, hashSize)
	for i, fr := range frames {
		r, err := decodeRecord(fr)
		if err != nil {
			return nil, err
		}
		if r.SegmentIndex != segmentIndex {
			return nil, ErrSpliced
		}
		if r.Sequence != uint64(i)+1 {
			return nil, ErrSpliced
		}
		if !equalHash(r.PrevDigest, chain) {
			return nil, ErrSpliced
		}
		if !equalHash(r.Digest, digestBytes(recordBody(r))) {
			return nil, ErrSpliced
		}
		if !equalHash(r.Mac, macBytes(recordKey, r.Digest)) {
			return nil, ErrSpliced
		}
		out = append(out, r)
		chain = append(chain[:0], r.Digest...)
	}
	return out, nil
}

// loadReceipt 读取并解码单个封段回执文件。回执是原子写入的，
// 任何撕裂或多帧都视为结构损坏。
func loadReceipt(path string) (*SealReceipt, error) {
	frames, _, torn, err := readFrames(path)
	if err != nil {
		return nil, err
	}
	if torn || len(frames) != 1 {
		return nil, ErrCorruptLog
	}
	return decodeReceipt(frames[0])
}

// truncateFile 把文件截短到指定偏移并持久化，用于清除撕裂尾帧。
func truncateFile(path string, size int64) error {
	f, err := os.OpenFile(path, os.O_WRONLY, 0o600)
	if err != nil {
		return err
	}
	if err := f.Truncate(size); err != nil {
		f.Close()
		return err
	}
	if err := f.Sync(); err != nil {
		f.Close()
		return err
	}
	if err := f.Close(); err != nil {
		return err
	}
	return syncDir(filepath.Dir(path))
}

// cleanupTempFiles 清除上次异常退出残留的 .tmp 文件。
func cleanupTempFiles(dir string) error {
	entries, err := os.ReadDir(dir)
	if err != nil {
		return err
	}
	for _, e := range entries {
		if e.IsDir() {
			continue
		}
		name := e.Name()
		if len(name) > len(stateTempSuffix) && name[len(name)-len(stateTempSuffix):] == stateTempSuffix {
			if err := os.Remove(filepath.Join(dir, name)); err != nil && !errors.Is(err, os.ErrNotExist) {
				return err
			}
		}
	}
	return syncDir(dir)
}

func putUint32BE(b []byte, v uint32) {
	b[0] = byte(v >> 24)
	b[1] = byte(v >> 16)
	b[2] = byte(v >> 8)
	b[3] = byte(v)
}

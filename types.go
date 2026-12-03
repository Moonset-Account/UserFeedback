package segmentlog

import (
	"encoding/binary"
	"errors"
	"io/fs"
	"os"
	"path/filepath"
)

// 磁盘帧魔数：记录帧与回执帧使用不同前缀，防止两类结构互相冒充。
const (
	frameMagicRecord  = "SLOG"
	frameMagicReceipt = "SLRC"
	frameHeaderSize   = len(frameMagicRecord) + 4 // magic + uint32 体长
	frameTailSize     = hashSize + hashSize       // recordDigest + recordMac
	receiptTailSize   = hashSize                  // receiptMac
	// maxPayloadSize 限制单条原始载荷大小，同时也限制了单帧最大尺寸。
	maxPayloadSize = 16 << 20 // 16 MiB
	maxFrameSize   = frameHeaderSize + maxPayloadSize + 256 + frameTailSize
)

// Record 是一条封存日志记录，绑定时段、段内序号、上条记录摘要和原始载荷。
type Record struct {
	SegmentIndex uint64 // 所属时段（段号），从 0 开始
	Sequence     uint64 // 段内序号，从 1 开始
	PrevDigest   []byte // 上一条记录的摘要；段首为全零
	Payload      []byte // 原始载荷
	Digest       []byte // 对规范编码（不含本字段与 Mac）的 SHA-256 摘要
	Mac          []byte // 用该时段 record 子密钥对摘要的 HMAC
}

// SealReceipt 是封段回执：固定封段时的条数与末尾摘要，
// 并通过前回执摘要与下一段密钥承诺把相邻时段绑定起来。
type SealReceipt struct {
	SegmentIndex     uint64 // 被封存的时段
	RecordCount      uint64 // 封段时固定的记录条数
	LastRecordDigest []byte // 段内最后一条记录的摘要；空段为全零
	PrevReceiptHash  []byte // 上一时段回执摘要；第 0 段为全零
	NextKeyCommit    []byte // 下一时段密钥的单向承诺；最后一段仍会生成
	Digest           []byte // 回执规范编码的 SHA-256 摘要
	Mac              []byte // 用该时段 receipt 子密钥对摘要的 HMAC
}

// StartCredential 是下一段的起始凭证，引用上一段的封段回执。
type StartCredential struct {
	// PrevReceiptHash 上一段封段回执的摘要；第 0 段为全零。
	PrevReceiptHash []byte
	// ExpectedCommitment 上一段回执中对当前时段密钥的承诺；第 0 段为全零。
	ExpectedCommitment []byte
}

// recordBody 生成记录的规范 TLV 编码（不含 Digest/Mac）。
func recordBody(r *Record) []byte {
	w := &canonicalWriter{}
	w.putUint64(tagSegmentIndex, r.SegmentIndex)
	w.putUint64(tagSequence, r.Sequence)
	w.put(tagPrevDigest, r.PrevDigest)
	w.put(tagPayload, r.Payload)
	return w.bytes()
}

// receiptBody 生成回执的规范 TLV 编码（不含 Digest/Mac）。
func receiptBody(rc *SealReceipt) []byte {
	w := &canonicalWriter{}
	w.putUint64(tagSegmentIndex, rc.SegmentIndex)
	w.putUint64(tagRecordCount, rc.RecordCount)
	w.put(tagLastDigest, rc.LastRecordDigest)
	w.put(tagPrevReceipt, rc.PrevReceiptHash)
	w.put(tagNextCommitment, rc.NextKeyCommit)
	return w.bytes()
}

// 磁盘布局文件名规则。
func logPath(dir string, index uint64) string {
	return filepath.Join(dir, "segment-"+itoa(index)+".log")
}

func receiptPath(dir string, index uint64) string {
	return filepath.Join(dir, "receipt-"+itoa(index)+".dat")
}

const stateFileName = "writer-state.json"
const stateTempSuffix = ".tmp"

func stateFilePath(dir string) string {
	return filepath.Join(dir, stateFileName)
}

// itoa 不依赖 strconv 的简单非负整数转字符串（文件名场景足够）。
func itoa(v uint64) string {
	if v == 0 {
		return "0"
	}
	var b [20]byte
	i := len(b)
	for v > 0 {
		i--
		b[i] = byte('0' + v%10)
		v /= 10
	}
	return string(b[i:])
}

// writeFrameAtomic 以 “临时文件 + fsync + rename + 目录 fsync” 的方式
// 原子写入一个帧文件。断电后调用方只会看到完整新文件或完整旧文件。
func writeFrameAtomic(path, magic string, body, tail []byte) error {
	tmp := path + stateTempSuffix
	f, err := os.OpenFile(tmp, os.O_CREATE|os.O_WRONLY|os.O_TRUNC, 0o600)
	if err != nil {
		return err
	}
	hdr := make([]byte, frameHeaderSize)
	copy(hdr, magic)
	binary.BigEndian.PutUint32(hdr[len(magic):], uint32(len(body)))
	if _, err := f.Write(hdr); err != nil {
		f.Close()
		return err
	}
	if _, err := f.Write(body); err != nil {
		f.Close()
		return err
	}
	if _, err := f.Write(tail); err != nil {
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
	if err := os.Rename(tmp, path); err != nil {
		return err
	}
	return syncDir(filepath.Dir(path))
}

// syncDir 对目录执行 fsync，确保 rename 条目在断电后仍然存在。
func syncDir(dir string) error {
	d, err := os.Open(dir)
	if err != nil {
		return err
	}
	err = d.Sync()
	closeErr := d.Close()
	if err != nil {
		return err
	}
	return closeErr
}

// frame 是读取出的单个磁盘帧。
type frame struct {
	magic string
	body  []byte
	tail  []byte
}

// readFrames 顺序读取帧文件。
//   - 文件不存在时返回 (nil, 0, ErrNotExist)；
//   - 末尾存在写了一半的帧（断电撕裂）时返回已完整帧、有效字节数和 torn=true；
//   - 结构完全损坏（魔数/长度非法）时返回 ErrCorruptLog。
func readFrames(path string) (frames []frame, validBytes int64, torn bool, err error) {
	data, err := os.ReadFile(path)
	if err != nil {
		if errors.Is(err, fs.ErrNotExist) {
			return nil, 0, false, ErrNotExist
		}
		return nil, 0, false, err
	}
	off := 0
	for off < len(data) {
		if len(data)-off < frameHeaderSize {
			return frames, int64(off), true, nil
		}
		magic := string(data[off : off+len(frameMagicRecord)])
		if magic != frameMagicRecord && magic != frameMagicReceipt {
			return nil, 0, false, ErrCorruptLog
		}
		bodyLen := int(binary.BigEndian.Uint32(data[off+len(magic) : off+frameHeaderSize]))
		if bodyLen > maxFrameSize {
			return nil, 0, false, ErrCorruptLog
		}
		tailLen := frameTailSize
		if magic == frameMagicReceipt {
			tailLen = receiptTailSize
		}
		end := off + frameHeaderSize + bodyLen + tailLen
		if end > len(data) {
			// 帧体或帧尾没写完整：断电撕裂，保留此前完整帧。
			return frames, int64(off), true, nil
		}
		frames = append(frames, frame{
			magic: magic,
			body:  append([]byte(nil), data[off+frameHeaderSize:off+frameHeaderSize+bodyLen]...),
			tail:  append([]byte(nil), data[off+frameHeaderSize+bodyLen:end]...),
		})
		off = end
	}
	return frames, int64(off), false, nil
}

// encodeRecord 把逻辑记录编码为磁盘帧（body=规范TLV，tail=摘要+MAC）。
func encodeRecord(r *Record) (body, tail []byte, err error) {
	body = recordBody(r)
	if len(body) > maxFrameSize {
		return nil, nil, ErrPayloadTooLarge
	}
	tail = make([]byte, 0, frameTailSize)
	tail = append(tail, r.Digest...)
	tail = append(tail, r.Mac...)
	return body, tail, nil
}

// decodeRecord 从磁盘帧还原逻辑记录，并校验帧类型与字段长度。
func decodeRecord(fr frame) (*Record, error) {
	if fr.magic != frameMagicRecord || len(fr.tail) != frameTailSize {
		return nil, ErrCorruptLog
	}
	fields, err := parseCanonical(fr.body)
	if err != nil {
		return nil, err
	}
	r := &Record{
		Digest: append([]byte(nil), fr.tail[:hashSize]...),
		Mac:    append([]byte(nil), fr.tail[hashSize:]...),
	}
	seen := map[byte]bool{}
	for _, f := range fields {
		if seen[f.tag] {
			return nil, ErrCorruptLog
		}
		seen[f.tag] = true
		switch f.tag {
		case tagSegmentIndex:
			v, ok := fieldUint64(f)
			if !ok {
				return nil, ErrCorruptLog
			}
			r.SegmentIndex = v
		case tagSequence:
			v, ok := fieldUint64(f)
			if !ok {
				return nil, ErrCorruptLog
			}
			r.Sequence = v
		case tagPrevDigest:
			if len(f.value) != hashSize {
				return nil, ErrCorruptLog
			}
			r.PrevDigest = append([]byte(nil), f.value...)
		case tagPayload:
			r.Payload = append([]byte(nil), f.value...)
		default:
			return nil, ErrCorruptLog
		}
	}
	if !seen[tagSegmentIndex] || !seen[tagSequence] || !seen[tagPrevDigest] || !seen[tagPayload] {
		return nil, ErrCorruptLog
	}
	return r, nil
}

// encodeReceipt 把封段回执编码为磁盘帧。
func encodeReceipt(rc *SealReceipt) (body, tail []byte, err error) {
	body = receiptBody(rc)
	tail = append([]byte(nil), rc.Mac...)
	return body, tail, nil
}

// decodeReceipt 从磁盘帧还原回执并校验结构。
func decodeReceipt(fr frame) (*SealReceipt, error) {
	if fr.magic != frameMagicReceipt || len(fr.tail) != receiptTailSize {
		return nil, ErrCorruptLog
	}
	fields, err := parseCanonical(fr.body)
	if err != nil {
		return nil, err
	}
	rc := &SealReceipt{
		Mac: append([]byte(nil), fr.tail...),
	}
	seen := map[byte]bool{}
	for _, f := range fields {
		if seen[f.tag] {
			return nil, ErrCorruptLog
		}
		seen[f.tag] = true
		switch f.tag {
		case tagSegmentIndex:
			v, ok := fieldUint64(f)
			if !ok {
				return nil, ErrCorruptLog
			}
			rc.SegmentIndex = v
		case tagRecordCount:
			v, ok := fieldUint64(f)
			if !ok {
				return nil, ErrCorruptLog
			}
			rc.RecordCount = v
		case tagLastDigest, tagPrevReceipt, tagNextCommitment:
			if len(f.value) != hashSize {
				return nil, ErrCorruptLog
			}
			fieldCopy := append([]byte(nil), f.value...)
			switch f.tag {
			case tagLastDigest:
				rc.LastRecordDigest = fieldCopy
			case tagPrevReceipt:
				rc.PrevReceiptHash = fieldCopy
			case tagNextCommitment:
				rc.NextKeyCommit = fieldCopy
			}
		default:
			return nil, ErrCorruptLog
		}
	}
	for _, t := range []byte{tagSegmentIndex, tagRecordCount, tagLastDigest, tagPrevReceipt, tagNextCommitment} {
		if !seen[t] {
			return nil, ErrCorruptLog
		}
	}
	rc.Digest = digestBytes(fr.body)
	return rc, nil
}

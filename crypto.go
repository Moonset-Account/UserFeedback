package segmentlog

import (
	"crypto/hmac"
	"crypto/sha256"
)

// 域分离标签：同一密钥材料在不同用途下派生出互不重叠的密钥，
// 避免 record MAC、receipt MAC、密钥演进之间出现可混用的输出。
const (
	labelEvolve  = "segmentlog/v1/evolve"
	labelRecord  = "segmentlog/v1/record-key"
	labelReceipt = "segmentlog/v1/receipt-key"
	labelCommit  = "segmentlog/v1/key-commitment"
)

// TLV 规范编码的标签号。所有跨字节结构一律使用该确定性编码，
// 保证不同实现、不同进程对同一逻辑对象计算出的摘要完全一致。
const (
	tagSegmentIndex   byte = 1
	tagSequence       byte = 2
	tagPrevDigest     byte = 3
	tagPayload        byte = 4
	tagRecordCount    byte = 5
	tagLastDigest     byte = 6
	tagPrevReceipt    byte = 7
	tagNextCommitment byte = 8
)

// hashSize 是本模块使用的 SHA-256 摘要 / HMAC 输出长度。
const hashSize = sha256.Size

// macBytes 使用 HMAC-SHA256 计算一次性消息认证码。
func macBytes(key, msg []byte) []byte {
	h := hmac.New(sha256.New, key)
	h.Write(msg)
	return h.Sum(nil)
}

// digestBytes 计算 SHA-256 摘要。
func digestBytes(data ...[]byte) []byte {
	h := sha256.New()
	for _, p := range data {
		h.Write(p)
	}
	return h.Sum(nil)
}

// evolveSeed 执行密钥的单向演进：已知 seed(n+1) 无法反推 seed(n)，
// 因为 HMAC 在密钥未知时具有抗原像性。
func evolveSeed(seed []byte) []byte {
	return macBytes(seed, []byte(labelEvolve))
}

// deriveRecordKey 从时段密钥派生该时段记录的 MAC 子密钥。
func deriveRecordKey(seed []byte) []byte {
	return macBytes(seed, []byte(labelRecord))
}

// deriveReceiptKey 从时段密钥派生该时段封段回执的 MAC 子密钥。
func deriveReceiptKey(seed []byte) []byte {
	return macBytes(seed, []byte(labelReceipt))
}

// keyCommitment 对下一时段密钥做单向承诺：写端把承诺写进回执，
// 验证员持有下一时段材料时可核对承诺，从而确认前后时段确实串在同一条
// 密钥演进链上，防止把另一条链的时段卷接进来。
func keyCommitment(seed []byte) []byte {
	return macBytes(seed, []byte(labelCommit))
}

// canonicalWriter 是确定性 TLV 编码器：tag(1) || len(2, 大端) || value。
// 标签唯一、顺序固定，同一逻辑对象只有一种字节表示。
type canonicalWriter struct {
	buf []byte
}

func (w *canonicalWriter) put(tag byte, value []byte) {
	w.buf = append(w.buf, tag, byte(len(value)>>8), byte(len(value)))
	w.buf = append(w.buf, value...)
}

func (w *canonicalWriter) putUint64(tag byte, v uint64) {
	w.put(tag, []byte{
		byte(v >> 56), byte(v >> 48), byte(v >> 40), byte(v >> 32),
		byte(v >> 24), byte(v >> 16), byte(v >> 8), byte(v),
	})
}

func (w *canonicalWriter) bytes() []byte {
	return w.buf
}

// canonicalField 是 TLV 解码后的单个字段。
type canonicalField struct {
	tag   byte
	value []byte
}

// parseCanonical 解析 TLV 规范编码，任何长度越界或截断都返回 ErrCorruptLog。
func parseCanonical(data []byte) ([]canonicalField, error) {
	var out []canonicalField
	for len(data) > 0 {
		if len(data) < 3 {
			return nil, ErrCorruptLog
		}
		tag := data[0]
		n := int(data[1])<<8 | int(data[2])
		data = data[3:]
		if n > len(data) {
			return nil, ErrCorruptLog
		}
		val := data[:n]
		data = data[n:]
		out = append(out, canonicalField{tag: tag, value: val})
	}
	return out, nil
}

// fieldUint64 解码 8 字节大端无符号整数。
func fieldUint64(f canonicalField) (uint64, bool) {
	if len(f.value) != 8 {
		return 0, false
	}
	var v uint64
	for _, b := range f.value {
		v = v<<8 | uint64(b)
	}
	return v, true
}

// equalHash 常量时间比较两个摘要，避免计时侧信道。
func equalHash(a, b []byte) bool {
	return hmac.Equal(a, b)
}

// zeroBytes 清零敏感密钥材料。Go 不保证擦除不被编译器优化，
// 但在本模块的生命周期管理中仍尽力清除内存中的旧密钥。
func zeroBytes(b []byte) {
	for i := range b {
		b[i] = 0
	}
}

// isZeroHash 判断摘要是否为全零（链路起点哨兵）。
func isZeroHash(h []byte) bool {
	if len(h) != hashSize {
		return false
	}
	for _, b := range h {
		if b != 0 {
			return false
		}
	}
	return true
}

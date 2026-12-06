// Package tapearchive 实现本地虚拟归档带的成组追加与重新挂载。
//
// 虚拟带由两个互相独立、只追加的分区组成：
//
//   - 数据分区（data）：存放“含长度与内容摘要的数据记录”，记录体内嵌对象内容；
//   - 目录分区（catalog）：先存放引用数据物理带位的目录条目，最后存放
//     按前一次提交尾标哈希串联的组尾标（提交标记）。
//
// 一次归档单（Order）的写入严格分为三个阶段：
//
//  1. 向数据分区追加全部数据记录；
//  2. 向目录分区追加每条对象对应的目录条目（引用数据帧物理偏移）；
//  3. 向目录分区追加组尾标，尾标携带上一个已提交尾标的 SHA-256。
//
// 掉电可能只在任一分区留下末笔写入的前缀。挂载时扫描器以帧校验和与魔数
// 重新同步，只承认“双侧记录交叉引用齐全且尾标链连续”的提交；已落带的
// 孤立帧与残缺前缀一律计为实际物理占用，后续写入永远追加在分区真实末端，
// 绝不覆盖旧带位。
package tapearchive

import (
	"crypto/sha256"
	"encoding/binary"
	"errors"
	"fmt"
	"hash/crc32"
	"io"
)

// 物理帧格式（所有整数小端）：
//
//	+------------------+----------------------+----------+
//	| frameHeader 16B  | body（BodyLen 字节） | crc32 4B |
//	+------------------+----------------------+----------+
//
// CRC32-IEEE 覆盖帧头与 body（CRC 字段之前的全部字节）。
const (
	frameVersion byte = 1
	headerSize        = 16
	crcSize           = 4
	minFrameLen       = headerSize + crcSize
)

// maxBodyLen 限制单帧 body 不超过 2GiB，同时保证 TotalLen 可放入 uint32。
// 设为变量而非常量，便于测试用小阈值验证超长拒绝路径而无需分配 GiB 级内存。
var maxBodyLen = uint32(1<<31 - 1)

const (
	magicData    = "TDAT" // 数据记录
	magicCatalog = "TCAT" // 目录条目
	magicTail    = "TCOM" // 组尾标（提交标记）
)

// FrameKind 标识帧类型。
type FrameKind uint8

const (
	KindUnknown FrameKind = 0
	KindData    FrameKind = 1
	KindCatalog FrameKind = 2
	KindTail    FrameKind = 3
)

func (k FrameKind) magic() [4]byte {
	switch k {
	case KindData:
		return [4]byte{magicData[0], magicData[1], magicData[2], magicData[3]}
	case KindCatalog:
		return [4]byte{magicCatalog[0], magicCatalog[1], magicCatalog[2], magicCatalog[3]}
	case KindTail:
		return [4]byte{magicTail[0], magicTail[1], magicTail[2], magicTail[3]}
	default:
		return [4]byte{}
	}
}

func kindFromMagic(m [4]byte) FrameKind {
	switch string(m[:]) {
	case magicData:
		return KindData
	case magicCatalog:
		return KindCatalog
	case magicTail:
		return KindTail
	default:
		return KindUnknown
	}
}

// KindFromFrame 从一段已编码帧的前缀识别帧类型；不足 4 字节或魔数未知时
// 返回 KindUnknown。故障注入层用它决定在哪个写入点截断。
func KindFromFrame(frame []byte) FrameKind {
	if len(frame) < 4 {
		return KindUnknown
	}
	return kindFromMagic([4]byte(frame[:4]))
}

type frameHeader struct {
	Kind     FrameKind
	Flags    uint16
	TotalLen uint32 // 含帧头、body、CRC 的整帧长度
	BodyLen  uint32
}

// encodeFrame 把类型化 body 包装成完整物理帧。
func encodeFrame(kind FrameKind, body []byte) ([]byte, error) {
	if uint32(len(body)) > maxBodyLen {
		return nil, fmt.Errorf("tapearchive: frame body too large: %d bytes", len(body))
	}
	total := headerSize + len(body) + crcSize
	if total > 0xffffffff {
		return nil, errors.New("tapearchive: frame too large")
	}
	raw := make([]byte, total)
	m := kind.magic()
	copy(raw[0:4], m[:])
	raw[4] = frameVersion
	raw[5] = byte(kind)
	binary.LittleEndian.PutUint16(raw[6:8], 0) // Flags，预留
	binary.LittleEndian.PutUint32(raw[8:12], uint32(total))
	binary.LittleEndian.PutUint32(raw[12:16], uint32(len(body)))
	copy(raw[headerSize:headerSize+len(body)], body) // 写入类型化帧体
	crc := crc32.ChecksumIEEE(raw[:headerSize+len(body)])
	binary.LittleEndian.PutUint32(raw[total-crcSize:], crc)
	return raw, nil
}

func decodeHeader(h []byte) (frameHeader, error) {
	if len(h) < headerSize {
		return frameHeader{}, io.ErrUnexpectedEOF
	}
	magic := [4]byte(h[0:4])
	kind := kindFromMagic(magic)
	if kind == KindUnknown {
		return frameHeader{}, fmt.Errorf("unrecognised frame magic %q", string(magic[:]))
	}
	if h[4] != frameVersion {
		return frameHeader{}, fmt.Errorf("unsupported frame version %d", h[4])
	}
	if FrameKind(h[5]) != kind {
		return frameHeader{}, fmt.Errorf("frame kind byte %d disagrees with magic %q", h[5], string(magic[:]))
	}
	hdr := frameHeader{
		Kind:     kind,
		Flags:    binary.LittleEndian.Uint16(h[6:8]),
		TotalLen: binary.LittleEndian.Uint32(h[8:12]),
		BodyLen:  binary.LittleEndian.Uint32(h[12:16]),
	}
	if hdr.TotalLen < minFrameLen || uint32(headerSize)+hdr.BodyLen+crcSize != hdr.TotalLen {
		return frameHeader{}, fmt.Errorf("inconsistent frame lengths: total=%d body=%d", hdr.TotalLen, hdr.BodyLen)
	}
	return hdr, nil
}

// Frame 是扫描得到的一条完整且 CRC 合法的物理记录。Raw 为磁带上的
// 完整帧字节（含 CRC），其底层数组由扫描快照持有。
type Frame struct {
	Kind   FrameKind
	Offset int64
	Raw    []byte
}

// Body 返回帧体（不含帧头与 CRC）。
func (f *Frame) Body() []byte {
	return f.Raw[headerSize : len(f.Raw)-crcSize]
}

// End 返回帧之后的第一个物理字节偏移。
func (f *Frame) End() int64 {
	return f.Offset + int64(len(f.Raw))
}

// Hash 返回整帧（含 CRC）的 SHA-256，用作尾标哈希链的链接值。
func (f *Frame) Hash() [32]byte {
	return sha256.Sum256(f.Raw)
}

// Region 是扫描对分区物理区间的记账：要么是一条完整帧，要么是一段
// 无法成帧的孤立/残缺区间（Kind == KindUnknown）。同一分区内所有
// Region 首尾相接，恰好覆盖 [0, Size)。
type Region struct {
	Partition string
	Start     int64
	End       int64
	Kind      FrameKind // KindUnknown 表示残缺/孤立字节区间
	Note      string
}

// Length 返回区间字节数。
func (r Region) Length() int64 { return r.End - r.Start }

type scanResult struct {
	Name    string
	Size    int64
	Frames  []*Frame
	Regions []Region
}

// parseFrameAtBytes 尝试在 b[off:] 处严格解析一条完整帧（头、长度、CRC
// 全部校验）。失败时返回错误；调用方据此进入重同步。
func parseFrameAtBytes(b []byte, off int64) (*Frame, error) {
	if off < 0 || int(off) >= len(b) {
		return nil, io.EOF
	}
	if len(b)-int(off) < headerSize {
		return nil, fmt.Errorf("frame header truncated: %d bytes available, need %d", len(b)-int(off), headerSize)
	}
	hdr, err := decodeHeader(b[off : off+headerSize])
	if err != nil {
		return nil, err
	}
	total := int(hdr.TotalLen)
	end := off + int64(total)
	if end > int64(len(b)) {
		return nil, fmt.Errorf("frame at %d declares %d bytes but only %d remain", off, total, len(b)-int(off))
	}
	raw := b[off:end]
	wantCRC := binary.LittleEndian.Uint32(raw[total-crcSize:])
	gotCRC := crc32.ChecksumIEEE(raw[:total-crcSize])
	if wantCRC != gotCRC {
		return nil, fmt.Errorf("crc mismatch at frame offset %d", off)
	}
	return &Frame{Kind: hdr.Kind, Offset: off, Raw: raw}, nil
}

// findNextValidFrame 从 from 起逐字节寻找下一条可严格解析的帧起点。
// 魔数先做快速过滤，命中后再做完整长度/CRC 校验，因此不会把残缺前缀
// 内部的偶然字节当作帧。
func findNextValidFrame(b []byte, from int64) int64 {
	for cand := from; cand+minFrameLen <= int64(len(b)); cand++ {
		if kindFromMagic([4]byte(b[cand:cand+4])) == KindUnknown {
			continue
		}
		if f, err := parseFrameAtBytes(b, cand); err == nil {
			_ = f
			return cand
		}
	}
	return -1
}

func gapNote(b []byte, start int64, cause error) string {
	remain := int64(len(b)) - start
	if remain < headerSize {
		return fmt.Sprintf("stranded write prefix: only %d bytes at offset %d (header needs %d); cause: %v",
			remain, start, headerSize, cause)
	}
	if hdr, err := decodeHeader(b[start : start+headerSize]); err != nil {
		return fmt.Sprintf("stranded/invalid record at offset %d: %v", start, cause)
	} else {
		return fmt.Sprintf("stranded record prefix at offset %d: type=%v declared frame=%d bytes; cause: %v",
			start, hdr.Kind, hdr.TotalLen, cause)
	}
}

// scanBytes 对一个分区的完整字节镜像做带重同步的顺序扫描。
func scanBytes(name string, b []byte) *scanResult {
	res := &scanResult{Name: name, Size: int64(len(b))}
	off := int64(0)
	for off < int64(len(b)) {
		f, err := parseFrameAtBytes(b, off)
		if err == nil {
			res.Frames = append(res.Frames, f)
			res.Regions = append(res.Regions, Region{
				Partition: name, Start: f.Offset, End: f.End(), Kind: f.Kind,
			})
			off = f.End()
			continue
		}
		// 当前位置无法成帧：这是掉电残留的末笔前缀（或损坏区）。
		// 找到下一条完整帧，把 [off, next) 整体记为孤立占用区间。
		next := findNextValidFrame(b, off+1)
		note := gapNote(b, off, err)
		if next < 0 {
			res.Regions = append(res.Regions, Region{
				Partition: name, Start: off, End: int64(len(b)), Kind: KindUnknown, Note: note,
			})
			break
		}
		res.Regions = append(res.Regions, Region{
			Partition: name, Start: off, End: next, Kind: KindUnknown, Note: note,
		})
		off = next
	}
	return res
}

// scanPartition 读取分区全部字节并扫描。本地虚拟带规模有限，整分区
// 镜像让断帧重同步与区间记账直接、确定。
func scanPartition(p Partition) (*scanResult, error) {
	size := p.Len()
	b := make([]byte, size)
	if size > 0 {
		if _, err := io.ReadFull(io.NewSectionReader(p, 0, size), b); err != nil {
			return nil, fmt.Errorf("read partition %q: %w", p.Name(), err)
		}
	}
	return scanBytes(p.Name(), b), nil
}

// ---------- 类型化 body 的确定性编解码 ----------

func appendString(dst []byte, s string) []byte {
	if len(s) > 0xffff {
		// 调用方已做校验；这里用 panic 保护内部不变量。
		panic("tapearchive: string exceeds uint16 length")
	}
	var lenBuf [2]byte
	binary.LittleEndian.PutUint16(lenBuf[:], uint16(len(s)))
	dst = append(dst, lenBuf[:]...)
	dst = append(dst, s...)
	return dst
}

func readString(b []byte, off int) (string, int, error) {
	if off+2 > len(b) {
		return "", off, io.ErrUnexpectedEOF
	}
	n := int(binary.LittleEndian.Uint16(b[off : off+2]))
	off += 2
	if off+n > len(b) {
		return "", off, io.ErrUnexpectedEOF
	}
	return string(b[off : off+n]), off + n, nil
}

func appendUint64(dst []byte, v uint64) []byte {
	var buf [8]byte
	binary.LittleEndian.PutUint64(buf[:], v)
	return append(dst, buf[:]...)
}

func readUint64(b []byte, off int) (uint64, int, error) {
	if off+8 > len(b) {
		return 0, off, io.ErrUnexpectedEOF
	}
	return binary.LittleEndian.Uint64(b[off : off+8]), off + 8, nil
}

func appendUint32(dst []byte, v uint32) []byte {
	var buf [4]byte
	binary.LittleEndian.PutUint32(buf[:], v)
	return append(dst, buf[:]...)
}

func readUint32(b []byte, off int) (uint32, int, error) {
	if off+4 > len(b) {
		return 0, off, io.ErrUnexpectedEOF
	}
	return binary.LittleEndian.Uint32(b[off : off+4]), off + 4, nil
}

// dataBody 是数据记录帧体：归档单 ID、对象键、内容长度、内容摘要与内容。
type dataBody struct {
	OrderID    string
	Key        string
	ContentLen uint64
	Digest     [32]byte
	Content    []byte
}

func encodeDataBody(orderID, key string, content []byte) ([]byte, error) {
	if len(orderID) > 0xffff || len(key) > 0xffff {
		return nil, fmt.Errorf("tapearchive: order/object key too long (order=%d key=%d)", len(orderID), len(key))
	}
	digest := sha256.Sum256(content)
	body := make([]byte, 0, 2+len(orderID)+2+len(key)+8+32+len(content))
	body = appendString(body, orderID)
	body = appendString(body, key)
	body = appendUint64(body, uint64(len(content))) // 长度字段
	body = append(body, digest[:]...)               // 内容摘要
	body = append(body, content...)
	return body, nil
}

func decodeDataBody(b []byte) (dataBody, error) {
	var d dataBody
	off := 0
	var err error
	if d.OrderID, off, err = readString(b, off); err != nil {
		return d, fmt.Errorf("data body order id: %w", err)
	}
	if d.Key, off, err = readString(b, off); err != nil {
		return d, fmt.Errorf("data body object key: %w", err)
	}
	if d.ContentLen, off, err = readUint64(b, off); err != nil {
		return d, fmt.Errorf("data body length: %w", err)
	}
	if off+sha256.Size > len(b) {
		return d, io.ErrUnexpectedEOF
	}
	copy(d.Digest[:], b[off:off+sha256.Size])
	off += sha256.Size
	if uint64(len(b)-off) != d.ContentLen {
		return d, fmt.Errorf("data body length mismatch: length field=%d, actual content=%d",
			d.ContentLen, len(b)-off)
	}
	d.Content = b[off:]
	return d, nil
}

// catalogBody 是目录条目帧体：引用数据分区中的物理帧位与摘要。
type catalogBody struct {
	OrderID      string
	Key          string
	DataOffset   int64  // 数据帧在数据分区的起始偏移
	DataFrameLen uint32 // 数据帧整帧长度
	ContentLen   uint64
	Digest       [32]byte
}

func encodeCatalogBody(orderID, key string, dataOffset int64, dataFrameLen int,
	contentLen uint64, digest [32]byte) ([]byte, error) {
	if len(orderID) > 0xffff || len(key) > 0xffff {
		return nil, errors.New("tapearchive: order/object key too long")
	}
	if dataOffset < 0 || dataFrameLen < minFrameLen || dataFrameLen > 0xffffffff {
		return nil, fmt.Errorf("tapearchive: invalid data reference offset=%d len=%d", dataOffset, dataFrameLen)
	}
	body := make([]byte, 0, 2+len(orderID)+2+len(key)+8+4+8+32)
	body = appendString(body, orderID)
	body = appendString(body, key)
	body = appendUint64(body, uint64(dataOffset))
	body = appendUint32(body, uint32(dataFrameLen))
	body = appendUint64(body, contentLen)
	body = append(body, digest[:]...)
	return body, nil
}

func decodeCatalogBody(b []byte) (catalogBody, error) {
	var c catalogBody
	off := 0
	var err error
	if c.OrderID, off, err = readString(b, off); err != nil {
		return c, fmt.Errorf("catalog body order id: %w", err)
	}
	if c.Key, off, err = readString(b, off); err != nil {
		return c, fmt.Errorf("catalog body object key: %w", err)
	}
	var u64v uint64
	if u64v, off, err = readUint64(b, off); err != nil {
		return c, fmt.Errorf("catalog data offset: %w", err)
	}
	c.DataOffset = int64(u64v)
	if c.DataFrameLen, off, err = readUint32(b, off); err != nil {
		return c, fmt.Errorf("catalog data frame length: %w", err)
	}
	if c.ContentLen, off, err = readUint64(b, off); err != nil {
		return c, fmt.Errorf("catalog content length: %w", err)
	}
	if off+sha256.Size > len(b) {
		return c, io.ErrUnexpectedEOF
	}
	copy(c.Digest[:], b[off:off+sha256.Size])
	return c, nil
}

// tailBody 是组尾标帧体：代次、前一提交尾标哈希、本组目录条目数与
// 目录帧集合哈希。
type tailBody struct {
	OrderID      string
	Generation   uint64
	PrevTailHash [32]byte
	CatalogCount uint32
	CatalogHash  [32]byte
}

func encodeTailBody(orderID string, generation uint64, prevHash, catalogHash [32]byte,
	catalogCount int) ([]byte, error) {
	if len(orderID) > 0xffff {
		return nil, errors.New("tapearchive: order id too long")
	}
	if catalogCount <= 0 || catalogCount > 0xffffffff {
		return nil, fmt.Errorf("tapearchive: invalid catalog count %d", catalogCount)
	}
	body := make([]byte, 0, 2+len(orderID)+8+32+4+32)
	body = appendString(body, orderID)
	body = appendUint64(body, generation)
	body = append(body, prevHash[:]...)
	body = appendUint32(body, uint32(catalogCount))
	body = append(body, catalogHash[:]...)
	return body, nil
}

func decodeTailBody(b []byte) (tailBody, error) {
	var t tailBody
	off := 0
	var err error
	if t.OrderID, off, err = readString(b, off); err != nil {
		return t, fmt.Errorf("tail body order id: %w", err)
	}
	if t.Generation, off, err = readUint64(b, off); err != nil {
		return t, fmt.Errorf("tail generation: %w", err)
	}
	if off+sha256.Size+4+sha256.Size > len(b) {
		return t, io.ErrUnexpectedEOF
	}
	copy(t.PrevTailHash[:], b[off:off+sha256.Size])
	off += sha256.Size
	if t.CatalogCount, off, err = readUint32(b, off); err != nil {
		return t, fmt.Errorf("tail catalog count: %w", err)
	}
	copy(t.CatalogHash[:], b[off:off+sha256.Size])
	off += sha256.Size
	if off != len(b) {
		return t, fmt.Errorf("tail body has %d trailing bytes", len(b)-off)
	}
	return t, nil
}

package tapearchive

import (
	"crypto/sha256"
	"errors"
	"fmt"
	"io"
	"sync"
)

// 公开的哨兵错误，调用方可用 errors.Is 判定。
var (
	// ErrInvalidOrder 归档单本身不合法（空 ID、无对象、空键、重复键等）。
	ErrInvalidOrder = errors.New("tapearchive: invalid archive order")
	// ErrGenerationNotFound 按代次读取时找不到已提交代次。
	ErrGenerationNotFound = errors.New("tapearchive: committed generation not found")
	// ErrObjectNotFound 代次中不存在指定对象键。
	ErrObjectNotFound = errors.New("tapearchive: object key not found in generation")
	// ErrOrderIDConflict 同一归档单 ID 已以不同内容提交。
	ErrOrderIDConflict = errors.New("tapearchive: order id already committed with different content")
	// ErrChecksumMismatch 读到的对象内容摘要与目录/数据记录不符。
	ErrChecksumMismatch = errors.New("tapearchive: content digest mismatch")
)

// Object 是归档单中的一个对象：稳定键 + 合成或任意本地内容。
type Object struct {
	Key     string
	Content []byte
}

// Order 是一张归档单（一个成组追加单元）。OrderID 是重试幂等键。
type Order struct {
	ID      string
	Objects []Object
}

// ObjectRef 是已提交代次中一个对象在带上的物理引用与摘要。
type ObjectRef struct {
	Key                string
	DataOffset         int64  // 数据帧在数据分区的起始偏移
	DataFrameLength    int    // 数据整帧长度
	ContentLength      uint64 // 数据记录中的长度字段
	Digest             [32]byte
	CatalogOffset      int64 // 目录条目帧在目录分区的起始偏移
	CatalogFrameLength int
}

// Generation 是一个双侧齐全且哈希链连续的已提交组（代次，从 1 开始）。
type Generation struct {
	Number       uint64 // 链条上的 1-based 代次
	OrderID      string
	TailOffset   int64
	TailLength   int
	PrevTailHash [32]byte // 指向前一已提交尾标整帧哈希；首代为全零
	TailHash     [32]byte // 本尾标整帧哈希
	CatalogHash  [32]byte // 本组目录帧拼接的 SHA-256
	Objects      []ObjectRef
}

// Endpoints 区分逻辑可读末端与下次物理写入点。
type Endpoints struct {
	// LogicalGeneration 最近一个链条连续的已提交代次；0 表示尚无提交。
	LogicalGeneration uint64
	// LogicalTailOffset/LogicalTailEnd 最近已提交尾标在目录分区的区间。
	LogicalTailOffset int64
	LogicalTailEnd    int64
	// LogicalDataEnd 已提交代次引用的数据帧的最大末端（逻辑数据末端）。
	LogicalDataEnd int64
	// PhysicalDataEnd/PhysicalCatalogEnd 两个分区的真实物理长度，
	// 包含全部孤立记录与残缺前缀，即下一次 Append 的起始偏移。
	PhysicalDataEnd    int64
	PhysicalCatalogEnd int64
}

// RejectedTail 记录一个完整但未能通过提交校验的尾标。
type RejectedTail struct {
	Offset int64
	Reason string
}

// RecoveryReport 描述一次挂载扫描与恢复的结果，用于核对占用与孤立记录。
type RecoveryReport struct {
	DataSize               int64
	CatalogSize            int64
	CompleteDataRecords    int
	CompleteCatalogEntries int
	CompleteTailMarkers    int
	CommittedGenerations   int
	// OrphanDataRecords 完整但未被任何已提交代次引用的数据帧数量。
	OrphanDataRecords int
	// OrphanCatalogEntries 完整但不属于任何已提交组的目录条目数量。
	OrphanCatalogEntries int
	// StrandedRegions/StrandedBytes 无法成帧的残缺/孤立区间数与字节数。
	StrandedRegions int
	StrandedBytes   int64
	// ChainBroken 表示在某处遇到无法接续的尾标，其后不再承认提交。
	ChainBroken bool
	// Regions 两个分区首尾相接的全部物理区间记账（按数据、目录顺序）。
	Regions []Region
	// RejectedTails 校验失败的完整尾标。
	RejectedTails []RejectedTail
}

// Archive 是一次挂载后的归档访问句柄；所有公开方法并发安全。
//
// 典型用法：
//
//	tape := tapearchive.NewMemTape()            // 或 OpenFileTape(dir)
//	a, err := tapearchive.Open(tape)            // 挂载并恢复
//	g, err := a.AppendOrder(tapearchive.Order{ID: "O-1", Objects: ...})
//	content, err := a.ReadObject(g.Number, "key")
//	a2, err := a.Remount()                      // 掉电/重试后重新挂载
type Archive struct {
	tape *Tape

	mu sync.Mutex

	dataScan    *scanResult
	catalogScan *scanResult

	gens       []Generation
	genByNum   map[uint64]Generation
	orderToGen map[string]uint64

	report RecoveryReport
}

// Open 挂载虚拟带并执行崩溃恢复：扫描两个分区、重同步断帧、校验
// 双侧记录齐全与尾标哈希链，构建可按代次读取的逻辑视图。
func Open(tape *Tape) (*Archive, error) {
	if tape == nil || tape.Data == nil || tape.Catalog == nil {
		return nil, errors.New("tapearchive: Open requires a Tape with non-nil Data and Catalog partitions")
	}
	dataScan, err := scanPartition(tape.Data)
	if err != nil {
		return nil, fmt.Errorf("mount: scan data partition: %w", err)
	}
	catalogScan, err := scanPartition(tape.Catalog)
	if err != nil {
		return nil, fmt.Errorf("mount: scan catalog partition: %w", err)
	}
	a := &Archive{
		tape:        tape,
		dataScan:    dataScan,
		catalogScan: catalogScan,
		genByNum:    make(map[uint64]Generation),
		orderToGen:  make(map[string]uint64),
	}
	if err := a.recoverLocked(); err != nil {
		return nil, err
	}
	return a, nil
}

// Remount 在同一条虚拟带上重新扫描恢复，等价于用 Open(a.tape) 开新句柄，
// 用于模拟掉电后重新挂载并区分新旧逻辑末端。
func (a *Archive) Remount() (*Archive, error) {
	return Open(a.tape)
}

// Tape 返回当前挂载使用的虚拟带。
func (a *Archive) Tape() *Tape { return a.tape }

// Report 返回本次挂载的恢复报告（值副本；切片内容只读使用）。
func (a *Archive) Report() RecoveryReport {
	a.mu.Lock()
	defer a.mu.Unlock()
	return a.report
}

// Endpoints 返回逻辑可读末端与下次物理写入点。
func (a *Archive) Endpoints() Endpoints {
	a.mu.Lock()
	defer a.mu.Unlock()
	ep := Endpoints{
		PhysicalDataEnd:    a.tape.Data.Len(),
		PhysicalCatalogEnd: a.tape.Catalog.Len(),
	}
	if n := len(a.gens); n > 0 {
		last := a.gens[n-1]
		ep.LogicalGeneration = last.Number
		ep.LogicalTailOffset = last.TailOffset
		ep.LogicalTailEnd = last.TailOffset + int64(last.TailLength)
		for _, g := range a.gens {
			for _, ref := range g.Objects {
				if end := ref.DataOffset + int64(ref.DataFrameLength); end > ep.LogicalDataEnd {
					ep.LogicalDataEnd = end
				}
			}
		}
	}
	return ep
}

// Generations 返回按链条顺序排列的全部已提交代次快照。
func (a *Archive) Generations() []Generation {
	a.mu.Lock()
	defer a.mu.Unlock()
	out := make([]Generation, len(a.gens))
	for i, g := range a.gens {
		out[i] = g
		out[i].Objects = append([]ObjectRef(nil), g.Objects...)
	}
	return out
}

// Generation 返回指定代次（从 1 开始）的提交元数据与对象引用。
func (a *Archive) Generation(number uint64) (Generation, error) {
	a.mu.Lock()
	defer a.mu.Unlock()
	g, ok := a.genByNum[number]
	if !ok {
		return Generation{}, fmt.Errorf("%w: %d", ErrGenerationNotFound, number)
	}
	g.Objects = append([]ObjectRef(nil), g.Objects...)
	return g, nil
}

// ReadObject 按已提交代次与对象键从数据分区物理带位读取内容，并校验
// 长度与 SHA-256 摘要。返回的字节是独立副本。
func (a *Archive) ReadObject(generation uint64, key string) ([]byte, error) {
	a.mu.Lock()
	g, ok := a.genByNum[generation]
	a.mu.Unlock()
	if !ok {
		return nil, fmt.Errorf("%w: generation %d", ErrGenerationNotFound, generation)
	}
	var ref *ObjectRef
	for i := range g.Objects {
		if g.Objects[i].Key == key {
			ref = &g.Objects[i]
			break
		}
	}
	if ref == nil {
		return nil, fmt.Errorf("%w: key %q in generation %d", ErrObjectNotFound, key, generation)
	}

	raw := make([]byte, ref.DataFrameLength)
	if _, err := io.ReadFull(io.NewSectionReader(a.tape.Data, ref.DataOffset, int64(ref.DataFrameLength)), raw); err != nil {
		return nil, fmt.Errorf("read data record for gen=%d key=%q at %d: %w",
			generation, key, ref.DataOffset, err)
	}
	frame, err := parseFrameAtBytes(raw, 0)
	if err != nil {
		return nil, fmt.Errorf("verify data frame for gen=%d key=%q: %w", generation, key, err)
	}
	if frame.Kind != KindData {
		return nil, fmt.Errorf("tapearchive: expected data frame at offset %d, got kind %v", ref.DataOffset, frame.Kind)
	}
	body, err := decodeDataBody(frame.Body())
	if err != nil {
		return nil, fmt.Errorf("decode data record for gen=%d key=%q: %w", generation, key, err)
	}
	if body.Key != key || body.OrderID != g.OrderID {
		return nil, fmt.Errorf("tapearchive: data record identity mismatch for key %q", key)
	}
	if body.ContentLen != ref.ContentLength || body.Digest != ref.Digest {
		return nil, fmt.Errorf("%w: metadata disagreement for key %q", ErrChecksumMismatch, key)
	}
	if sha256.Sum256(body.Content) != ref.Digest {
		return nil, fmt.Errorf("%w: sha256 of stored content does not match record digest for key %q", ErrChecksumMismatch, key)
	}
	return append([]byte(nil), body.Content...), nil
}

// ReadGenerationObjects 按目录顺序返回某代次全部对象的键与内容。
func (a *Archive) ReadGenerationObjects(generation uint64) ([]Object, error) {
	g, err := a.Generation(generation)
	if err != nil {
		return nil, err
	}
	out := make([]Object, 0, len(g.Objects))
	for _, ref := range g.Objects {
		content, err := a.ReadObject(generation, ref.Key)
		if err != nil {
			return nil, err
		}
		out = append(out, Object{Key: ref.Key, Content: content})
	}
	return out, nil
}

// AppendOrder 成组追加一张归档单。
//
// 若 Order.ID 已在本挂载视图中以相同内容提交，则幂等返回既有代次且不
// 写任何带位；若同一 ID 对应不同内容则返回 ErrOrderIDConflict。
// 若上一次同 ID 尝试只留下孤立记录（未形成连续提交），本次调用会在
// 两个分区的真实物理末端之后追加全新一组，旧带位原样保留为占用。
func (a *Archive) AppendOrder(order Order) (Generation, error) {
	if err := validateOrder(order); err != nil {
		return Generation{}, err
	}

	a.mu.Lock()
	defer a.mu.Unlock()

	if num, ok := a.orderToGen[order.ID]; ok {
		existing := a.gens[num-1]
		if orderMatches(existing, order) {
			return existing, nil
		}
		return Generation{}, fmt.Errorf("%w: order %q was committed as generation %d with a different object set",
			ErrOrderIDConflict, order.ID, num)
	}
	return a.appendGroupLocked(order)
}

func validateOrder(order Order) error {
	// 空 ID 非法；含空白的 ID 视为合法幂等键且不做裁剪。
	if order.ID == "" {
		return fmt.Errorf("%w: order ID is empty", ErrInvalidOrder)
	}
	if len(order.ID) > 0xffff {
		return fmt.Errorf("%w: order ID too long (%d bytes)", ErrInvalidOrder, len(order.ID))
	}
	if len(order.Objects) == 0 {
		return fmt.Errorf("%w: order %q contains no objects", ErrInvalidOrder, order.ID)
	}
	seen := make(map[string]struct{}, len(order.Objects))
	for i, obj := range order.Objects {
		if obj.Key == "" {
			return fmt.Errorf("%w: order %q object #%d has empty key", ErrInvalidOrder, order.ID, i)
		}
		if len(obj.Key) > 0xffff {
			return fmt.Errorf("%w: order %q key %q too long (%d bytes)", ErrInvalidOrder, order.ID, obj.Key, len(obj.Key))
		}
		if _, dup := seen[obj.Key]; dup {
			return fmt.Errorf("%w: order %q contains duplicate object key %q", ErrInvalidOrder, order.ID, obj.Key)
		}
		seen[obj.Key] = struct{}{}
	}
	return nil
}

func orderMatches(g Generation, order Order) bool {
	if g.OrderID != order.ID || len(g.Objects) != len(order.Objects) {
		return false
	}
	for i, obj := range order.Objects {
		ref := g.Objects[i]
		if ref.Key != obj.Key || ref.ContentLength != uint64(len(obj.Content)) {
			return false
		}
		if ref.Digest != sha256.Sum256(obj.Content) {
			return false
		}
	}
	return true
}

// appendGroupLocked 执行三阶段成组写入。调用方持有 a.mu。
func (a *Archive) appendGroupLocked(order Order) (Generation, error) {
	generation := uint64(len(a.gens) + 1)
	var prevHash [32]byte
	if len(a.gens) > 0 {
		prevHash = a.gens[len(a.gens)-1].TailHash
	}

	refs := make([]ObjectRef, 0, len(order.Objects))
	dataRegions := make([]Region, 0, len(order.Objects))

	// 阶段 1：数据分区——先写含长度与内容摘要的数据记录。
	for _, obj := range order.Objects {
		body, err := encodeDataBody(order.ID, obj.Key, obj.Content)
		if err != nil {
			return Generation{}, fmt.Errorf("encode data record for %q/%q: %w", order.ID, obj.Key, err)
		}
		frame, err := encodeFrame(KindData, body)
		if err != nil {
			return Generation{}, fmt.Errorf("frame data record for %q/%q: %w", order.ID, obj.Key, err)
		}
		off, err := a.tape.Data.Append(frame)
		if err != nil {
			return Generation{}, fmt.Errorf("append data record for order %q key %q: %w", order.ID, obj.Key, err)
		}
		digest := sha256.Sum256(obj.Content)
		refs = append(refs, ObjectRef{
			Key:             obj.Key,
			DataOffset:      off,
			DataFrameLength: len(frame),
			ContentLength:   uint64(len(obj.Content)),
			Digest:          digest,
		})
		dataRegions = append(dataRegions, Region{
			Partition: DataPartitionName, Start: off, End: off + int64(len(frame)), Kind: KindData,
		})
	}

	// 阶段 2：目录分区——追加引用物理带位的目录条目。
	catalogFrames := make([][]byte, 0, len(refs))
	catalogRegions := make([]Region, 0, len(refs)+1)
	catalogHash := sha256.New()
	for i := range refs {
		ref := &refs[i]
		body, err := encodeCatalogBody(order.ID, ref.Key, ref.DataOffset,
			ref.DataFrameLength, ref.ContentLength, ref.Digest)
		if err != nil {
			return Generation{}, fmt.Errorf("encode catalog entry for %q: %w", ref.Key, err)
		}
		frame, err := encodeFrame(KindCatalog, body)
		if err != nil {
			return Generation{}, fmt.Errorf("frame catalog entry for %q: %w", ref.Key, err)
		}
		off, err := a.tape.Catalog.Append(frame)
		if err != nil {
			return Generation{}, fmt.Errorf("append catalog entry for order %q key %q: %w", order.ID, ref.Key, err)
		}
		ref.CatalogOffset = off
		ref.CatalogFrameLength = len(frame)
		catalogFrames = append(catalogFrames, frame)
		_, _ = catalogHash.Write(frame) // 与恢复侧 sha256(拼接完整目录帧) 一致
		catalogRegions = append(catalogRegions, Region{
			Partition: CatalogPartitionName, Start: off, End: off + int64(len(frame)), Kind: KindCatalog,
		})
	}
	var groupCatalogHash [32]byte
	copy(groupCatalogHash[:], catalogHash.Sum(nil))

	// 阶段 3：目录分区——写入按前次提交串联的组尾标。
	tailBody, err := encodeTailBody(order.ID, generation, prevHash, groupCatalogHash, len(refs))
	if err != nil {
		return Generation{}, fmt.Errorf("encode tail for order %q: %w", order.ID, err)
	}
	tailFrame, err := encodeFrame(KindTail, tailBody)
	if err != nil {
		return Generation{}, fmt.Errorf("frame tail for order %q: %w", order.ID, err)
	}
	tailOff, err := a.tape.Catalog.Append(tailFrame)
	if err != nil {
		return Generation{}, fmt.Errorf("append group tail for order %q: %w", order.ID, err)
	}
	tailHash := sha256.Sum256(tailFrame)
	catalogRegions = append(catalogRegions, Region{
		Partition: CatalogPartitionName, Start: tailOff, End: tailOff + int64(len(tailFrame)), Kind: KindTail,
	})

	g := Generation{
		Number:       generation,
		OrderID:      order.ID,
		TailOffset:   tailOff,
		TailLength:   len(tailFrame),
		PrevTailHash: prevHash,
		TailHash:     tailHash,
		CatalogHash:  groupCatalogHash,
		Objects:      refs,
	}
	a.gens = append(a.gens, g)
	a.genByNum[g.Number] = g
	a.orderToGen[order.ID] = g.Number

	// 增量刷新本次挂载报告中的记账（Report 仍以挂载扫描为主体）。
	a.report.CommittedGenerations = len(a.gens)
	a.report.CompleteDataRecords += len(refs)
	a.report.CompleteCatalogEntries += len(refs)
	a.report.CompleteTailMarkers++
	a.report.DataSize = a.tape.Data.Len()
	a.report.CatalogSize = a.tape.Catalog.Len()
	a.report.Regions = append(a.report.Regions, dataRegions...)
	a.report.Regions = append(a.report.Regions, catalogRegions...)

	return g, nil
}

// recoverLocked 依据扫描结果构建逻辑提交视图。Open 调用时无需持锁
// （Archive 尚未发布），这里仍按锁内不变量书写。
func (a *Archive) recoverLocked() error {
	ds, cs := a.dataScan, a.catalogScan

	// 索引数据分区的全部完整帧与其解码体。
	dataFrameAt := make(map[int64]*Frame, len(ds.Frames))
	dataBodyAt := make(map[int64]dataBody, len(ds.Frames))
	dataFrameCount, catalogEntryCount, tailCount := 0, 0, 0
	for _, f := range ds.Frames {
		if f.Kind != KindData {
			continue
		}
		dataFrameCount++
		dataFrameAt[f.Offset] = f
		body, err := decodeDataBody(f.Body())
		if err != nil {
			continue // CRC 合法但体不可解码；交叉引用校验会拒绝相关提交
		}
		if sha256.Sum256(body.Content) != body.Digest {
			continue // 摘要不自洽，视为不可用数据帧
		}
		dataBodyAt[f.Offset] = body
	}
	for _, f := range cs.Frames {
		switch f.Kind {
		case KindCatalog:
			catalogEntryCount++
		case KindTail:
			tailCount++
		}
	}

	committedDataOffsets := make(map[int64]struct{})
	committedCatalogOffsets := make(map[int64]struct{})
	rejected := make([]RejectedTail, 0)
	chainTip := [32]byte{} // 创世链接值为全零
	chainBroken := false

	// 沿目录物理顺序遍历尾标；每个尾标核验其紧邻的 CatalogCount 条目录帧。
	for i := 0; i < len(cs.Frames); i++ {
		tailFrame := cs.Frames[i]
		if tailFrame.Kind != KindTail {
			continue
		}
		tail, err := decodeTailBody(tailFrame.Body())
		if err != nil {
			rejected = append(rejected, RejectedTail{Offset: tailFrame.Offset, Reason: "undecodable tail body: " + err.Error()})
			chainBroken = true
			break
		}

		wantGeneration := uint64(len(a.gens) + 1)
		count := int(tail.CatalogCount)
		start := i - count

		var reason string
		var refs []ObjectRef
		catalogHash := sha256.New()
		valid := count > 0 && start >= 0

		if valid {
			candidates := cs.Frames[start:i]
			for j, cf := range candidates {
				if cf.Kind != KindCatalog {
					valid = false
					reason = fmt.Sprintf("group window at tail %d contains non-catalog frame at index %d", tailFrame.Offset, j)
					break
				}
				_, _ = catalogHash.Write(cf.Raw)
				entry, derr := decodeCatalogBody(cf.Body())
				if derr != nil {
					valid = false
					reason = fmt.Sprintf("catalog entry %d undecodable: %v", j, derr)
					break
				}
				df, ok := dataFrameAt[entry.DataOffset]
				if !ok || df.Kind != KindData {
					valid = false
					reason = fmt.Sprintf("catalog entry %d (%q) references missing data frame at offset %d", j, entry.Key, entry.DataOffset)
					break
				}
				if int(entry.DataFrameLen) != len(df.Raw) {
					valid = false
					reason = fmt.Sprintf("catalog entry %d (%q) data frame length mismatch: catalog=%d tape=%d",
						j, entry.Key, entry.DataFrameLen, len(df.Raw))
					break
				}
				db, ok := dataBodyAt[entry.DataOffset]
				if !ok {
					valid = false
					reason = fmt.Sprintf("data record at offset %d (%q) is incomplete or digest-invalid", entry.DataOffset, entry.Key)
					break
				}
				if db.OrderID != tail.OrderID || entry.OrderID != tail.OrderID {
					valid = false
					reason = fmt.Sprintf("order id mismatch for key %q: tail=%q catalog=%q data=%q",
						entry.Key, tail.OrderID, entry.OrderID, db.OrderID)
					break
				}
				if db.Key != entry.Key {
					valid = false
					reason = fmt.Sprintf("key mismatch at data offset %d: catalog=%q data=%q",
						entry.DataOffset, entry.Key, db.Key)
					break
				}
				if db.ContentLen != entry.ContentLen || db.Digest != entry.Digest {
					valid = false
					reason = fmt.Sprintf("length/digest mismatch for key %q", entry.Key)
					break
				}
				if sha256.Sum256(db.Content) != entry.Digest {
					valid = false
					reason = fmt.Sprintf("actual content digest mismatch for key %q", entry.Key)
					break
				}
				refs = append(refs, ObjectRef{
					Key:                entry.Key,
					DataOffset:         entry.DataOffset,
					DataFrameLength:    len(df.Raw),
					ContentLength:      entry.ContentLen,
					Digest:             entry.Digest,
					CatalogOffset:      cf.Offset,
					CatalogFrameLength: len(cf.Raw),
				})
			}
		} else {
			reason = fmt.Sprintf("tail at %d declares catalog count %d but only %d preceding frames",
				tailFrame.Offset, tail.CatalogCount, i)
		}

		var groupHash [32]byte
		if valid {
			copy(groupHash[:], catalogHash.Sum(nil))
			if groupHash != tail.CatalogHash {
				valid = false
				reason = fmt.Sprintf("catalog hash mismatch at tail %d", tailFrame.Offset)
			}
		}
		if valid && tail.Generation != wantGeneration {
			valid = false
			reason = fmt.Sprintf("tail generation=%d but chain position requires %d", tail.Generation, wantGeneration)
		}
		if valid && tail.PrevTailHash != chainTip {
			valid = false
			reason = fmt.Sprintf("prev-tail link mismatch at tail %d: chain requires %x, tail carries %x",
				tailFrame.Offset, chainTip[:8], tail.PrevTailHash[:8])
		}

		if !valid {
			rejected = append(rejected, RejectedTail{Offset: tailFrame.Offset, Reason: reason})
			chainBroken = true
			break // 链条在此断开，其后的尾标不可能构成自创世连续的链
		}

		g := Generation{
			Number:       wantGeneration,
			OrderID:      tail.OrderID,
			TailOffset:   tailFrame.Offset,
			TailLength:   len(tailFrame.Raw),
			PrevTailHash: tail.PrevTailHash,
			TailHash:     tailFrame.Hash(),
			CatalogHash:  tail.CatalogHash,
			Objects:      refs,
		}
		a.gens = append(a.gens, g)
		a.genByNum[g.Number] = g
		a.orderToGen[g.OrderID] = g.Number
		for _, ref := range refs {
			committedDataOffsets[ref.DataOffset] = struct{}{}
			committedCatalogOffsets[ref.CatalogOffset] = struct{}{}
		}
		chainTip = g.TailHash
	}

	orphanData, orphanCatalog, strandedRegions, strandedBytes := 0, 0, 0, int64(0)
	for _, f := range ds.Frames {
		if f.Kind == KindData {
			if _, ok := committedDataOffsets[f.Offset]; !ok {
				orphanData++
			}
		}
	}
	for _, f := range cs.Frames {
		if f.Kind == KindCatalog {
			if _, ok := committedCatalogOffsets[f.Offset]; !ok {
				orphanCatalog++
			}
		}
	}
	regions := make([]Region, 0, len(ds.Regions)+len(cs.Regions))
	regions = append(regions, ds.Regions...)
	regions = append(regions, cs.Regions...)
	for _, r := range regions {
		if r.Kind == KindUnknown {
			strandedRegions++
			strandedBytes += r.Length()
		}
	}

	a.report = RecoveryReport{
		DataSize:               ds.Size,
		CatalogSize:            cs.Size,
		CompleteDataRecords:    dataFrameCount,
		CompleteCatalogEntries: catalogEntryCount,
		CompleteTailMarkers:    tailCount,
		CommittedGenerations:   len(a.gens),
		OrphanDataRecords:      orphanData,
		OrphanCatalogEntries:   orphanCatalog,
		StrandedRegions:        strandedRegions,
		StrandedBytes:          strandedBytes,
		ChainBroken:            chainBroken,
		Regions:                regions,
		RejectedTails:          rejected,
	}
	return nil
}

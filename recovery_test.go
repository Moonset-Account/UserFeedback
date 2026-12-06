package tapearchive_test

import (
	"bytes"
	"errors"
	"strings"
	"testing"

	"tapearchive"
)

// crashAppend 在 base 之上包一层故障分区，用故障决策器尝试追加 order；
// 返回 AppendOrder 的错误（预期为包装了 ErrPowerLoss 的错误）。
// 注意：返回的 Archive 模拟“掉电后失效”，调用方应重新 Open(base)。
func crashAppend(t *testing.T, base *tapearchive.Tape, order tapearchive.Order,
	decider tapearchive.FaultDecider) error {
	t.Helper()
	faulty := &tapearchive.Tape{
		Data:    tapearchive.NewCrashPartition(base.Data, decider),
		Catalog: tapearchive.NewCrashPartition(base.Catalog, decider),
	}
	a, err := tapearchive.Open(faulty)
	if err != nil {
		t.Fatalf("open faulty tape: %v", err)
	}
	_, err = a.AppendOrder(order)
	return err
}

// regionLengths 汇总报告中各分区 KindUnknown 区间长度。
func strandedLengths(rep tapearchive.RecoveryReport, partition string) []int64 {
	var out []int64
	for _, r := range rep.Regions {
		if r.Partition == partition && r.Kind == tapearchive.KindUnknown {
			out = append(out, r.Length())
		}
	}
	return out
}

func regionCoveredExactly(t *testing.T, rep tapearchive.RecoveryReport) {
	t.Helper()
	for _, part := range []string{tapearchive.DataPartitionName, tapearchive.CatalogPartitionName} {
		var covered int64
		var size int64
		for _, r := range rep.Regions {
			if r.Partition != part {
				continue
			}
			if r.Start != covered {
				t.Fatalf("regions of %s are not contiguous: expected start %d got %d (region %+v)",
					part, covered, r.Start, r)
			}
			covered = r.End
		}
		if part == tapearchive.DataPartitionName {
			size = rep.DataSize
		} else {
			size = rep.CatalogSize
		}
		if covered != size {
			t.Fatalf("regions of %s cover %d bytes but partition size is %d", part, covered, size)
		}
	}
}

// TestCrashPrefixMatrix 覆盖题面要求的各掉电窗口：任一分区末笔前缀
// （帧头残缺 / 帧尾残缺 / 零前缀）以及“整帧落带但应答丢失”的歧义窗口。
func TestCrashPrefixMatrix(t *testing.T) {
	order := tapearchive.Order{ID: "CRASH-ORDER", Objects: []tapearchive.Object{
		{Key: "k1", Content: []byte("one")},
		{Key: "k2", Content: synthContent("crash-k2", 3000)},
	}}

	t.Run("data first record 3-byte prefix", func(t *testing.T) {
		base := tapearchive.NewMemTape()
		err := crashAppend(t, base, order,
			tapearchive.CrashOnWrite(tapearchive.DataPartitionName, 1, tapearchive.KindData, 3))
		if !errors.Is(err, tapearchive.ErrPowerLoss) {
			t.Fatalf("want ErrPowerLoss, got %v", err)
		}
		a := mustOpen(t, base)
		rep := a.Report()
		if rep.CommittedGenerations != 0 {
			t.Fatalf("prefix crash must not commit, got %d gens", rep.CommittedGenerations)
		}
		if got := strandedLengths(rep, tapearchive.DataPartitionName); len(got) != 1 || got[0] != 3 {
			t.Fatalf("want one 3-byte data stranded region, got %v", got)
		}
		if rep.CatalogSize != 0 {
			t.Fatalf("catalog must be untouched in data-phase crash, size=%d", rep.CatalogSize)
		}
		ep := a.Endpoints()
		if ep.LogicalGeneration != 0 || ep.PhysicalDataEnd != 3 {
			t.Fatalf("endpoints after prefix crash unexpected: %+v", ep)
		}
		// 重试同一归档单：新记录必须从物理偏移 3 开始，旧前缀保留。
		g := mustAppend(t, a, order)
		if g.Number != 1 || g.Objects[0].DataOffset != 3 {
			t.Fatalf("retry must append after stranded prefix at offset 3, got gen=%+v", g)
		}
		if got, err := a.ReadObject(1, "k2"); err != nil || !bytes.Equal(got, order.Objects[1].Content) {
			t.Fatalf("retry read k2 failed: err=%v", err)
		}
		if final := readPartitionAll(t, base.Data); !bytes.Equal(final[:3], []byte{0x54, 0x44, 0x41}) {
			t.Fatalf("old prefix bytes changed/disappeared: %x", final[:3])
		}
		regionCoveredExactly(t, a.Report())
	})

	t.Run("data second record short header prefix", func(t *testing.T) {
		base := tapearchive.NewMemTape()
		err := crashAppend(t, base, order,
			tapearchive.CrashOnWrite(tapearchive.DataPartitionName, 2, tapearchive.KindData, 13))
		if !errors.Is(err, tapearchive.ErrPowerLoss) {
			t.Fatalf("want ErrPowerLoss, got %v", err)
		}
		a := mustOpen(t, base)
		rep := a.Report()
		if rep.CommittedGenerations != 0 {
			t.Fatalf("short-header crash must not commit, got %d", rep.CommittedGenerations)
		}
		if rep.CompleteDataRecords != 1 || rep.OrphanDataRecords != 1 {
			t.Fatalf("want 1 complete orphan data record, report=%+v", rep)
		}
		if got := strandedLengths(rep, tapearchive.DataPartitionName); len(got) != 1 || got[0] != 13 {
			t.Fatalf("want one 13-byte stranded region, got %v", got)
		}
		oldPhysical := base.Data.Len()
		g := mustAppend(t, a, order)
		if g.Objects[0].DataOffset != oldPhysical {
			t.Fatalf("retry first data offset=%d must equal physical end %d (orphan occupancy kept)",
				g.Objects[0].DataOffset, oldPhysical)
		}
		for _, obj := range order.Objects {
			got, err := a.ReadObject(1, obj.Key)
			if err != nil {
				t.Fatalf("retry read %q: %v", obj.Key, err)
			}
			if !bytes.Equal(got, obj.Content) {
				t.Fatalf("retry content mismatch for %q", obj.Key)
			}
		}
	})

	t.Run("catalog first entry tail-truncated", func(t *testing.T) {
		base := tapearchive.NewMemTape()
		decider := func(pn string, idx int, k tapearchive.FrameKind, frame []byte) tapearchive.Fault {
			if pn == tapearchive.CatalogPartitionName && idx == 1 && k == tapearchive.KindCatalog {
				return tapearchive.Fault{Persist: len(frame) - 3, Crash: true}
			}
			return tapearchive.NoFault
		}
		if err := crashAppend(t, base, order, decider); !errors.Is(err, tapearchive.ErrPowerLoss) {
			t.Fatalf("want ErrPowerLoss, got %v", err)
		}
		a := mustOpen(t, base)
		rep := a.Report()
		if rep.CommittedGenerations != 0 {
			t.Fatalf("catalog-prefix crash must not commit, got %d", rep.CommittedGenerations)
		}
		if rep.CompleteDataRecords != 2 || rep.OrphanDataRecords != 2 {
			t.Fatalf("both data records must be complete orphans, report=%+v", rep)
		}
		catGaps := strandedLengths(rep, tapearchive.CatalogPartitionName)
		if len(catGaps) != 1 || catGaps[0] <= 0 {
			t.Fatalf("want one positive catalog stranded region, got %v", catGaps)
		}
		if rep.CatalogSize != catGaps[0] {
			t.Fatalf("catalog partition contains only the torn prefix: size=%d gap=%d", rep.CatalogSize, catGaps[0])
		}
		pcBefore := base.Catalog.Len()
		g := mustAppend(t, a, order)
		if g.Objects[0].CatalogOffset != pcBefore {
			t.Fatalf("retry catalog first offset=%d must equal physical catalog end %d",
				g.Objects[0].CatalogOffset, pcBefore)
		}
		if got, err := a.ReadObject(1, "k1"); err != nil || !bytes.Equal(got, order.Objects[0].Content) {
			t.Fatalf("retry read k1 failed: err=%v", err)
		}
	})

	t.Run("group tail prefix torn", func(t *testing.T) {
		base := tapearchive.NewMemTape()
		decider := func(pn string, idx int, k tapearchive.FrameKind, frame []byte) tapearchive.Fault {
			if pn == tapearchive.CatalogPartitionName && k == tapearchive.KindTail {
				return tapearchive.Fault{Persist: len(frame) - 5, Crash: true}
			}
			return tapearchive.NoFault
		}
		if err := crashAppend(t, base, order, decider); !errors.Is(err, tapearchive.ErrPowerLoss) {
			t.Fatalf("want ErrPowerLoss, got %v", err)
		}
		a := mustOpen(t, base)
		rep := a.Report()
		if rep.CommittedGenerations != 0 {
			t.Fatalf("torn tail must not be a commit, got %d", rep.CommittedGenerations)
		}
		if rep.CompleteCatalogEntries != 2 || rep.CompleteTailMarkers != 0 {
			t.Fatalf("all catalog entries complete but tail torn: report=%+v", rep)
		}
		if rep.OrphanCatalogEntries != 2 || rep.OrphanDataRecords != 2 {
			t.Fatalf("data+catalog of unfinished group must be orphans: report=%+v", rep)
		}
		if got := strandedLengths(rep, tapearchive.CatalogPartitionName); len(got) != 1 || got[0] <= 0 {
			t.Fatalf("want one catalog tail stranded region, got %v", got)
		}
		// 重试成功后链条从创世开始，内容完整可读。
		g := mustAppend(t, a, order)
		if g.Number != 1 || g.PrevTailHash != [32]byte{} {
			t.Fatalf("retry after torn tail should be genesis commit: %+v", g)
		}
		objs, err := a.ReadGenerationObjects(1)
		if err != nil || len(objs) != 2 {
			t.Fatalf("retry read generation failed: objs=%d err=%v", len(objs), err)
		}
	})

	t.Run("zero-length prefix leaves occupancy zero but retry works", func(t *testing.T) {
		base := tapearchive.NewMemTape()
		err := crashAppend(t, base, order,
			tapearchive.CrashOnWrite(tapearchive.DataPartitionName, 1, tapearchive.KindData, 0))
		if !errors.Is(err, tapearchive.ErrPowerLoss) {
			t.Fatalf("want ErrPowerLoss, got %v", err)
		}
		a := mustOpen(t, base)
		if a.Endpoints().PhysicalDataEnd != 0 {
			t.Fatal("zero prefix should leave no bytes")
		}
		g := mustAppend(t, a, order)
		if g.Number != 1 {
			t.Fatalf("retry after zero prefix should commit gen1, got %d", g.Number)
		}
	})

	t.Run("full tail persisted but power loss reported is ambiguous commit", func(t *testing.T) {
		base := tapearchive.NewMemTape()
		// 尾标整帧落带后才返回掉电：提交在物理上已经完整。
		err := crashAppend(t, base, order,
			tapearchive.CrashOnFrame(tapearchive.CatalogPartitionName, tapearchive.KindTail, -1))
		if !errors.Is(err, tapearchive.ErrPowerLoss) {
			t.Fatalf("want ErrPowerLoss, got %v", err)
		}
		a := mustOpen(t, base)
		rep := a.Report()
		if rep.CommittedGenerations != 1 || rep.ChainBroken {
			t.Fatalf("complete tail must recover as committed generation: report=%+v", rep)
		}
		g := a.Generations()[0]
		if g.OrderID != order.ID || len(g.Objects) != 2 {
			t.Fatalf("recovered ambiguous commit unexpected: %+v", g)
		}
		for _, obj := range order.Objects {
			got, err := a.ReadObject(1, obj.Key)
			if err != nil || !bytes.Equal(got, obj.Content) {
				t.Fatalf("read ambiguous commit %q failed: err=%v", obj.Key, err)
			}
		}
		// 客户端用同一归档单重试：幂等命中已提交代次，旧带位不消失也不重复写。
		dataLen, catLen := base.Data.Len(), base.Catalog.Len()
		replay, err := a.AppendOrder(order)
		if err != nil {
			t.Fatalf("idempotent retry of ambiguous commit: %v", err)
		}
		if replay.TailHash != g.TailHash {
			t.Fatal("retry must return the existing committed generation")
		}
		if base.Data.Len() != dataLen || base.Catalog.Len() != catLen {
			t.Fatal("idempotent retry must not append or overwrite")
		}
	})
}

// TestCrashRetryInterleavingAcrossMounts 是题面核心交错场景：
// 一个已提交代次之后，同一归档单 B 连续经历三种掉电窗口（数据前缀、
// 目录前缀、尾标前缀），每次都重新挂载；最后干净重试成功，再追加 C，
// 并再次挂载。全程断言旧带位字节前缀不变、孤立记录计入占用、逻辑末端
// 与物理写入点被正确区分、哈希链跨多次挂载连续。
func TestCrashRetryInterleavingAcrossMounts(t *testing.T) {
	base := tapearchive.NewMemTape()

	// 代次 1：归档单 A 正常提交。
	a0 := mustOpen(t, base)
	orderA := tapearchive.Order{ID: "ORD-A", Objects: []tapearchive.Object{
		{Key: "a1", Content: []byte("alpha-content")},
		{Key: "a2", Content: synthContent("a2", 8000)},
	}}
	g1 := mustAppend(t, a0, orderA)

	dataSnaps := make(map[string][]byte)
	catSnaps := make(map[string][]byte)
	snap := func(label string) {
		dataSnaps[label] = readPartitionAll(t, base.Data)
		catSnaps[label] = readPartitionAll(t, base.Catalog)
	}
	snap("after-A")

	orderB := tapearchive.Order{ID: "ORD-B", Objects: []tapearchive.Object{
		{Key: "b1", Content: []byte("bravo-1")},
		{Key: "b2", Content: synthContent("b2", 12000)},
	}}

	// B#1：数据分区第 2 条记录仅落 13 字节前缀（不足 16 字节帧头）。
	err := crashAppend(t, base, orderB,
		tapearchive.CrashOnWrite(tapearchive.DataPartitionName, 2, tapearchive.KindData, 13))
	if !errors.Is(err, tapearchive.ErrPowerLoss) {
		t.Fatalf("B#1 expected power loss, got %v", err)
	}
	a1 := mustOpen(t, base)
	rep1 := a1.Report()
	if rep1.CommittedGenerations != 1 || rep1.ChainBroken {
		t.Fatalf("after B#1 only A must be committed: %+v", rep1)
	}
	if rep1.CompleteDataRecords != 3 || rep1.OrphanDataRecords != 1 {
		t.Fatalf("after B#1 data frames/orphans wrong: %+v", rep1)
	}
	if got := strandedLengths(rep1, tapearchive.DataPartitionName); len(got) != 1 || got[0] != 13 {
		t.Fatalf("after B#1 stranded data regions=%v want [13]", got)
	}
	ep1 := a1.Endpoints()
	if ep1.LogicalGeneration != 1 {
		t.Fatalf("logical end must stay gen1, got %+v", ep1)
	}
	if ep1.PhysicalDataEnd != base.Data.Len() || ep1.PhysicalCatalogEnd != base.Catalog.Len() {
		t.Fatalf("physical endpoints must equal partition lengths: %+v", ep1)
	}
	// 数据侧已有孤立占用，物理数据末端必须越过 A 的逻辑数据末端；
	// 目录侧 B 尚未写入，物理目录末端仍等于 A 尾标末端。
	if ep1.PhysicalDataEnd <= ep1.LogicalDataEnd {
		t.Fatalf("physical data end %d should exceed logical data end %d (orphan occupancy)",
			ep1.PhysicalDataEnd, ep1.LogicalDataEnd)
	}
	if ep1.PhysicalCatalogEnd != ep1.LogicalTailEnd {
		t.Fatalf("catalog untouched by B#1: physical %d logical tail %d",
			ep1.PhysicalCatalogEnd, ep1.LogicalTailEnd)
	}
	snap("after-B1")

	// B#2：数据两条完整落带后，目录第 1 条条目仅留 len-3 前缀。
	crashCatalogNearEnd := func(pn string, idx int, k tapearchive.FrameKind, frame []byte) tapearchive.Fault {
		if pn == tapearchive.CatalogPartitionName && idx == 1 && k == tapearchive.KindCatalog {
			return tapearchive.Fault{Persist: len(frame) - 3, Crash: true}
		}
		return tapearchive.NoFault
	}
	if err := crashAppend(t, base, orderB, crashCatalogNearEnd); !errors.Is(err, tapearchive.ErrPowerLoss) {
		t.Fatalf("B#2 expected power loss, got %v", err)
	}
	a2 := mustOpen(t, base)
	rep2 := a2.Report()
	if rep2.CommittedGenerations != 1 {
		t.Fatalf("after B#2 commits=%d want 1", rep2.CommittedGenerations)
	}
	// 完整数据帧：A×2 + B1-b1 + B2×2 = 5；其中 A×2 已提交，孤立 3。
	if rep2.CompleteDataRecords != 5 || rep2.OrphanDataRecords != 3 {
		t.Fatalf("after B#2 data accounting wrong: %+v", rep2)
	}
	if got := strandedLengths(rep2, tapearchive.DataPartitionName); len(got) != 1 || got[0] != 13 {
		t.Fatalf("B1 的 13 字节缺口应仍被重同步识别，data gaps=%v", got)
	}
	catGaps2 := strandedLengths(rep2, tapearchive.CatalogPartitionName)
	if len(catGaps2) != 1 || catGaps2[0] <= 0 {
		t.Fatalf("after B#2 catalog gaps=%v want one positive", catGaps2)
	}
	if rep2.StrandedRegions != 2 {
		t.Fatalf("after B#2 stranded regions=%d want 2", rep2.StrandedRegions)
	}
	regionCoveredExactly(t, rep2)
	snap("after-B2")

	// B#3：数据与两条目录条目完整，组尾标仅留 len-5 前缀。
	crashTailNearEnd := func(pn string, idx int, k tapearchive.FrameKind, frame []byte) tapearchive.Fault {
		if pn == tapearchive.CatalogPartitionName && k == tapearchive.KindTail {
			return tapearchive.Fault{Persist: len(frame) - 5, Crash: true}
		}
		return tapearchive.NoFault
	}
	if err := crashAppend(t, base, orderB, crashTailNearEnd); !errors.Is(err, tapearchive.ErrPowerLoss) {
		t.Fatalf("B#3 expected power loss, got %v", err)
	}
	a3 := mustOpen(t, base)
	rep3 := a3.Report()
	if rep3.CommittedGenerations != 1 || rep3.ChainBroken {
		t.Fatalf("after B#3 only A committed and chain intact: %+v", rep3)
	}
	// 完整数据帧 7（+B3×2），孤立 5；完整目录条目 4（A×2+B3×2），孤立 2；
	// 完整尾标仍只有 T_A；残缺区间 3（数据 1 + 目录 2）。
	if rep3.CompleteDataRecords != 7 || rep3.OrphanDataRecords != 5 {
		t.Fatalf("after B#3 data accounting wrong: %+v", rep3)
	}
	if rep3.CompleteCatalogEntries != 4 || rep3.OrphanCatalogEntries != 2 || rep3.CompleteTailMarkers != 1 {
		t.Fatalf("after B#3 catalog accounting wrong: %+v", rep3)
	}
	if rep3.StrandedRegions != 3 {
		t.Fatalf("after B#3 stranded regions=%d want 3", rep3.StrandedRegions)
	}
	ep3 := a3.Endpoints()
	if ep3.LogicalGeneration != 1 {
		t.Fatalf("logical end must remain gen1 after B#3, got %+v", ep3)
	}
	if ep3.PhysicalDataEnd <= ep3.LogicalDataEnd || ep3.PhysicalCatalogEnd <= ep3.LogicalTailEnd {
		t.Fatalf("all B#3 bytes are occupancy beyond logical end: %+v", ep3)
	}
	regionCoveredExactly(t, rep3)
	snap("after-B3")

	// B#4：干净重试同一归档单。先记录物理写入点，新组必须从该点之后追加。
	pdBefore := base.Data.Len()
	pcBefore := base.Catalog.Len()
	a4 := mustOpen(t, base)
	g2 := mustAppend(t, a4, orderB)
	if g2.Number != 2 || g2.OrderID != "ORD-B" || len(g2.Objects) != 2 {
		t.Fatalf("B#4 should commit generation 2: %+v", g2)
	}
	if g2.PrevTailHash != g1.TailHash {
		t.Fatal("B#4 tail must chain to committed A tail, not to any torn marker")
	}
	if g2.Objects[0].DataOffset != pdBefore {
		t.Fatalf("B#4 first data offset=%d must equal next physical data write point %d",
			g2.Objects[0].DataOffset, pdBefore)
	}
	if g2.Objects[0].CatalogOffset != pcBefore {
		t.Fatalf("B#4 first catalog offset=%d must equal next physical catalog write point %d",
			g2.Objects[0].CatalogOffset, pcBefore)
	}
	for _, ref := range g2.Objects {
		if ref.DataOffset < pdBefore || ref.DataOffset+int64(ref.DataFrameLength) > base.Data.Len() {
			t.Fatalf("B#4 data range %+v overlaps or exceeds physical partition", ref)
		}
	}
	// 新提交内容与旧代次 A 内容都能正确读取。
	for _, obj := range orderB.Objects {
		got, err := a4.ReadObject(2, obj.Key)
		if err != nil {
			t.Fatalf("read B gen2 %q: %v", obj.Key, err)
		}
		if !bytes.Equal(got, obj.Content) {
			t.Fatalf("B content mismatch for %q", obj.Key)
		}
	}
	gotA2, err := a4.ReadObject(1, "a2")
	if err != nil || !bytes.Equal(gotA2, orderA.Objects[1].Content) {
		t.Fatalf("A gen1 a2 must survive interleaving: err=%v", err)
	}

	// 核心不变量：每个历史时刻的完整分区字节前缀，在最终带上必须原样存在
	// —— 重试从不覆盖旧带位。
	finalData := readPartitionAll(t, base.Data)
	finalCatalog := readPartitionAll(t, base.Catalog)
	for label, snapBytes := range dataSnaps {
		if len(finalData) < len(snapBytes) || !bytes.Equal(finalData[:len(snapBytes)], snapBytes) {
			t.Fatalf("data append-only prefix invariant broken at snapshot %q", label)
		}
	}
	for label, snapBytes := range catSnaps {
		if len(finalCatalog) < len(snapBytes) || !bytes.Equal(finalCatalog[:len(snapBytes)], snapBytes) {
			t.Fatalf("catalog append-only prefix invariant broken at snapshot %q", label)
		}
	}
	// B#1 留下的 13 字节短前缀仍位于其原始偏移且内容未变。
	repAfterB4 := a4.Report()
	var b1Gap *tapearchive.Region
	for i := range repAfterB4.Regions {
		r := repAfterB4.Regions[i]
		if r.Partition == tapearchive.DataPartitionName && r.Kind == tapearchive.KindUnknown && r.Length() == 13 {
			b1Gap = &r
		}
	}
	if b1Gap == nil {
		t.Fatal("B#1 13-byte stranded region not found after B#4")
	}
	afterB1Data := dataSnaps["after-B1"]
	if !bytes.Equal(finalData[b1Gap.Start:b1Gap.End], afterB1Data[b1Gap.Start:b1Gap.End]) {
		t.Fatal("B#1 stranded prefix bytes changed at original offset")
	}

	// 再次挂载：恢复视图应为 A=1、B=2，孤立记账与区间完整。
	a5 := mustOpen(t, base)
	repF := a5.Report()
	if repF.CommittedGenerations != 2 || repF.ChainBroken || len(repF.RejectedTails) != 0 {
		t.Fatalf("final remount should show 2 continuous commits: %+v", repF)
	}
	if repF.OrphanDataRecords != 5 {
		t.Fatalf("orphan data records=%d want 5 (B1-b1,B2×2,B3×2)", repF.OrphanDataRecords)
	}
	if repF.OrphanCatalogEntries != 2 {
		t.Fatalf("orphan catalog entries=%d want 2 (B3 c1,c2)", repF.OrphanCatalogEntries)
	}
	if repF.StrandedRegions != 3 {
		t.Fatalf("stranded regions=%d want 3", repF.StrandedRegions)
	}
	regionCoveredExactly(t, repF)
	gs5 := a5.Generations()
	if len(gs5) != 2 || gs5[0].OrderID != "ORD-A" || gs5[1].OrderID != "ORD-B" {
		t.Fatalf("recovered generations wrong: %+v", gs5)
	}
	if gs5[1].TailHash != g2.TailHash {
		t.Fatal("remounted B tail hash must match the append-time generation")
	}
	ep5 := a5.Endpoints()
	if ep5.LogicalGeneration != 2 {
		t.Fatalf("logical readable end should be gen2, got %+v", ep5)
	}
	if ep5.PhysicalDataEnd != base.Data.Len() || ep5.PhysicalCatalogEnd != base.Catalog.Len() {
		t.Fatalf("physical write points must be live partition ends: %+v", ep5)
	}

	// 在第三次挂载视图上继续追加 C：链接 gen2，随后第四次挂载验证三代齐全。
	orderC := tapearchive.Order{ID: "ORD-C", Objects: []tapearchive.Object{
		{Key: "c1", Content: []byte("charlie-after-mount")},
	}}
	g3 := mustAppend(t, a5, orderC)
	if g3.Number != 3 || g3.PrevTailHash != gs5[1].TailHash {
		t.Fatalf("C must chain to remounted gen2: %+v", g3)
	}
	a6 := mustOpen(t, base)
	gs6 := a6.Generations()
	if len(gs6) != 3 {
		t.Fatalf("after C remount generations=%d want 3", len(gs6))
	}
	for _, want := range []struct {
		gen uint64
		key string
		got []byte
	}{
		{1, "a1", orderA.Objects[0].Content},
		{1, "a2", orderA.Objects[1].Content},
		{2, "b1", orderB.Objects[0].Content},
		{2, "b2", orderB.Objects[1].Content},
		{3, "c1", orderC.Objects[0].Content},
	} {
		content, err := a6.ReadObject(want.gen, want.key)
		if err != nil {
			t.Fatalf("final mount read gen=%d key=%q: %v", want.gen, want.key, err)
		}
		if !bytes.Equal(content, want.got) {
			t.Fatalf("final mount content mismatch gen=%d key=%q", want.gen, want.key)
		}
	}
	ep6 := a6.Endpoints()
	if ep6.LogicalGeneration != 3 {
		t.Fatalf("logical end should advance to gen3, got %+v", ep6)
	}
	if ep6.PhysicalDataEnd != base.Data.Len() || ep6.PhysicalCatalogEnd != base.Catalog.Len() {
		t.Fatalf("final physical endpoints mismatch: %+v", ep6)
	}
	// 最新提交干净落在物理末端：逻辑尾端等于目录物理末端。
	if ep6.LogicalTailEnd != ep6.PhysicalCatalogEnd {
		t.Fatalf("clean latest commit: logical tail end %d != physical catalog %d",
			ep6.LogicalTailEnd, ep6.PhysicalCatalogEnd)
	}

	// 同一 ORD-B 再次重试仍幂等返回 gen2，且不改变任何字节。
	beforeData, beforeCatalog := base.Data.Len(), base.Catalog.Len()
	replayB, err := a6.AppendOrder(orderB)
	if err != nil {
		t.Fatalf("final idempotent retry ORD-B: %v", err)
	}
	if replayB.Number != 2 || replayB.TailHash != gs6[1].TailHash {
		t.Fatalf("ORD-B retry must return gen2: %+v", replayB)
	}
	if base.Data.Len() != beforeData || base.Catalog.Len() != beforeCatalog {
		t.Fatal("idempotent retry after interleaving must not write")
	}

	// 最后再做一次全量前缀复核（含 C 追加之后）。
	finalData2 := readPartitionAll(t, base.Data)
	finalCatalog2 := readPartitionAll(t, base.Catalog)
	for label, snapBytes := range dataSnaps {
		if !bytes.Equal(finalData2[:len(snapBytes)], snapBytes) {
			t.Fatalf("post-C data prefix invariant broken at %q", label)
		}
	}
	for label, snapBytes := range catSnaps {
		if !bytes.Equal(finalCatalog2[:len(snapBytes)], snapBytes) {
			t.Fatalf("post-C catalog prefix invariant broken at %q", label)
		}
	}
	if !strings.HasPrefix(string(finalData2), "TDAT") || !strings.Contains(string(finalCatalog2), "TCOM") {
		t.Fatal("tape images must retain frame magics")
	}
}

// TestFileTapeCrashPrefixAndRetry 用真实文件分区验证：掉电前缀经 fsync
// 落盘后，以全新文件句柄重新挂载能识别残缺区间；重试从文件真实末端追加，
// 提交组在再次打开目录后仍可读。
func TestFileTapeCrashPrefixAndRetry(t *testing.T) {
	dir := t.TempDir()
	base, err := tapearchive.OpenFileTape(dir)
	if err != nil {
		t.Fatalf("OpenFileTape base: %v", err)
	}
	defer base.Close()

	order := tapearchive.Order{ID: "FILE-CRASH", Objects: []tapearchive.Object{
		{Key: "f1", Content: []byte("file crash alpha")},
		{Key: "f2", Content: synthContent("file-crash-seed", 6000)},
	}}
	// 第二条数据记录写入时只落 20 字节前缀。
	if err := crashAppend(t, base, order,
		tapearchive.CrashOnWrite(tapearchive.DataPartitionName, 2, tapearchive.KindData, 20)); !errors.Is(err, tapearchive.ErrPowerLoss) {
		t.Fatalf("want ErrPowerLoss, got %v", err)
	}

	// 全新句柄重新打开同一目录，模拟掉电后重新挂载。
	reopened, err := tapearchive.OpenFileTape(dir)
	if err != nil {
		t.Fatalf("reopen file tape after crash: %v", err)
	}
	defer reopened.Close()
	a := mustOpen(t, reopened)
	rep := a.Report()
	if rep.CommittedGenerations != 0 {
		t.Fatalf("crashed attempt must not commit: %+v", rep)
	}
	if got := strandedLengths(rep, tapearchive.DataPartitionName); len(got) != 1 || got[0] != 20 {
		t.Fatalf("want one 20-byte file-backed stranded region, got %v", got)
	}
	physicalDataEnd := reopened.Data.Len()

	// 同一归档单重试：新数据帧起点必须等于文件当前真实长度（旧前缀保留）。
	g := mustAppend(t, a, order)
	if g.Number != 1 || g.Objects[0].DataOffset != physicalDataEnd {
		t.Fatalf("retry offset=%d must equal file physical end %d", g.Objects[0].DataOffset, physicalDataEnd)
	}
	for _, obj := range order.Objects {
		got, err := a.ReadObject(1, obj.Key)
		if err != nil {
			t.Fatalf("file-backed retry read %q: %v", obj.Key, err)
		}
		if !bytes.Equal(got, obj.Content) {
			t.Fatalf("file-backed retry content mismatch for %q", obj.Key)
		}
	}

	// 第三次打开：提交代次持久化在文件中。
	third, err := tapearchive.OpenFileTape(dir)
	if err != nil {
		t.Fatalf("third open: %v", err)
	}
	defer third.Close()
	a3 := mustOpen(t, third)
	if gs := a3.Generations(); len(gs) != 1 || gs[0].OrderID != "FILE-CRASH" {
		t.Fatalf("durable file commit missing after reopen: %+v", gs)
	}
	gotF2, err := a3.ReadObject(1, "f2")
	if err != nil {
		t.Fatalf("read f2 after final reopen: %v", err)
	}
	if !bytes.Equal(gotF2, order.Objects[1].Content) {
		t.Fatal("f2 content mismatch after final file reopen")
	}
}

package tapearchive_test

import (
	"bytes"
	"crypto/sha256"
	"errors"
	"io"
	"os"
	"path/filepath"
	"testing"

	"tapearchive"
)

// ---------- 合成数据与通用辅助 ----------

func mustOpen(t *testing.T, tape *tapearchive.Tape) *tapearchive.Archive {
	t.Helper()
	a, err := tapearchive.Open(tape)
	if err != nil {
		t.Fatalf("tapearchive.Open: %v", err)
	}
	return a
}

func mustAppend(t *testing.T, a *tapearchive.Archive, order tapearchive.Order) tapearchive.Generation {
	t.Helper()
	g, err := a.AppendOrder(order)
	if err != nil {
		t.Fatalf("AppendOrder(%s): %v", order.ID, err)
	}
	return g
}

func readPartitionAll(t *testing.T, p tapearchive.Partition) []byte {
	t.Helper()
	n := p.Len()
	b := make([]byte, n)
	if n > 0 {
		if _, err := io.ReadFull(io.NewSectionReader(p, 0, n), b); err != nil {
			t.Fatalf("read partition %q: %v", p.Name(), err)
		}
	}
	return b
}

// synthContent 由种子派生确定性伪内容，用于合成任意大小的测试对象。
func synthContent(seed string, size int) []byte {
	h := sha256.Sum256([]byte(seed))
	b := make([]byte, size)
	seedBytes := []byte(seed)
	for i := range b {
		b[i] = h[i%sha256.Size] ^ byte(i>>3) ^ byte(i) ^ seedBytes[i%len(seedBytes)]
	}
	return b
}

func requireBytesEqual(t *testing.T, got, want []byte, what string) {
	t.Helper()
	if !bytes.Equal(got, want) {
		t.Fatalf("%s content mismatch: got %d bytes, want %d bytes", what, len(got), len(want))
	}
}

// ---------- 正常场景：成组追加、按代次读取、端点、哈希链 ----------

func TestNormalGroupAppendReadAndEndpoints(t *testing.T) {
	tape := tapearchive.NewMemTape()
	a := mustOpen(t, tape)

	ep0 := a.Endpoints()
	if ep0.LogicalGeneration != 0 || ep0.LogicalTailEnd != 0 ||
		ep0.PhysicalDataEnd != 0 || ep0.PhysicalCatalogEnd != 0 {
		t.Fatalf("empty tape endpoints should be zero, got %+v", ep0)
	}
	if gs := a.Generations(); len(gs) != 0 {
		t.Fatalf("empty tape should have no generations, got %d", len(gs))
	}

	big := synthContent("big-object-seed", 200_000)
	order1 := tapearchive.Order{ID: "ORDER-1", Objects: []tapearchive.Object{
		{Key: "empty", Content: []byte{}}, // 零长内容边界
		{Key: "alpha", Content: []byte("hello tape")},
		{Key: "中文键-目录", Content: []byte("数据分区与目录分区分别追加")},
		{Key: "big", Content: big},
	}}
	g1 := mustAppend(t, a, order1)
	if g1.Number != 1 || g1.OrderID != "ORDER-1" || len(g1.Objects) != 4 {
		t.Fatalf("unexpected generation 1: %+v", g1)
	}
	if g1.PrevTailHash != [32]byte{} {
		t.Fatalf("first generation prev hash must be all-zero genesis, got %x", g1.PrevTailHash)
	}
	if g1.TailHash == [32]byte{} || g1.CatalogHash == [32]byte{} {
		t.Fatal("tail/catalog hash must be non-zero")
	}

	// 逐对象按代次读取，长度与摘要在读取路径上再次校验。
	for _, obj := range order1.Objects {
		got, err := a.ReadObject(1, obj.Key)
		if err != nil {
			t.Fatalf("ReadObject(gen=1,key=%q): %v", obj.Key, err)
		}
		requireBytesEqual(t, got, obj.Content, "object "+obj.Key)
	}
	all, err := a.ReadGenerationObjects(1)
	if err != nil {
		t.Fatalf("ReadGenerationObjects(1): %v", err)
	}
	if len(all) != len(order1.Objects) {
		t.Fatalf("ReadGenerationObjects returned %d objects, want %d", len(all), len(order1.Objects))
	}
	for i, obj := range order1.Objects {
		requireBytesEqual(t, all[i].Content, obj.Content, "generation object #"+obj.Key)
	}

	if _, err := a.ReadObject(99, "alpha"); !errors.Is(err, tapearchive.ErrGenerationNotFound) {
		t.Fatalf("missing generation should wrap ErrGenerationNotFound, got %v", err)
	}
	if _, err := a.ReadObject(1, "missing-key"); !errors.Is(err, tapearchive.ErrObjectNotFound) {
		t.Fatalf("missing key should wrap ErrObjectNotFound, got %v", err)
	}

	ep := a.Endpoints()
	if ep.LogicalGeneration != 1 {
		t.Fatalf("LogicalGeneration=%d want 1", ep.LogicalGeneration)
	}
	if ep.PhysicalDataEnd != tape.Data.Len() || ep.PhysicalCatalogEnd != tape.Catalog.Len() {
		t.Fatalf("physical endpoints must track partition lengths: ep=%+v lens=(%d,%d)",
			ep, tape.Data.Len(), tape.Catalog.Len())
	}
	// 无孤立记录的干净提交：逻辑末端即物理末端。
	if ep.LogicalDataEnd != ep.PhysicalDataEnd {
		t.Fatalf("clean tape logical data end %d != physical %d", ep.LogicalDataEnd, ep.PhysicalDataEnd)
	}
	if ep.LogicalTailEnd != ep.PhysicalCatalogEnd {
		t.Fatalf("clean tape logical tail end %d != physical catalog %d", ep.LogicalTailEnd, ep.PhysicalCatalogEnd)
	}

	// 第二次成组追加：尾标必须串联到 g1。
	order2 := tapearchive.Order{ID: "ORDER-2", Objects: []tapearchive.Object{
		{Key: "beta", Content: []byte("second group")},
		{Key: "beta-big", Content: synthContent("beta", 50_000)},
	}}
	g2 := mustAppend(t, a, order2)
	if g2.Number != 2 {
		t.Fatalf("second generation number=%d want 2", g2.Number)
	}
	if g2.PrevTailHash != g1.TailHash {
		t.Fatal("generation 2 prev-tail hash does not link to generation 1 tail")
	}
	if g2.TailHash == g1.TailHash {
		t.Fatal("distinct commits must have distinct tail hashes")
	}
	// 旧代次对象在继续追加后仍可读且内容不变。
	gotAlpha, err := a.ReadObject(1, "alpha")
	if err != nil {
		t.Fatalf("read gen1 alpha after gen2: %v", err)
	}
	requireBytesEqual(t, gotAlpha, []byte("hello tape"), "gen1 alpha")
	gotBeta, err := a.ReadObject(2, "beta")
	if err != nil {
		t.Fatalf("read gen2 beta: %v", err)
	}
	requireBytesEqual(t, gotBeta, []byte("second group"), "gen2 beta")

	gs := a.Generations()
	if len(gs) != 2 || gs[0].Number != 1 || gs[1].Number != 2 {
		t.Fatalf("Generations() unexpected: %+v", gs)
	}
	ep2 := a.Endpoints()
	if ep2.LogicalGeneration != 2 || ep2.LogicalTailEnd != tape.Catalog.Len() {
		t.Fatalf("endpoints after second commit unexpected: %+v", ep2)
	}
}

// ---------- Remount 接口：同带重新挂载后视图与链可重建 ----------

func TestArchiveRemountMethod(t *testing.T) {
	tape := tapearchive.NewMemTape()
	a := mustOpen(t, tape)
	g1 := mustAppend(t, a, tapearchive.Order{
		ID: "REM-1", Objects: []tapearchive.Object{{Key: "k", Content: []byte("before remount")}},
	})

	a2, err := a.Remount()
	if err != nil {
		t.Fatalf("Remount: %v", err)
	}
	gs := a2.Generations()
	if len(gs) != 1 || gs[0].TailHash != g1.TailHash {
		t.Fatalf("remount lost generation or tail hash: %+v", gs)
	}
	got, err := a2.ReadObject(1, "k")
	if err != nil {
		t.Fatalf("read after remount: %v", err)
	}
	requireBytesEqual(t, got, []byte("before remount"), "remount object")

	// 重新挂载的句柄上继续追加，链应接在恢复出的链尖之后。
	g2 := mustAppend(t, a2, tapearchive.Order{
		ID: "REM-2", Objects: []tapearchive.Object{{Key: "k2", Content: []byte("after remount")}},
	})
	if g2.Number != 2 || g2.PrevTailHash != gs[0].TailHash {
		t.Fatalf("append after remount broke chain: g2=%+v", g2)
	}
}

// ---------- 同一归档单重试的幂等语义 ----------

func TestIdempotentOrderRetry(t *testing.T) {
	tape := tapearchive.NewMemTape()
	a := mustOpen(t, tape)
	order := tapearchive.Order{ID: "DUP-1", Objects: []tapearchive.Object{
		{Key: "k", Content: []byte("payload-v1")},
		{Key: "k2", Content: synthContent("dup", 1024)},
	}}
	g1 := mustAppend(t, a, order)

	dataLenBefore := tape.Data.Len()
	catalogLenBefore := tape.Catalog.Len()

	// 同句柄重试同一归档单：幂等返回既有代次，不写任何新带位。
	g1Replay, err := a.AppendOrder(order)
	if err != nil {
		t.Fatalf("idempotent replay failed: %v", err)
	}
	if g1Replay.Number != g1.Number || g1Replay.TailHash != g1.TailHash {
		t.Fatalf("replay returned different generation: orig=%+v replay=%+v", g1, g1Replay)
	}
	if tape.Data.Len() != dataLenBefore || tape.Catalog.Len() != catalogLenBefore {
		t.Fatalf("idempotent replay must not append bytes: data %d->%d catalog %d->%d",
			dataLenBefore, tape.Data.Len(), catalogLenBefore, tape.Catalog.Len())
	}

	// 同 ID 不同内容：冲突防御，不允许静默覆盖语义。
	conflict := tapearchive.Order{ID: "DUP-1", Objects: []tapearchive.Object{
		{Key: "k", Content: []byte("payload-DIFFERENT")},
	}}
	if _, err := a.AppendOrder(conflict); !errors.Is(err, tapearchive.ErrOrderIDConflict) {
		t.Fatalf("same ID different content should wrap ErrOrderIDConflict, got %v", err)
	}
	conflictExtra := tapearchive.Order{ID: "DUP-1", Objects: []tapearchive.Object{
		{Key: "k", Content: []byte("payload-v1")},
		{Key: "extra", Content: []byte("x")},
	}}
	if _, err := a.AppendOrder(conflictExtra); !errors.Is(err, tapearchive.ErrOrderIDConflict) {
		t.Fatalf("same ID extra object should conflict, got %v", err)
	}
	if tape.Data.Len() != dataLenBefore || tape.Catalog.Len() != catalogLenBefore {
		t.Fatal("conflicting order must not write tape bytes")
	}

	// 重新挂载后幂等索引从目录链重建，重试仍然命中既有提交。
	a2 := mustOpen(t, tape)
	g1AfterRemount, err := a2.AppendOrder(order)
	if err != nil {
		t.Fatalf("idempotent replay after remount failed: %v", err)
	}
	if g1AfterRemount.Number != 1 || g1AfterRemount.TailHash != g1.TailHash {
		t.Fatalf("post-remount replay mismatch: %+v vs %+v", g1AfterRemount, g1)
	}
	if tape.Data.Len() != dataLenBefore || tape.Catalog.Len() != catalogLenBefore {
		t.Fatal("post-remount idempotent replay must not append bytes")
	}
}

// ---------- 非法归档单边界 ----------

func TestInvalidOrdersRejectedWithoutWrites(t *testing.T) {
	cases := []struct {
		name  string
		order tapearchive.Order
	}{
		{"empty order id", tapearchive.Order{Objects: []tapearchive.Object{{Key: "k", Content: []byte("x")}}}},
		{"no objects", tapearchive.Order{ID: "EMPTY"}},
		{"empty object key", tapearchive.Order{ID: "BAD-KEY", Objects: []tapearchive.Object{{Key: "", Content: []byte("x")}}}},
		{"duplicate keys", tapearchive.Order{ID: "DUP-KEY", Objects: []tapearchive.Object{
			{Key: "k", Content: []byte("a")},
			{Key: "k", Content: []byte("b")},
		}}},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			tape := tapearchive.NewMemTape()
			a := mustOpen(t, tape)
			_, err := a.AppendOrder(tc.order)
			if !errors.Is(err, tapearchive.ErrInvalidOrder) {
				t.Fatalf("want ErrInvalidOrder, got %v", err)
			}
			if tape.Data.Len() != 0 || tape.Catalog.Len() != 0 {
				t.Fatalf("invalid order must not write any bytes, data=%d catalog=%d",
					tape.Data.Len(), tape.Catalog.Len())
			}
			if len(a.Generations()) != 0 {
				t.Fatal("invalid order must not create generations")
			}
		})
	}
}

// ---------- 文件后端：真实落盘 + 跨多次挂载 ----------

func TestFileTapeRemountAcrossMounts(t *testing.T) {
	dir := t.TempDir()

	tape1, err := tapearchive.OpenFileTape(dir)
	if err != nil {
		t.Fatalf("OpenFileTape: %v", err)
	}
	a1 := mustOpen(t, tape1)
	order1 := tapearchive.Order{ID: "FILE-1", Objects: []tapearchive.Object{
		{Key: "a", Content: []byte("file-alpha")},
		{Key: "b", Content: synthContent("file-b", 4096)},
		{Key: "empty", Content: []byte{}},
	}}
	g1 := mustAppend(t, a1, order1)
	if err := tape1.Close(); err != nil {
		t.Fatalf("close tape1: %v", err)
	}

	// 第二次挂载：用全新文件句柄重新打开同一目录。
	tape2, err := tapearchive.OpenFileTape(dir)
	if err != nil {
		t.Fatalf("reopen file tape: %v", err)
	}
	a2 := mustOpen(t, tape2)
	if rep := a2.Report(); rep.CommittedGenerations != 1 {
		t.Fatalf("remount report committed=%d want 1 (report=%+v)", rep.CommittedGenerations, rep)
	}
	gs := a2.Generations()
	if len(gs) != 1 || gs[0].TailHash != g1.TailHash {
		t.Fatalf("file remount generation mismatch: %+v", gs)
	}
	for _, obj := range order1.Objects {
		got, err := a2.ReadObject(1, obj.Key)
		if err != nil {
			t.Fatalf("read %q after file remount: %v", obj.Key, err)
		}
		requireBytesEqual(t, got, obj.Content, "file object "+obj.Key)
	}
	ep := a2.Endpoints()
	if ep.LogicalGeneration != 1 || ep.PhysicalDataEnd != tape2.Data.Len() || ep.PhysicalCatalogEnd != tape2.Catalog.Len() {
		t.Fatalf("file remount endpoints unexpected: %+v", ep)
	}

	// 跨挂载继续追加：链必须接续恢复出的链尖。
	order2 := tapearchive.Order{ID: "FILE-2", Objects: []tapearchive.Object{
		{Key: "c", Content: []byte("file-gamma")},
	}}
	g2 := mustAppend(t, a2, order2)
	if g2.Number != 2 || g2.PrevTailHash != gs[0].TailHash {
		t.Fatalf("append after file remount broke chain: g2=%+v", g2)
	}
	if err := tape2.Close(); err != nil {
		t.Fatalf("close tape2: %v", err)
	}

	// 第三次挂载：两代都应可读，物理末端为文件真实大小。
	tape3, err := tapearchive.OpenFileTape(dir)
	if err != nil {
		t.Fatalf("third open: %v", err)
	}
	defer tape3.Close()
	a3 := mustOpen(t, tape3)
	gs3 := a3.Generations()
	if len(gs3) != 2 {
		t.Fatalf("third mount generations=%d want 2", len(gs3))
	}
	for _, obj := range order1.Objects {
		got, err := a3.ReadObject(1, obj.Key)
		if err != nil {
			t.Fatalf("third mount read gen1 %q: %v", obj.Key, err)
		}
		requireBytesEqual(t, got, obj.Content, "third-mount "+obj.Key)
	}
	gotC, err := a3.ReadObject(2, "c")
	if err != nil {
		t.Fatalf("third mount read gen2 c: %v", err)
	}
	requireBytesEqual(t, gotC, []byte("file-gamma"), "gen2 c")
	ep3 := a3.Endpoints()
	if ep3.LogicalGeneration != 2 ||
		ep3.PhysicalDataEnd != tape3.Data.Len() ||
		ep3.PhysicalCatalogEnd != tape3.Catalog.Len() {
		t.Fatalf("third mount endpoints unexpected: %+v", ep3)
	}

	for _, name := range []string{"data.tape", "catalog.tape"} {
		if _, err := os.Stat(filepath.Join(dir, name)); err != nil {
			t.Fatalf("expected tape file %s: %v", name, err)
		}
	}
}

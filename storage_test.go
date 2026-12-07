package idxscan_test

import (
	"errors"
	"testing"

	"idxscan"
)

func ascSpecs() idxscan.SortSpecs {
	return idxscan.SortSpecs{
		C1: idxscan.SortSpec{Dir: idxscan.Asc},
		C2: idxscan.SortSpec{Dir: idxscan.Asc},
		C3: idxscan.SortSpec{Dir: idxscan.Asc},
	}
}

func sampleEntries() []idxscan.Entry {
	return []idxscan.Entry{
		{Key: idxscan.Key{C1: idxscan.IntValue(10), C2: idxscan.IntValue(1), C3: idxscan.IntValue(1), RowID: 1}},
		{Key: idxscan.Key{C1: idxscan.IntValue(10), C2: idxscan.IntValue(1), C3: idxscan.IntValue(2), RowID: 2}},
		{Key: idxscan.Key{C1: idxscan.IntValue(10), C2: idxscan.IntValue(2), C3: idxscan.IntValue(1), RowID: 3}},
		{Key: idxscan.Key{C1: idxscan.IntValue(20), C2: idxscan.IntValue(1), C3: idxscan.IntValue(1), RowID: 4}},
		{Key: idxscan.Key{C1: idxscan.IntValue(20), C2: idxscan.IntValue(3), C3: idxscan.NullValue(), RowID: 5}},
		{Key: idxscan.Key{C1: idxscan.NullValue(), C2: idxscan.IntValue(1), C3: idxscan.IntValue(9), RowID: 6}},
	}
}

func TestMemStoragePhysicalOrderAndPrimitives(t *testing.T) {
	specs := ascSpecs()
	store, err := idxscan.NewMemStorage(specs, sampleEntries())
	if err != nil {
		t.Fatalf("NewMemStorage: %v", err)
	}
	got := store.SnapshotEntries()
	// ASC/NULLS LAST default: NULL C1 prefix sorts last.
	wantIDs := []int64{1, 2, 3, 4, 5, 6}
	if len(got) != len(wantIDs) {
		t.Fatalf("len = %d, want %d", len(got), len(wantIDs))
	}
	for i, e := range got {
		if e.Key.RowID != wantIDs[i] {
			t.Fatalf("physical order pos %d: got row %d want %d", i, e.Key.RowID, wantIDs[i])
		}
	}

	// Inclusive seek to C1=20 prefix.
	err = store.Seek(idxscan.Boundary{
		Key:       idxscan.Key{C1: idxscan.IntValue(20), C2: idxscan.NegInfValue(), C3: idxscan.NegInfValue()},
		Inclusive: true,
	})
	if err != nil {
		t.Fatalf("Seek: %v", err)
	}
	e, err := store.Read()
	if err != nil || e.Key.RowID != 4 {
		t.Fatalf("after seek Read = (%d, %v), want row 4", e.Key.RowID, err)
	}
	store.Next()
	e, err = store.Read()
	if err != nil || e.Key.RowID != 5 {
		t.Fatalf("after Next Read = (%d, %v), want row 5", e.Key.RowID, err)
	}
	store.Next()
	e, err = store.Read()
	if err != nil || e.Key.RowID != 6 {
		t.Fatalf("after Next Read = (%d, %v), want row 6", e.Key.RowID, err)
	}
	store.Next()
	if _, err := store.Read(); !errors.Is(err, idxscan.ErrEOF) {
		t.Fatalf("past-end Read err = %v, want ErrEOF", err)
	}

	// Exclusive seek must skip the named key itself.
	err = store.Seek(idxscan.Boundary{
		Key:       idxscan.Key{C1: idxscan.IntValue(10), C2: idxscan.IntValue(1), C3: idxscan.IntValue(1), RowID: 1},
		Inclusive: false,
	})
	if err != nil {
		t.Fatalf("exclusive Seek: %v", err)
	}
	e, _ = store.Read()
	if e.Key.RowID != 2 {
		t.Fatalf("exclusive seek landed on row %d, want 2", e.Key.RowID)
	}

	log := store.AccessLog()
	if len(log) == 0 {
		t.Fatal("access log empty")
	}
	var seeks, reads int
	for _, ev := range log {
		switch ev.Op {
		case idxscan.OpSeek:
			seeks++
			if ev.BoundaryKey == nil {
				t.Fatal("seek event missing boundary key")
			}
		case idxscan.OpRead:
			reads++
		}
	}
	if seeks != 2 || reads != 5 {
		t.Fatalf("log counts: seeks=%d reads=%d, want 2/5", seeks, reads)
	}
	if store.ReadCount() != 4 {
		t.Fatalf("ReadCount = %d, want 4 (EOF reads are not counted)", store.ReadCount())
	}
}

func TestMemStorageDescNullsFirstOrder(t *testing.T) {
	specs := idxscan.SortSpecs{
		C1: idxscan.SortSpec{Dir: idxscan.Desc, NullsFirst: true},
		C2: idxscan.SortSpec{Dir: idxscan.Desc, NullsFirst: true},
		C3: idxscan.SortSpec{Dir: idxscan.Asc, NullsFirst: true},
	}
	store, err := idxscan.NewMemStorage(specs, sampleEntries())
	if err != nil {
		t.Fatalf("NewMemStorage: %v", err)
	}
	got := store.SnapshotEntries()
	// NULL C1 first; among non-null C1 descending 20 then 10. Inside each
	// prefix C2 is descending; within equal C2 C3 ascending, RowID last.
	wantIDs := []int64{6, 5, 4, 3, 1, 2}
	for i, e := range got {
		if e.Key.RowID != wantIDs[i] {
			t.Fatalf("pos %d: got row %d want %d", i, e.Key.RowID, wantIDs[i])
		}
	}
}

func TestMemStorageRejectsDuplicateKey(t *testing.T) {
	dup := append(sampleEntries(), idxscan.Entry{
		Key: idxscan.Key{C1: idxscan.IntValue(10), C2: idxscan.IntValue(1), C3: idxscan.IntValue(1), RowID: 99},
	})
	// Same key columns but different row id is legal; same full key is not.
	dup = append(sampleEntries(), idxscan.Entry{
		Key: idxscan.Key{C1: idxscan.IntValue(10), C2: idxscan.IntValue(1), C3: idxscan.IntValue(1), RowID: 1},
	})
	if _, err := idxscan.NewMemStorage(ascSpecs(), dup); err == nil {
		t.Fatal("expected duplicate key error, got nil")
	}
}

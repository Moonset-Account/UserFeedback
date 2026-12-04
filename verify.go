package pagecodec

import (
	"errors"
	"fmt"
)

// Verify checks the invariant of a Layout: every page fits the configured
// page size, every page parses and decodes to exactly its slice of the
// original records, the directory offsets are valid, and every global record
// can be read back through the nearest-restart path with the original value.
// It returns nil when all checks pass.
func (l *Layout) Verify() error {
	if l == nil {
		return errors.New("pagecodec: nil layout")
	}
	expectedStart := 0
	for pi := range l.pages {
		pg := &l.pages[pi]
		if pg.Start != expectedStart || pg.End <= pg.Start {
			return fmt.Errorf("page %d has bad range [%d,%d)", pi, pg.Start, pg.End)
		}
		if len(pg.Bytes) > l.pageSize {
			return fmt.Errorf("page %d is %d bytes > page size %d", pi, len(pg.Bytes), l.pageSize)
		}
		p, err := DecodePage(pg.Bytes)
		if err != nil {
			return fmt.Errorf("page %d decode: %w", pi, err)
		}
		recs, err := p.Records()
		if err != nil {
			return fmt.Errorf("page %d records: %w", pi, err)
		}
		want := l.records[pg.Start:pg.End]
		if len(recs) != len(want) {
			return fmt.Errorf("page %d decoded %d records, want %d", pi, len(recs), len(want))
		}
		for i := range want {
			if recs[i] != want[i] {
				return fmt.Errorf("page %d local record %d mismatch: got %+v want %+v",
					pi, i, recs[i], want[i])
			}
		}
		if p.RestartCount() != len(pg.Restarts) {
			return fmt.Errorf("page %d directory count %d != plan %d",
				pi, p.RestartCount(), len(pg.Restarts))
		}
		for j, rp := range pg.Restarts {
			off, err := p.RestartOffset(j)
			if err != nil {
				return err
			}
			if off != rp.Offset {
				return fmt.Errorf("page %d restart %d offset %d != directory %d",
					pi, j, rp.Offset, off)
			}
			if rp.Record < pg.Start || rp.Record >= pg.End {
				return fmt.Errorf("page %d restart global index %d out of range", pi, rp.Record)
			}
		}
		for gi := pg.Start; gi < pg.End; gi++ {
			got, err := l.Read(gi)
			if err != nil {
				return fmt.Errorf("Read(%d): %w", gi, err)
			}
			if got != l.records[gi] {
				return fmt.Errorf("Read(%d) = %+v want %+v", gi, got, l.records[gi])
			}
		}
		expectedStart = pg.End
	}
	if expectedStart != len(l.records) {
		return fmt.Errorf("pages cover %d records, want %d", expectedStart, len(l.records))
	}
	return nil
}

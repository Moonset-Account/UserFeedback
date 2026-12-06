package printercache

import (
	"bufio"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
)

// ReadReceiptsFromDir reads every erasure receipt recorded in the journal in
// dir. It is the maintenance-side inspection entry point and does not start a
// Cache or touch the working state.
func ReadReceiptsFromDir(dir string) ([]*ErasureReceipt, error) {
	path := filepath.Join(dir, JournalFileName)
	f, err := os.Open(path)
	if err != nil {
		return nil, fmt.Errorf("printercache: open journal for verification: %w", err)
	}
	defer f.Close()
	var receipts []*ErasureReceipt
	sc := bufio.NewScanner(f)
	sc.Buffer(make([]byte, 0, 64*1024), 16*1024*1024)
	lineNo := 0
	for sc.Scan() {
		lineNo++
		line := sc.Bytes()
		if len(line) == 0 {
			continue
		}
		var ev Event
		if err := json.Unmarshal(line, &ev); err != nil {
			return nil, fmt.Errorf("corrupt journal line %d: %w", lineNo, err)
		}
		if ev.Type != evBufferErased {
			continue
		}
		var r ErasureReceipt
		if err := json.Unmarshal(ev.Data, &r); err != nil {
			return nil, fmt.Errorf("decode receipt at line %d: %w", lineNo, err)
		}
		receipts = append(receipts, &r)
	}
	if err := sc.Err(); err != nil {
		return nil, err
	}
	return receipts, nil
}

// VerifyReceiptInDir performs maintenance-side verification of a receipt
// against the persistent journal in dir, keyed by physical generation. It
// first checks the receipt's own zeroing proof (the post-erasure digest must
// equal SHA-256 of Length zero bytes), then requires an identical durable
// erasure record for (SlotID, Generation) with matching receipt id and log
// sequence. This lets a maintenance tool check that clearing really executed
// for the exact physical generation without importing the running cache.
func VerifyReceiptInDir(dir string, r *ErasureReceipt) error {
	if r == nil {
		return fmt.Errorf("%w: nil receipt", ErrReceiptInvalid)
	}
	if err := r.SelfCheck(); err != nil {
		return err
	}
	receipts, err := ReadReceiptsFromDir(dir)
	if err != nil {
		return err
	}
	var match *ErasureReceipt
	for _, rc := range receipts {
		if rc.Key() == r.Key() {
			match = rc
			break
		}
	}
	if match == nil {
		return fmt.Errorf("%w: no durable erasure record for %s", ErrReceiptNotFound, r.Key())
	}
	if match.ReceiptID != r.ReceiptID || match.LogSeq != r.LogSeq {
		return fmt.Errorf("%w: receipt identity mismatch for %s (journal rcpt %s seq %d)",
			ErrReceiptInvalid, r.Key(), match.ReceiptID, match.LogSeq)
	}
	if match.ZeroDigest != r.ZeroDigest || match.Length != r.Length || match.DataDigest != r.DataDigest {
		return fmt.Errorf("%w: zeroing evidence mismatch for %s", ErrReceiptInvalid, r.Key())
	}
	return nil
}

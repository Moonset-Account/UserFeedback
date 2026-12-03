// Package stripejournal implements a log reservation layer for a write-back
// XOR-stripe cache.
//
// Model
//
//   - The array is split into stripes. Every stripe has Layout.DataBlocks
//     fixed-size data blocks and one XOR parity block.
//   - A Request is the atomic arrival unit: it may contain several small
//     Write patches, including writes that cross stripe boundaries.
//   - Accepted requests stay in one open batch and take effect in arrival
//     order. Overlapping patches to the same data block are merged into the
//     block's final image.
//   - At Seal time the batch plan occupies one log slot per distinct final
//     data block and one parity slot per affected stripe, regardless of how
//     many requests/writes touched them.
//   - A cross-stripe request is admitted atomically: either every new slot
//     key it introduces is reserved or the request waits (ErrLogFull) and no
//     partial reservation is made.
//   - Requests can be revoked before sealing. Reservations and final images
//     are recomputed from the surviving requests.
//   - Seal persists slot records one by one and only then writes the batch
//     commit marker. Recovery replays a batch only when its marker exists, so
//     a crash in the slot/marker window yields either the last committed
//     state or the entire new batch.
//
// The package uses only the Go standard library and has no external
// dependencies.
package stripejournal

import (
	"errors"
	"fmt"
)

// SlotKind identifies the image stored in a log slot.
type SlotKind uint8

const (
	// SlotData is the final image of one data block.
	SlotData SlotKind = 1
	// SlotParity is the recomputed XOR parity block of one affected stripe.
	SlotParity SlotKind = 2
)

// String returns a stable, human-readable slot kind name.
func (k SlotKind) String() string {
	switch k {
	case SlotData:
		return "data"
	case SlotParity:
		return "parity"
	default:
		return fmt.Sprintf("unknown(%d)", uint8(k))
	}
}

// Layout describes the fixed geometry of the stripe array.
type Layout struct {
	// BlockSize is the size in bytes of every data and parity block.
	BlockSize int
	// DataBlocks is the number of data blocks per stripe (>= 1).
	DataBlocks int
}

// Validate checks the layout invariants.
func (l Layout) Validate() error {
	if l.BlockSize <= 0 {
		return fmt.Errorf("stripejournal: Layout.BlockSize must be positive, got %d", l.BlockSize)
	}
	if l.DataBlocks <= 0 {
		return fmt.Errorf("stripejournal: Layout.DataBlocks must be positive, got %d", l.DataBlocks)
	}
	return nil
}

// StripeBlocks returns the number of blocks in one stripe (data blocks plus
// the single parity block).
func (l Layout) StripeBlocks() int { return l.DataBlocks + 1 }

// XORBlocks returns the byte-wise XOR of all supplied blocks. Every block
// must have the same length.
func XORBlocks(blocks ...[]byte) ([]byte, error) {
	if len(blocks) == 0 {
		return nil, errors.New("stripejournal: XORBlocks requires at least one block")
	}
	n := len(blocks[0])
	out := make([]byte, n)
	for i, b := range blocks {
		if len(b) != n {
			return nil, fmt.Errorf("stripejournal: block %d has length %d, want %d", i, len(b), n)
		}
		for j := 0; j < n; j++ {
			out[j] ^= b[j]
		}
	}
	return out, nil
}

// Parity computes P = D0 XOR D1 XOR ... XOR D_(DataBlocks-1).
func (l Layout) Parity(data [][]byte) ([]byte, error) {
	if len(data) != l.DataBlocks {
		return nil, fmt.Errorf("stripejournal: parity requires %d data blocks, got %d", l.DataBlocks, len(data))
	}
	return XORBlocks(data...)
}

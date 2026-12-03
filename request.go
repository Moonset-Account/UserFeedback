package stripejournal

import "fmt"

// Write is one small byte-range patch inside a Request.
//
// The patch targets data block Block of stripe Stripe and overwrites
// len(Data) bytes starting at Offset inside that fixed-size block.
type Write struct {
	Stripe int
	Block  int
	Offset int
	Data   []byte
}

func (w Write) validate(l Layout, stripeCount int) error {
	if w.Stripe < 0 || w.Stripe >= stripeCount {
		return fmt.Errorf("stripejournal: write targets stripe %d out of range [0,%d)", w.Stripe, stripeCount)
	}
	if w.Block < 0 || w.Block >= l.DataBlocks {
		return fmt.Errorf("stripejournal: write targets data block %d out of range [0,%d) in stripe %d", w.Block, l.DataBlocks, w.Stripe)
	}
	if w.Offset < 0 {
		return fmt.Errorf("stripejournal: write offset %d must not be negative", w.Offset)
	}
	if len(w.Data) == 0 {
		return fmt.Errorf("stripejournal: write to stripe %d block %d has empty payload", w.Stripe, w.Block)
	}
	end := w.Offset + len(w.Data)
	if end > l.BlockSize {
		return fmt.Errorf("stripejournal: write [%d,%d) overflows block size %d (stripe %d block %d)",
			w.Offset, end, l.BlockSize, w.Stripe, w.Block)
	}
	return nil
}

// Request is the atomic arrival unit. A request may contain writes to several
// blocks and several stripes. All writes are admitted together, or the whole
// request is rejected/waits without changing reservation state.
type Request struct {
	// ID uniquely identifies the request for later revocation.
	ID string
	// Writes are applied in slice order when several patches in the same
	// request touch the same block.
	Writes []Write
}

func (r Request) validate(l Layout, stripeCount int) error {
	if r.ID == "" {
		return fmt.Errorf("stripejournal: request ID must not be empty")
	}
	if len(r.Writes) == 0 {
		return fmt.Errorf("stripejournal: request %q has no writes", r.ID)
	}
	for i, w := range r.Writes {
		if err := w.validate(l, stripeCount); err != nil {
			return fmt.Errorf("request %q write %d invalid: %w", r.ID, i, err)
		}
	}
	return nil
}

// cloneRequest returns a deep copy so the engine owns its payload bytes.
func cloneRequest(r Request) Request {
	out := Request{ID: r.ID, Writes: make([]Write, len(r.Writes))}
	for i, w := range r.Writes {
		out.Writes[i] = w
		if w.Data != nil {
			out.Writes[i].Data = append([]byte(nil), w.Data...)
		}
	}
	return out
}

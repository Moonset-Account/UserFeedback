package filterflow

// boundary computes the partition's durable contiguous acknowledgement
// boundary: the highest position such that every position <= it is either
// acknowledged or filtered out by the filter that applies to it, capped by the
// highest position this partition has actually delivered.
//
// It is the merge of all receipts held by the partition's store. Only receipts
// written under the partition's current generation and owner epoch are trusted;
// see receiptValid. Progress from a previous owner is preserved by the carry-over
// receipt recorded when ownership changed.
//
// The scan begins at settled: everything at or below it was already resolved
// under its original filter and is never re-evaluated.
//
// Must be called with p.mu held.
func (p *partition) boundary() (Position, error) {
	read, ack, err := p.mergeReceipts()
	if err != nil {
		return NoPosition, err
	}
	limit := read
	if p.high < limit {
		limit = p.high
	}
	b := p.settled
	pos := p.settled + 1
	if pos < 0 {
		pos = 0
	}
	for pos <= limit {
		if pos <= ack {
			b = pos
			pos++
			continue
		}
		if !p.matchesAt(pos) {
			b = pos
			pos++
			continue
		}
		break
	}
	if b > p.settled {
		p.settled = b
	}
	return b, nil
}

// mergeReceipts folds the store's receipts into two frontiers: the highest
// delivered (read) position and the highest acknowledged position, considering
// only receipts that are valid for the partition's current owner.
func (p *partition) mergeReceipts() (read, ack Position, err error) {
	read, ack = NoPosition, NoPosition
	if p.store == nil {
		return read, ack, nil
	}
	for _, r := range p.store.Receipts(p.id) {
		if !p.receiptValid(r) {
			continue
		}
		if r.Through > p.high {
			// A receipt for a position this log no longer holds: it can only
			// have been produced by an owner that has since lost the log, so
			// it is not trusted.
			continue
		}
		switch r.Kind {
		case ReceiptRead:
			if r.Through > read {
				read = r.Through
			}
		case ReceiptAck:
			if r.Through > ack {
				ack = r.Through
			}
		}
	}
	if read < 0 {
		return read, ack, nil
	}
	if ack > read {
		ack = read
	}
	return read, ack, nil
}

// receiptValid reports whether a receipt may influence the boundary. Only
// receipts carrying the partition's current generation and owner epoch count.
// This is the "a reconnecting subscriber is only believed for the generation it
// currently belongs to" rule: a receipt written by a superseded owner, or
// speculatively for a generation the partition never reached, can never pull
// the boundary forward. Progress that really happened before a handoff is not
// lost because Migrate folds the boundary it observed into a carry-over receipt
// under the new owner identity (see carryProgressLocked).
func (p *partition) receiptValid(r Receipt) bool {
	return r.Generation == p.generation && r.Epoch == p.epoch
}

// carryProgressLocked records a boundary as checkpoints under the partition's
// current generation and epoch. The boundary is computed before a handoff, while
// the outgoing owner's receipts are still valid, and re-stamped under the
// incoming owner's identity: progress that really happened therefore survives
// the handoff even though the superseded owner's own receipts are ignored
// afterwards. Both a read and an ack receipt are written so that a rebuild from
// the store alone reconstructs the same boundary — an ack without a matching
// read frontier would be clamped away by the merge.
// Must be called with p.mu held.
func (p *partition) carryProgressLocked(through Position) error {
	if through < 0 {
		return nil
	}
	base := Receipt{
		Partition:  p.id,
		Through:    through,
		Generation: p.generation,
		Epoch:      p.epoch,
	}
	read := base
	read.Kind = ReceiptRead
	if err := p.appendReceipt(read); err != nil {
		return err
	}
	ack := base
	ack.Kind = ReceiptAck
	return p.appendReceipt(ack)
}

// ContiguousBoundary returns the durable contiguous acknowledgement boundary of
// a partition.
func (d *Dispatcher) ContiguousBoundary(id PartitionID) (Position, error) {
	p, err := d.partition(id)
	if err != nil {
		return NoPosition, err
	}
	p.mu.Lock()
	defer p.mu.Unlock()
	return p.boundary()
}

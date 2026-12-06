package envelope

import (
	"crypto/sha256"
	"fmt"
	"sort"
	"strings"
)

// RetirementReport answers, after driving migrations, whether a given old
// master key can be retired and which blocks still block that retirement.
type RetirementReport struct {
	Master MasterKeyID

	// Retirable is true when no block still references this master on its
	// active read path and no block is blocked for reasons that implicate
	// this master.
	Retirable bool

	// Blocks is a per-block breakdown, ordered by block ID.
	Blocks []BlockStatus
	// BlockingRefs lists every envelope that still binds to this master and
	// prevents retirement. Ordered by block then envelope ID.
	BlockingRefs []EnvelopeRef
	// BlockedBlocks lists blocks whose migration is in StateBlocked for any
	// reason; those must be resolved before a global cutover.
	BlockedBlocks []BlockID
}

// BlockStatus is one row of a RetirementReport.
type BlockStatus struct {
	BlockID BlockID
	State   State
	// StillOnOldMaster is the count of active envelopes bound to the master
	// being retired.
	StillOnOldMaster int
	// BlockedReason is non-empty when the block is in StateBlocked.
	BlockedReason string
}

// Empty reports whether there are no blocks in the store at all.
func (r RetirementReport) Empty() bool { return len(r.Blocks) == 0 }

// String renders a human-readable, line-by-line retirement report.
func (r RetirementReport) String() string {
	var b strings.Builder
	verdict := "CAN retire"
	if !r.Retirable {
		verdict = "CANNOT retire"
	}
	fmt.Fprintf(&b, "master %q: %s\n", r.Master, verdict)
	for _, bs := range r.Blocks {
		reason := ""
		if bs.BlockedReason != "" {
			reason = " (" + bs.BlockedReason + ")"
		}
		fmt.Fprintf(&b, "  block %s: state=%s old-master-envelopes=%d%s\n",
			bs.BlockID, bs.State, bs.StillOnOldMaster, reason)
	}
	for _, ref := range r.BlockingRefs {
		fmt.Fprintf(&b, "  blocking ref: block=%s envelope=%s master=%s data-key=%s\n",
			ref.BlockID, ref.EnvelopeID, ref.MasterKeyID, ref.DataKeyID)
	}
	return strings.TrimRight(b.String(), "\n")
}

// RetirementReport inspects the store and reports whether master can be
// retired. Old envelopes count as blocking while they remain on the active
// read path (StateNew/StateCreated/StateVerified/StateBlocked); a retired
// block no longer holds old envelopes. A blocked block also blocks retirement
// because its old masters cannot yet be dropped safely.
func (m *Migrator) RetirementReport(master MasterKeyID) (RetirementReport, error) {
	recs, err := m.store.List()
	if err != nil {
		return RetirementReport{}, err
	}
	sort.Slice(recs, func(i, j int) bool { return recs[i].BlockID < recs[j].BlockID })

	rep := RetirementReport{Master: master, Retirable: true}
	for _, rec := range recs {
		bs := BlockStatus{BlockID: rec.BlockID, State: rec.State}

		// Only envelopes still on the active path count as blocking. Once a
		// record is retired its old envelopes are gone; a blocked record
		// retains its old envelopes, which is precisely why it blocks.
		var active []Envelope
		if rec.State != StateRetired {
			active = rec.Old
		}
		for _, e := range active {
			if e.MasterKeyID != master {
				continue
			}
			bs.StillOnOldMaster++
			rep.BlockingRefs = append(rep.BlockingRefs, e.ref(rec.BlockID))
		}

		if rec.State == StateBlocked {
			bs.BlockedReason = rec.BlockedReason
			rep.BlockedBlocks = append(rep.BlockedBlocks, rec.BlockID)
		}
		if bs.StillOnOldMaster > 0 || rec.State == StateBlocked {
			rep.Retirable = false
		}
		rep.Blocks = append(rep.Blocks, bs)
	}
	sort.Slice(rep.BlockingRefs, func(i, j int) bool {
		if rep.BlockingRefs[i].BlockID != rep.BlockingRefs[j].BlockID {
			return rep.BlockingRefs[i].BlockID < rep.BlockingRefs[j].BlockID
		}
		return rep.BlockingRefs[i].EnvelopeID < rep.BlockingRefs[j].EnvelopeID
	})
	if rep.BlockedBlocks != nil {
		sort.Slice(rep.BlockedBlocks, func(i, j int) bool { return rep.BlockedBlocks[i] < rep.BlockedBlocks[j] })
	}
	return rep, nil
}

// VerifyCiphertextDigest checks that the block's ciphertext still hashes to
// the digest fixed at migration start. This is the invariant the migration
// must never break: the data ciphertext itself is untouched.
func (m *Migrator) VerifyCiphertextDigest(block BlockID, ciphertext []byte) error {
	rec, found, err := m.store.Load(block)
	if err != nil {
		return err
	}
	if !found {
		return ErrUnknownBlock
	}
	got := sha256.Sum256(ciphertext)
	if Digest(got) != rec.Digest {
		return fmt.Errorf("%w: block %q ciphertext %x != fixed %x",
			ErrDigestMismatch, block, got[:6], rec.Digest[:6])
	}
	return nil
}

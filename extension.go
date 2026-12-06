package channelbinding

import (
	"bytes"
	"fmt"
)

// Fragment is one transport piece of a logical extension. The same logical
// extension may be spread over many fragments (and fragments may arrive out of
// order or be retransmitted). Fragment assembly collapses them back into a
// single Extension counted once in the binding.
type Fragment struct {
	// ExtensionID is the logical extension identity shared by all pieces.
	ExtensionID string
	// Version is the extension version, consistent across its fragments.
	Version uint16
	// Index is the zero-based position of this piece within the extension.
	Index uint32
	// Total is the declared number of pieces for the extension.
	Total uint32
	// Data is the raw payload chunk for this index.
	Data []byte
}

func (f Fragment) validate() error {
	if f.ExtensionID == "" {
		return fmt.Errorf("%w: fragment has empty extension id", ErrFragmentInvalid)
	}
	if f.Total == 0 {
		return fmt.Errorf("%w: extension %q declares Total=0", ErrFragmentInvalid, f.ExtensionID)
	}
	if f.Index >= f.Total {
		return fmt.Errorf("%w: extension %q index %d out of range [0,%d)",
			ErrFragmentInvalid, f.ExtensionID, f.Index, f.Total)
	}
	return nil
}

// fragmentGroup accumulates chunks for one logical extension.
type fragmentGroup struct {
	id      string
	version uint16
	total   uint32
	chunks  map[uint32][]byte
}

// AssembleFragments reassembles logical extensions from an arbitrary transport
// fragment sequence.
//
//   - Fragments sharing ExtensionID belong to one logical extension and are
//     counted once in the returned slice.
//   - Chunks are concatenated in index order regardless of arrival order.
//   - Duplicate fragments with identical bytes are treated as retransmissions
//     and ignored.
//   - Duplicate fragments carrying different bytes, or inconsistent
//     Total/Version declarations, return ErrFragmentConflict.
//   - Missing indexes return ErrFragmentIncomplete and list the gaps.
//
// Groups are returned in the order in which their first fragment appeared;
// the binding's extension order is instead the joint acknowledgment order
// established while replaying the transcript.
func AssembleFragments(fragments []Fragment) ([]Extension, error) {
	groups := make([]*fragmentGroup, 0)
	byID := make(map[string]*fragmentGroup)

	for _, f := range fragments {
		if err := f.validate(); err != nil {
			return nil, err
		}
		g, ok := byID[f.ExtensionID]
		if !ok {
			g = &fragmentGroup{
				id:      f.ExtensionID,
				version: f.Version,
				total:   f.Total,
				chunks:  make(map[uint32][]byte),
			}
			byID[g.id] = g
			groups = append(groups, g)
		} else {
			if g.total != f.Total {
				return nil, fmt.Errorf("%w: extension %q Total changed from %d to %d",
					ErrFragmentConflict, g.id, g.total, f.Total)
			}
			if g.version != f.Version {
				return nil, fmt.Errorf("%w: extension %q Version changed from %d to %d",
					ErrFragmentConflict, g.id, g.version, f.Version)
			}
		}

		if existing, dup := g.chunks[f.Index]; dup {
			if !bytes.Equal(existing, f.Data) {
				return nil, fmt.Errorf("%w: extension %q index %d carries different bytes on retransmission",
					ErrFragmentConflict, g.id, f.Index)
			}
			// Identical retransmission: collapse, count once.
			continue
		}
		g.chunks[f.Index] = cloneBytes(f.Data)
	}

	out := make([]Extension, 0, len(groups))
	for _, g := range groups {
		missing := make([]uint32, 0)
		var payload []byte
		for i := uint32(0); i < g.total; i++ {
			chunk, ok := g.chunks[i]
			if !ok {
				missing = append(missing, i)
				continue
			}
			payload = append(payload, chunk...)
		}
		if len(missing) > 0 {
			return nil, fmt.Errorf("%w: extension %q is missing fragment indexes %v",
				ErrFragmentIncomplete, g.id, missing)
		}
		out = append(out, Extension{ID: g.id, Version: g.version, Data: payload})
	}
	return out, nil
}

// SplitExtension splits an extension payload into deterministic transport
// fragments of at most chunkSize bytes. It is the synthetic counterpart of
// AssembleFragments and is primarily used by tests and local simulators.
// Empty payloads produce a single empty fragment.
func SplitExtension(ex Extension, chunkSize int) ([]Fragment, error) {
	if chunkSize <= 0 {
		return nil, fmt.Errorf("channelbinding: chunkSize must be positive, got %d", chunkSize)
	}
	total := uint32((len(ex.Data) + chunkSize - 1) / chunkSize)
	if total == 0 {
		total = 1
	}
	frags := make([]Fragment, 0, total)
	for i := uint32(0); i < total; i++ {
		start := int(i) * chunkSize
		end := start + chunkSize
		if end > len(ex.Data) {
			end = len(ex.Data)
		}
		var chunk []byte
		if start < len(ex.Data) {
			chunk = append([]byte(nil), ex.Data[start:end]...)
		}
		frags = append(frags, Fragment{
			ExtensionID: ex.ID,
			Version:     ex.Version,
			Index:       i,
			Total:       total,
			Data:        chunk,
		})
	}
	return frags, nil
}

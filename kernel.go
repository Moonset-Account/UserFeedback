// Package prefixbeam implements a deterministic CTC-style prefix beam
// decoding kernel for voice inference services.
//
// # Model
//
// Every frame carries exact rational probabilities over an ordered symbol
// vocabulary: the non-blank labels plus one CTC blank. A frame path is mapped
// to an output prefix with the CTC reduction
//
//	collapse adjacent equal frame symbols (blank included), then delete blanks
//
// This ordering is what makes a blank between two identical labels produce two
// repeated output tokens (e.g. a,-,a -> "aa"), while adjacent identical frames
// collapse (a,a -> "a").
//
// # Beam state
//
// For every surviving prefix the kernel keeps two exact rational masses:
//
//   - Weight.Blank:    mass of frame paths reaching the prefix whose last
//     processed frame is the blank symbol;
//   - Weight.NonBlank: mass whose last processed frame is a non-blank label.
//
// Whether emitting a label equal to the prefix tail extends the prefix depends
// on that state: the blank-ending mass may append the repeated token (a blank
// separates the runs), while the non-blank-ending mass only collapses into the
// same prefix. After a frame, all contributions reaching the same prefix are
// summed and the K prefixes with the largest Total weight are kept; exact
// ties are broken by lexicographic label order.
//
// # Sessions and migration
//
// Decode runs a whole segment in one pass. Session provides frame-by-frame
// incremental decoding. A Handoff checkpoints the beam immediately before the
// last confirmed frame together with that frame; RestoreHandoff plus
// Session.ReplayLast replays the frame exactly once in a new batch. The
// replayed, re-batched and one-shot traces are therefore identical prefix by
// prefix and weight by weight (verified in the test suite).
package prefixbeam

import (
	"encoding/binary"
	"errors"
	"fmt"
	"math/big"
	"sort"
	"strconv"
	"strings"
)

// SymbolTable is the ordered vocabulary. Symbol id i is the index of that
// symbol's probability in every Frame. The order of the non-blank ids is the
// "label order" used for tie breaking.
type SymbolTable struct {
	// Symbols are the display names in label order, including the blank.
	Symbols []string

	// BlankID is the id of the CTC blank symbol.
	BlankID int
}

// Validate reports whether the table is usable.
func (t SymbolTable) Validate() error {
	if len(t.Symbols) == 0 {
		return errors.New("prefixbeam: symbol table is empty")
	}
	if t.BlankID < 0 || t.BlankID >= len(t.Symbols) {
		return fmt.Errorf("prefixbeam: blank id %d outside symbol range [0,%d)", t.BlankID, len(t.Symbols))
	}
	return nil
}

// LabelIDs returns all non-blank symbol ids in ascending label order.
func (t SymbolTable) LabelIDs() []int {
	ids := make([]int, 0, len(t.Symbols)-1)
	for id := range t.Symbols {
		if id != t.BlankID {
			ids = append(ids, id)
		}
	}
	return ids
}

// Name returns the display name of symbol id.
func (t SymbolTable) Name(id int) string { return t.Symbols[id] }

// Config configures a decoding kernel.
type Config struct {
	// Table defines the ordered labels and the blank.
	Table SymbolTable

	// K is the beam width: at most K prefixes survive each frame. K >= 1.
	K int
}

// Validate checks the configuration.
func (c Config) Validate() error {
	if err := c.Table.Validate(); err != nil {
		return err
	}
	if c.K < 1 {
		return fmt.Errorf("prefixbeam: beam width K must be >= 1, got %d", c.K)
	}
	return nil
}

// Frame is one audio frame's rational probability distribution over the
// configured symbols. Probs[i] is the probability of symbol id i.
type Frame struct {
	Probs []*big.Rat
}

// Validate checks dimension and non-negativity against cfg.
func (f Frame) Validate(cfg Config) error {
	if len(f.Probs) != len(cfg.Table.Symbols) {
		return fmt.Errorf("prefixbeam: frame has %d probabilities, want %d symbols",
			len(f.Probs), len(cfg.Table.Symbols))
	}
	for id, p := range f.Probs {
		if p == nil {
			return fmt.Errorf("prefixbeam: probability for symbol id %d is nil", id)
		}
		if p.Sign() < 0 {
			return fmt.Errorf("prefixbeam: probability for symbol id %d is negative: %s", id, p)
		}
	}
	return nil
}

// Clone returns a deep copy of the frame's probability slice and rationals.
func (f Frame) Clone() Frame {
	cp := make([]*big.Rat, len(f.Probs))
	for i, p := range f.Probs {
		if p != nil {
			cp[i] = new(big.Rat).Set(p)
		}
	}
	return Frame{Probs: cp}
}

// MustRat parses an exact rational such as "1/3" or "2" and panics on error.
// It is intended for test data and configuration literals.
func MustRat(s string) *big.Rat {
	r, err := ParseRat(s)
	if err != nil {
		panic(err)
	}
	return r
}

// ParseRat parses an exact rational probability. Accepted forms include "1/3",
// "1", "0.25" and "1.5e-2" (the latter two are converted exactly).
func ParseRat(s string) (*big.Rat, error) {
	r, ok := new(big.Rat).SetString(s)
	if !ok || r == nil {
		return nil, fmt.Errorf("prefixbeam: invalid rational probability %q", s)
	}
	return r, nil
}

// Rat returns the exact rational num/den.
func Rat(num, den int64) *big.Rat {
	if den == 0 {
		panic("prefixbeam: Rat denominator is zero")
	}
	return big.NewRat(num, den)
}

// Prefix is a CTC-reduced label sequence: non-blank symbol ids in output
// order. The zero value is the empty prefix.
type Prefix struct {
	IDs []int
}

// Clone returns a copy with an independent id slice.
func (p Prefix) Clone() Prefix {
	if p.IDs == nil {
		return Prefix{}
	}
	return Prefix{IDs: append([]int(nil), p.IDs...)}
}

// String renders the prefix as "[1 2 3]" using ids.
func (p Prefix) String() string {
	if len(p.IDs) == 0 {
		return ""
	}
	parts := make([]string, len(p.IDs))
	for i, id := range p.IDs {
		parts[i] = strconv.Itoa(id)
	}
	return "[" + strings.Join(parts, " ") + "]"
}

// Format renders the prefix with the table's symbol names joined by sep.
func (p Prefix) Format(t SymbolTable, sep string) string {
	if len(p.IDs) == 0 {
		return ""
	}
	parts := make([]string, len(p.IDs))
	for i, id := range p.IDs {
		parts[i] = t.Name(id)
	}
	return strings.Join(parts, sep)
}

// ComparePrefixes orders prefixes by label order: lexicographic comparison of
// symbol ids in ascending order; when one prefix is a strict prefix of the
// other the shorter one sorts first. The comparison is a total order on
// distinct id sequences.
func ComparePrefixes(a, b Prefix) int {
	n := len(a.IDs)
	if len(b.IDs) < n {
		n = len(b.IDs)
	}
	for i := 0; i < n; i++ {
		if a.IDs[i] != b.IDs[i] {
			if a.IDs[i] < b.IDs[i] {
				return -1
			}
			return 1
		}
	}
	switch {
	case len(a.IDs) < len(b.IDs):
		return -1
	case len(a.IDs) > len(b.IDs):
		return 1
	default:
		return 0
	}
}

// prefixKey encodes a prefix as an immutable map key (length-prefixed
// uvarints), avoiding string collisions between id sequences.
func prefixKey(ids []int) string {
	var buf []byte
	buf = binary.AppendUvarint(buf, uint64(len(ids)))
	for _, id := range ids {
		buf = binary.AppendUvarint(buf, uint64(id))
	}
	return string(buf)
}

// Weight holds the two exact path masses for one prefix at a frame boundary.
type Weight struct {
	// Blank is the mass of paths whose last processed frame is blank.
	Blank *big.Rat

	// NonBlank is the mass of paths whose last processed frame is a
	// non-blank label; for such paths the last output token equals the last
	// emitted label.
	NonBlank *big.Rat
}

// Total returns Blank + NonBlank as a fresh rational.
func (w Weight) Total() *big.Rat {
	if w.Blank == nil || w.NonBlank == nil {
		panic("prefixbeam: Weight has nil rational")
	}
	return new(big.Rat).Add(w.Blank, w.NonBlank)
}

func (w Weight) clone() Weight {
	return Weight{
		Blank:    new(big.Rat).Set(w.Blank),
		NonBlank: new(big.Rat).Set(w.NonBlank),
	}
}

// BeamEntry is one ranked prefix with its split weights.
type BeamEntry struct {
	Prefix Prefix
	Weight Weight
}

// Beam is the ranked beam after a frame. Entries are ordered by total weight
// descending; exact ties are ordered by ComparePrefixes ascending (label
// order). At most Config.K entries are present.
type Beam struct {
	Entries []BeamEntry
}

// Len returns the number of beam entries.
func (b Beam) Len() int { return len(b.Entries) }

// Get returns the entry for the exact prefix ids.
func (b Beam) Get(ids ...int) (BeamEntry, bool) {
	key := prefixKey(ids)
	for _, e := range b.Entries {
		if prefixKey(e.Prefix.IDs) == key {
			return e, true
		}
	}
	return BeamEntry{}, false
}

// Best returns the first (highest ranked) entry.
func (b Beam) Best() (BeamEntry, bool) {
	if len(b.Entries) == 0 {
		return BeamEntry{}, false
	}
	return b.Entries[0], true
}

// RankedPrefixes returns the ranked prefix id sequences.
func (b Beam) RankedPrefixes() []Prefix {
	out := make([]Prefix, len(b.Entries))
	for i, e := range b.Entries {
		out[i] = e.Prefix.Clone()
	}
	return out
}

// FrameResult is the beam produced after processing one frame.
type FrameResult struct {
	// FrameIndex is the zero-based index of the frame in the segment.
	FrameIndex int

	// Beam is the ranked beam after this frame.
	Beam Beam
}

// InitialBeam returns the beam before frame zero: the empty prefix carrying
// unit mass in the blank-ending state. The empty history is treated as
// blank-ending so the first emitted label can start a prefix.
func InitialBeam() Beam {
	return Beam{Entries: []BeamEntry{{
		Prefix: Prefix{IDs: nil},
		Weight: Weight{Blank: big.NewRat(1, 1), NonBlank: big.NewRat(0, 1)},
	}}}
}

// accumulator is the mutable per-prefix aggregation during one frame step.
type accumulator struct {
	ids []int
	w   Weight
}

func newAccumulator(ids []int) *accumulator {
	return &accumulator{
		ids: append([]int(nil), ids...),
		w: Weight{
			Blank:    new(big.Rat),
			NonBlank: new(big.Rat),
		},
	}
}

func mulRat(a, b *big.Rat) *big.Rat { return new(big.Rat).Mul(a, b) }

// addInto sets dst to dst+x using a fresh destination for the arithmetic so
// that no aliasing assumption about big.Rat.Add is required.
func addInto(dst, x *big.Rat) {
	dst.Set(new(big.Rat).Add(dst, x))
}

// Step advances the beam by exactly one frame using the prefix beam transition
// rules. It does not mutate in. The returned beam is already merged, ranked
// and truncated to cfg.K.
//
// The transition rules per incoming prefix p with masses (pb, pnb):
//
//   - emit blank:  p stays p;       Blank[p]    += (pb+pnb) * q(blank);
//   - emit label l, p empty:        prefix [l]; NonBlank[[l]] += (pb+pnb)*q(l);
//   - emit l == last(p):
//   - blank-ending mass crosses the separating blank -> p+[l] (repeated
//     token), NonBlank[p+l] += pb*q(l);
//   - non-blank-ending mass is an adjacent repeat  -> p (collapsed),
//     NonBlank[p]   += pnb*q(l);
//   - emit l != last(p):            prefix p+[l]; NonBlank[p+l] +=
//     (pb+pnb)*q(l).
func Step(cfg Config, in Beam, frame Frame) (Beam, error) {
	if err := cfg.Validate(); err != nil {
		return Beam{}, err
	}
	if err := frame.Validate(cfg); err != nil {
		return Beam{}, err
	}

	acc := make(map[string]*accumulator, len(in.Entries)*2+1)
	get := func(ids []int) *accumulator {
		key := prefixKey(ids)
		a, ok := acc[key]
		if !ok {
			a = newAccumulator(ids)
			acc[key] = a
		}
		return a
	}

	blankID := cfg.Table.BlankID
	qBlank := frame.Probs[blankID]
	labelIDs := cfg.Table.LabelIDs()

	for _, e := range in.Entries {
		pb := e.Weight.Blank
		pnb := e.Weight.NonBlank
		total := new(big.Rat).Add(pb, pnb)
		tail := -1
		if len(e.Prefix.IDs) > 0 {
			tail = e.Prefix.IDs[len(e.Prefix.IDs)-1]
		}

		// Blank emission: the reduced prefix is unchanged and the new path
		// ends on blank.
		a := get(e.Prefix.IDs)
		addInto(a.w.Blank, mulRat(total, qBlank))

		for _, l := range labelIDs {
			ql := frame.Probs[l]
			if ql.Sign() == 0 {
				// A zero-probability symbol contributes nothing; skipping it
				// also keeps unreachable zero-weight prefixes out of the beam.
				continue
			}
			productAll := mulRat(total, ql)
			productBlank := mulRat(pb, ql)
			productNonBlank := mulRat(pnb, ql)
			switch {
			case len(e.Prefix.IDs) == 0:
				target := []int{l}
				ta := get(target)
				addInto(ta.w.NonBlank, productAll)
			case tail == l:
				// Repeated label at the prefix tail: the state decides whether
				// the token is doubled (blank-ending predecessor) or collapsed
				// (adjacent identical frame label).
				extended := make([]int, 0, len(e.Prefix.IDs)+1)
				extended = append(extended, e.Prefix.IDs...)
				extended = append(extended, l)
				ae := get(extended)
				addInto(ae.w.NonBlank, productBlank)

				ac := get(e.Prefix.IDs)
				addInto(ac.w.NonBlank, productNonBlank)
			default:
				extended := make([]int, 0, len(e.Prefix.IDs)+1)
				extended = append(extended, e.Prefix.IDs...)
				extended = append(extended, l)
				ae := get(extended)
				addInto(ae.w.NonBlank, productAll)
			}
		}
	}

	return rankAccumulators(acc, cfg.K), nil
}

// rankAccumulators merges the accumulator map into a sorted, K-truncated beam.
// Prefixes whose exact total mass is zero are dropped: no non-negative frame
// probability can ever give them positive mass later, and they are not
// hypotheses reached by any positive-probability path.
func rankAccumulators(acc map[string]*accumulator, k int) Beam {
	entries := make([]BeamEntry, 0, len(acc))
	for _, a := range acc {
		if a.w.Blank.Sign() == 0 && a.w.NonBlank.Sign() == 0 {
			continue
		}
		entries = append(entries, BeamEntry{
			Prefix: Prefix{IDs: a.ids},
			Weight: a.w.clone(),
		})
	}
	sort.Slice(entries, func(i, j int) bool {
		ti := entries[i].Weight.Total()
		tj := entries[j].Weight.Total()
		if c := ti.Cmp(tj); c != 0 {
			return c > 0 // larger total first
		}
		return ComparePrefixes(entries[i].Prefix, entries[j].Prefix) < 0
	})
	if len(entries) > k {
		entries = entries[:k]
	}
	return Beam{Entries: entries}
}

// Decode runs the prefix beam kernel over the complete segment in one pass and
// returns the ranked beam after every frame (result i corresponds to frame i).
func Decode(cfg Config, frames []Frame) ([]FrameResult, error) {
	if err := cfg.Validate(); err != nil {
		return nil, err
	}
	results := make([]FrameResult, 0, len(frames))
	beam := InitialBeam()
	for i, f := range frames {
		next, err := Step(cfg, beam, f)
		if err != nil {
			return nil, fmt.Errorf("prefixbeam: frame %d: %w", i, err)
		}
		results = append(results, FrameResult{FrameIndex: i, Beam: next})
		beam = next
	}
	return results, nil
}

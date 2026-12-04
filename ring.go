// Package ringverify implements an offline verification library for the
// rotating display-case disk that confirms which registered module is
// inserted by reading its ring-shaped black/white marker.
//
// # Model
//
//   - Each module carries a ring marker with N equally spaced cells indexed
//     0..N-1 clockwise. A cell value is White (0) or Black (1). All modules
//     in one library share the same N.
//   - A mountable read head has an angle expressed on the same N-cell grid
//     (slot a; the physical angle is a*360/N degrees), a unique non-negative
//     sequence number Index (the "角度序号" used for equal-cost tie
//     breaking), and a non-negative installation cost.
//   - A verification stop may have a rotation deviation d measured in marker
//     pitches. The allowed deviation set is D = {-Tol, ..., 0, ..., Tol}.
//     In one check the whole ring shares ONE deviation, so every head of a
//     candidate hypothesis uses the same d.
//   - With the chosen sign convention, head at slot a reads
//     Mark[(a+d) mod N] for a module at stop deviation d. The sign convention
//     is immaterial to the separation results because D is symmetric.
//
// The selector picks the minimum-cost subset of candidate heads such that,
// for every pair of distinct modules and every independent pair of stop
// deviations (dA, dB) in D, the full reading vectors over the selected heads
// differ. Equal-cost optima are resolved by choosing the lexicographically
// smallest sorted list of head Index values (a shorter prefix is smaller).
//
// When no head combination can separate two modules, Solve returns a
// *Collision witness naming the two modules and their indistinguishable
// stop deviations, together with the equal readings over every candidate
// head.
//
// Plan.Identify consumes actual observations (at most one marked unknown
// head) and returns either the unique module or a Reread outcome carrying
// the remaining candidate modules.
package ringverify

import (
	"errors"
	"fmt"
	"math"
	"sort"
)

// Bit is one ring marker cell: 0 is white, 1 is black.
type Bit uint8

const (
	// White is a white marker cell (0).
	White Bit = 0
	// Black is a black marker cell (1).
	Black Bit = 1
)

func (b Bit) valid() bool { return b == White || b == Black }

// MaxHeads is the largest number of candidate read heads supported. The exact
// solver represents a selection as a uint64 bit mask.
const MaxHeads = 64

// ErrInvalidInput wraps every caller-input validation failure.
var ErrInvalidInput = errors.New("ringverify: invalid input")

// ErrTooManyHeads is returned when more than MaxHeads candidate heads are
// supplied.
var ErrTooManyHeads = errors.New("ringverify: too many candidate heads")

// Module is one registered module with its ring marker.
type Module struct {
	// ID is the unique registered module identifier.
	ID string
	// Mark is the ring marker, length N, each element White or Black.
	Mark []Bit
}

// Head is one candidate position where a read head can be installed.
type Head struct {
	// Index is the angle sequence number (角度序号), unique and >= 0. It is
	// the tie-break order and the key used by Reading.
	Index int
	// Angle is the mounting angle as an N-grid slot in [0, N).
	Angle int
	// Cost is the installation cost, >= 0.
	Cost int
	// Name is an optional human-readable label.
	Name string
}

// Library holds the validated registry, candidate heads and the precomputed
// reading vectors for every module/deviation hypothesis.
type Library struct {
	N          int
	tolerance  int
	modules    []Module
	heads      []Head
	order      []int // indices into heads sorted by Head.Index ascending
	rankOfSeq  map[int]int
	deviations []int
	// vec[moduleIndex][deviationIndex][rank] is the bit read by the head at
	// sorted rank r for that hypothesis.
	vec [][][]Bit
}

// DeviationSet returns the allowed stop deviations
// D = {-Tol, -Tol+1, ..., Tol}.
func DeviationSet(tolerance int) []int {
	out := make([]int, 0, 2*tolerance+1)
	for d := -tolerance; d <= tolerance; d++ {
		out = append(out, d)
	}
	return out
}

// SlotFromDegrees converts a physical angle in degrees to the nearest slot on
// an N-cell ring grid, normalized to [0, N).
func SlotFromDegrees(degrees float64, n int) int {
	if n <= 0 {
		return 0
	}
	s := int(math.Round(degrees / 360.0 * float64(n)))
	s %= n
	if s < 0 {
		s += n
	}
	return s
}

// DegreesFromSlot converts an N-grid slot to physical degrees.
func DegreesFromSlot(slot, n int) float64 {
	if n <= 0 {
		return 0
	}
	return float64(slot) * 360.0 / float64(n)
}

// normalizeIndex reduces x modulo n into [0, n).
func normalizeIndex(x, n int) int {
	x %= n
	if x < 0 {
		x += n
	}
	return x
}

// NewLibrary validates the inputs and builds an offline verification library.
// tolerance is the allowed stop deviation in marker pitches and must satisfy
// 0 <= tolerance < len(marker).
func NewLibrary(modules []Module, heads []Head, tolerance int) (*Library, error) {
	if len(modules) == 0 {
		return nil, fmt.Errorf("%w: at least one module is required", ErrInvalidInput)
	}
	if tolerance < 0 {
		return nil, fmt.Errorf("%w: tolerance must be >= 0, got %d", ErrInvalidInput, tolerance)
	}
	if len(heads) > MaxHeads {
		return nil, fmt.Errorf("%w: got %d candidate heads, maximum is %d", ErrTooManyHeads, len(heads), MaxHeads)
	}

	n := 0
	seenIDs := make(map[string]bool, len(modules))
	ms := make([]Module, len(modules))
	for i, m := range modules {
		if m.ID == "" {
			return nil, fmt.Errorf("%w: module at slice position %d has an empty ID", ErrInvalidInput, i)
		}
		if seenIDs[m.ID] {
			return nil, fmt.Errorf("%w: duplicate module ID %q", ErrInvalidInput, m.ID)
		}
		seenIDs[m.ID] = true
		if len(m.Mark) == 0 {
			return nil, fmt.Errorf("%w: module %q has an empty marker", ErrInvalidInput, m.ID)
		}
		if n == 0 {
			n = len(m.Mark)
		} else if len(m.Mark) != n {
			return nil, fmt.Errorf("%w: module %q marker length %d differs from ring size %d", ErrInvalidInput, m.ID, len(m.Mark), n)
		}
		for k, b := range m.Mark {
			if !b.valid() {
				return nil, fmt.Errorf("%w: module %q marker cell %d has invalid value %d (want 0 or 1)", ErrInvalidInput, m.ID, k, int(b))
			}
		}
		ms[i] = Module{ID: m.ID, Mark: append([]Bit(nil), m.Mark...)}
	}
	if tolerance >= n {
		return nil, fmt.Errorf("%w: tolerance %d must be < ring size %d (deviation is measured in marker pitches)", ErrInvalidInput, tolerance, n)
	}

	hs := make([]Head, len(heads))
	seenSeq := make(map[int]bool, len(heads))
	for i, h := range heads {
		if h.Index < 0 {
			return nil, fmt.Errorf("%w: head at slice position %d has negative Index %d", ErrInvalidInput, i, h.Index)
		}
		if seenSeq[h.Index] {
			return nil, fmt.Errorf("%w: duplicate head angle sequence Index %d", ErrInvalidInput, h.Index)
		}
		seenSeq[h.Index] = true
		if h.Angle < 0 || h.Angle >= n {
			return nil, fmt.Errorf("%w: head Index %d Angle %d is outside ring slots [0,%d)", ErrInvalidInput, h.Index, h.Angle, n)
		}
		if h.Cost < 0 {
			return nil, fmt.Errorf("%w: head Index %d has negative cost %d", ErrInvalidInput, h.Index, h.Cost)
		}
		hs[i] = h
	}

	order := make([]int, len(hs))
	for i := range order {
		order[i] = i
	}
	sort.SliceStable(order, func(a, b int) bool {
		return hs[order[a]].Index < hs[order[b]].Index
	})
	rankOfSeq := make(map[int]int, len(hs))
	for rank, hi := range order {
		rankOfSeq[hs[hi].Index] = rank
	}

	l := &Library{
		N:          n,
		tolerance:  tolerance,
		modules:    ms,
		heads:      hs,
		order:      order,
		rankOfSeq:  rankOfSeq,
		deviations: DeviationSet(tolerance),
	}
	l.vec = l.buildVectors()
	return l, nil
}

func (l *Library) buildVectors() [][][]Bit {
	k := len(l.order)
	v := make([][][]Bit, len(l.modules))
	for mi, m := range l.modules {
		v[mi] = make([][]Bit, len(l.deviations))
		for di, d := range l.deviations {
			row := make([]Bit, k)
			for rank, hi := range l.order {
				row[rank] = m.Mark[normalizeIndex(l.heads[hi].Angle+d, l.N)]
			}
			v[mi][di] = row
		}
	}
	return v
}

// RingSize returns N, the number of cells in every ring marker.
func (l *Library) RingSize() int { return l.N }

// Tolerance returns the allowed stop deviation in marker pitches.
func (l *Library) Tolerance() int { return l.tolerance }

// DeviationSet returns a copy of the allowed deviation set.
func (l *Library) DeviationSet() []int { return append([]int(nil), l.deviations...) }

// Modules returns copies of the registered modules in registration order.
func (l *Library) Modules() []Module {
	out := make([]Module, len(l.modules))
	for i, m := range l.modules {
		out[i] = Module{ID: m.ID, Mark: append([]Bit(nil), m.Mark...)}
	}
	return out
}

// Heads returns copies of all candidate heads in input order.
func (l *Library) Heads() []Head { return append([]Head(nil), l.heads...) }

// Collision is a witness that two modules cannot be distinguished by any
// subset of the candidate heads at the reported stop deviations.
type Collision struct {
	// ModuleA and ModuleB are the two registered module IDs.
	ModuleA string
	ModuleB string
	// DevA and DevB are their stop deviations in pitches, both within the
	// allowed tolerance.
	DevA int
	DevB int
	// ReadA and ReadB are the equal readings over ALL candidate heads in
	// ascending Head.Index order.
	ReadA []Bit
	ReadB []Bit
	// DiffMask has bit rank r set when the two hypotheses differ at the
	// candidate head of sorted rank r. A zero mask means even installing all
	// candidate heads cannot separate this pair.
	DiffMask uint64
	// RingLevel is true when the two complete N-cell rings are equal at these
	// deviations (i.e. the indistinguishability is a property of the markers
	// themselves, not of the limited candidate-angle set).
	RingLevel bool
}

// Describe returns a human-readable description of the collision witness.
func (c *Collision) Describe() string {
	return fmt.Sprintf(
		"modules %q and %q are indistinguishable at stop deviations dA=%d, dB=%d: "+
			"identical readings over all %d candidate heads (diff mask 0x%x, full-ring symmetry=%v)",
		c.ModuleA, c.ModuleB, c.DevA, c.DevB, len(c.ReadA), c.DiffMask, c.RingLevel,
	)
}

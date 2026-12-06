// Package tensorplan builds deterministic, verified plans for in-place
// view-to-view copies over one linear backing array.
//
// A View is described by logical dimensions, the physical index of logical
// coordinate zero, and one signed element stride per dimension. Zero strides
// express broadcasting/repeated addresses; negative strides express flips.
//
// The planner compresses the row-major assignment stream to the last write for
// each destination address and schedules primitive Copy, StoreTemp and
// LoadTemp operations. Its schedule is optimal under the scalar operation
// model used by this package: zero temporary slots for acyclic address
// dependencies and one reusable slot for every disjoint address cycle.
package tensorplan

import (
	"fmt"
)

// ErrInvalidView marks a malformed strided view.
var ErrInvalidView = fmt.Errorf("tensorplan: invalid view")

// View is a strided view into a linear array of elements.
//
// Physical address of coordinate (c[0], ..., c[n-1]) is:
//
//	Offset + sum(c[d] * Strides[d])
//
// Strides may be negative or zero. Shape[d] is the number of logical
// coordinates along dimension d. Row-major enumeration increments the last
// dimension fastest.
type View struct {
	Shape   []int
	Offset  int
	Strides []int
}

// Validate checks the structural invariants of a View.
func (v View) Validate() error {
	if len(v.Shape) != len(v.Strides) {
		return fmt.Errorf("%w: Shape and Strides have different lengths", ErrInvalidView)
	}
	for i, n := range v.Shape {
		if n < 0 {
			return fmt.Errorf("%w: shape dimension %d is negative", ErrInvalidView, i)
		}
	}
	return nil
}

// Bounds returns the minimum and maximum physical addresses reachable by the
// view. It does not know the backing-array length; callers that need a buffer
// check can compare these bounds with that length.
func (v View) Bounds() (minAddress int, maxAddress int, err error) {
	if err = v.Validate(); err != nil {
		return 0, 0, err
	}
	minAddress, maxAddress = v.Offset, v.Offset
	for d, n := range v.Shape {
		if n == 0 {
			continue
		}
		contribution := (n - 1) * v.Strides[d]
		if contribution < 0 {
			minAddress += contribution
		} else {
			maxAddress += contribution
		}
	}
	return minAddress, maxAddress, nil
}

// AddressAt returns the physical address for a logical coordinate.
func (v View) AddressAt(coords []int) (int, error) {
	if len(coords) != len(v.Shape) {
		return 0, fmt.Errorf("%w: coordinate rank does not match shape rank", ErrInvalidView)
	}
	address := v.Offset
	for d, coordinate := range coords {
		if coordinate < 0 || coordinate >= v.Shape[d] {
			return 0, fmt.Errorf("%w: coordinate %d is out of range for dimension %d", ErrInvalidView, coordinate, d)
		}
		address += coordinate * v.Strides[d]
	}
	return address, nil
}

// rowMajorAdvance advances coords by one row-major step, with the final
// dimension changing fastest. It returns false after the final coordinate has
// been advanced past the end.
func rowMajorAdvance(coords []int, shape []int) bool {
	for d := len(shape) - 1; d >= 0; d-- {
		coords[d]++
		if coords[d] < shape[d] {
			return true
		}
		coords[d] = 0
	}
	return false
}

// broadcastOutputShape right-aligns two shapes and applies NumPy-style
// broadcasting. A missing leading dimension behaves as extent one.
func broadcastOutputShape(a, b []int) ([]int, error) {
	rank := len(a)
	if len(b) > rank {
		rank = len(b)
	}
	out := make([]int, rank)
	for d := 0; d < rank; d++ {
		ai := d - (rank - len(a))
		bi := d - (rank - len(b))
		av, bv := 1, 1
		if ai >= 0 {
			av = a[ai]
		}
		if bi >= 0 {
			bv = b[bi]
		}
		switch {
		case av == bv:
			out[d] = av
		case av == 1:
			out[d] = bv
		case bv == 1:
			out[d] = av
		default:
			return nil, fmt.Errorf("%w: shapes %v and %v are not broadcast-compatible", ErrInvalidView, a, b)
		}
	}
	return out, nil
}

// coordinateForView maps an output broadcast coordinate back to one view's
// coordinates. A view dimension of extent one is always coordinate zero when
// it is broadcast to a larger output extent.
func coordinateForView(outputCoords []int, view View, outputRank int) []int {
	coords := make([]int, len(view.Shape))
	leadingMissing := outputRank - len(view.Shape)
	for d := 0; d < outputRank; d++ {
		vd := d - leadingMissing
		if vd < 0 {
			continue
		}
		if view.Shape[vd] == 1 {
			coords[vd] = 0
		} else {
			coords[vd] = outputCoords[d]
		}
	}
	return coords
}

// Pair is one elementwise logical assignment in row-major order. Source and
// Destination are physical element indices in the shared backing array.
type Pair struct {
	Source      int
	Destination int
}

// EnumeratePairs enumerates source/destination physical-address pairs in
// logical row-major order. Equal-rank equal-shape views are handled directly;
// compatible differing shapes are broadcast right-to-left. Zero strides are
// the usual strided form of broadcast and are handled by AddressAt.
func EnumeratePairs(source, destination View) ([]Pair, error) {
	if err := source.Validate(); err != nil {
		return nil, fmt.Errorf("source view: %w", err)
	}
	if err := destination.Validate(); err != nil {
		return nil, fmt.Errorf("destination view: %w", err)
	}

	outputShape, err := broadcastOutputShape(source.Shape, destination.Shape)
	if err != nil {
		return nil, err
	}
	for _, extent := range outputShape {
		if extent == 0 {
			return []Pair{}, nil
		}
	}

	pairs := make([]Pair, 0)
	coords := make([]int, len(outputShape))
	for {
		sourceCoords := coordinateForView(coords, source, len(outputShape))
		destinationCoords := coordinateForView(coords, destination, len(outputShape))

		sourceAddress, err := source.AddressAt(sourceCoords)
		if err != nil {
			return nil, fmt.Errorf("source at row-major coordinate %v: %w", coords, err)
		}
		destinationAddress, err := destination.AddressAt(destinationCoords)
		if err != nil {
			return nil, fmt.Errorf("destination at row-major coordinate %v: %w", coords, err)
		}
		pairs = append(pairs, Pair{Source: sourceAddress, Destination: destinationAddress})

		if !rowMajorAdvance(coords, outputShape) {
			break
		}
	}
	return pairs, nil
}

package younggc

// Gen identifies the generation an object currently lives in.
type Gen int

const (
	// Young objects are allocated in the nursery and moved by minor
	// collections.
	Young Gen = iota
	// Old objects live in the card-managed old generation and never move
	// during a minor collection.
	Old
)

// Object is a stable handle to a managed object. Handles survive
// collections; the address changes when the object is moved.
type Object struct {
	size       int
	ptrOffsets []int
	refs       []*Object

	gen      Gen
	age      int
	addr     uint64
	alive    bool
	moved    bool
	promoted bool
}

// Size returns the object size in bytes.
func (o *Object) Size() int { return o.size }

// Addr returns the current address. It is only meaningful while the
// object is alive.
func (o *Object) Addr() uint64 { return o.addr }

// Gen returns the object's current generation.
func (o *Object) Gen() Gen { return o.gen }

// Age is the number of minor collections the object has survived.
func (o *Object) Age() int { return o.age }

// Alive reports whether the object has survived every collection so far.
func (o *Object) Alive() bool { return o.alive }

// PointerOffsets returns the explicit byte offsets of pointer fields.
func (o *Object) PointerOffsets() []int {
	out := make([]int, len(o.ptrOffsets))
	copy(out, o.ptrOffsets)
	return out
}

// RefAt returns the reference stored at the given pointer field offset.
func (o *Object) RefAt(offset int) (*Object, bool) {
	i := o.fieldIndex(offset)
	if i < 0 {
		return nil, false
	}
	return o.refs[i], true
}

// fieldIndex maps a byte offset to the field index.
func (o *Object) fieldIndex(offset int) int {
	for i, off := range o.ptrOffsets {
		if off == offset {
			return i
		}
	}
	return -1
}

// ref returns the value stored at a pointer field offset, or nil when
// the offset is not a pointer field or the slot is empty.
func (o *Object) ref(offset int) *Object {
	if i := o.fieldIndex(offset); i >= 0 {
		return o.refs[i]
	}
	return nil
}

// anyYoungRef reports whether the object still holds a young reference.
func (o *Object) anyYoungRef() bool {
	for _, r := range o.refs {
		if r != nil && r.gen == Young {
			return true
		}
	}
	return false
}

// RootSlot is a mutable global/local root cell. The collector rewrites
// Ref when the referent moves.
type RootSlot struct {
	Ref *Object
}

// Get returns the current root value.
func (s *RootSlot) Get() *Object { return s.Ref }

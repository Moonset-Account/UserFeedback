package framex

import (
	"errors"
	"fmt"
	"sort"
)

type fieldInfo struct {
	field     Field
	positions []int // frame-linear positions, sorted ascending
}

type variantInfo struct {
	code      uint64
	members   map[string]struct{} // field names owned while active, incl. discriminant
	memberLst []string
}

// Translator holds two validated, mutually compatible layout declarations and
// converts frames between them in both directions. A Translator is safe for
// concurrent use; translations operate solely on the caller-provided byte
// slices and never share state between calls.
type Translator struct {
	a, b *Layout

	aFields, bFields map[string]fieldInfo
	aVars, bVars     map[uint64]*variantInfo
	aDisc, bDisc     fieldInfo
}

// NewTranslator validates both layouts and their cross-bus compatibility and
// returns a ready-to-use Translator.
//
// Compatibility rules:
//   - both layouts describe frames of the same byte length;
//   - both declare the same set of discriminant codes and the same variant
//     membership (by field name);
//   - every non-discriminant field of one layout exists in the other under the
//     same name — its width and signedness may differ, because each bus may
//     give the same measurement a different fixed-width encoding; values that
//     do not fit the destination field fail the translation atomically;
//   - within one layout no two fields overlap and all stay inside the frame.
func NewTranslator(a, b *Layout) (*Translator, error) {
	if a == nil || b == nil {
		return nil, errors.New("framex: layout must not be nil")
	}
	ai, avi, ad, err := buildLayout(a)
	if err != nil {
		return nil, fmt.Errorf("framex: layout %q: %w", a.Name, err)
	}
	bi, bvi, bd, err := buildLayout(b)
	if err != nil {
		return nil, fmt.Errorf("framex: layout %q: %w", b.Name, err)
	}
	if a.FrameBytes != b.FrameBytes {
		return nil, errors.New("framex: frame byte lengths differ")
	}
	if len(avi) != len(bvi) {
		return nil, errors.New("framex: variant code sets differ")
	}
	for code, av := range avi {
		bv, ok := bvi[code]
		if !ok {
			return nil, fmt.Errorf("framex: variant code %d missing in layout %q", code, b.Name)
		}
		if len(av.memberLst) != len(bv.memberLst) {
			return nil, fmt.Errorf("framex: variant %d field counts differ", code)
		}
		for _, name := range av.memberLst {
			if _, ok := bv.members[name]; !ok {
				return nil, fmt.Errorf("framex: variant %d: field %q missing on other layout", code, name)
			}
		}
	}
	for name := range ai {
		if _, ok := bi[name]; !ok {
			return nil, fmt.Errorf("framex: field %q missing in layout %q", name, b.Name)
		}
	}
	for name := range bi {
		if _, ok := ai[name]; !ok {
			return nil, fmt.Errorf("framex: field %q missing in layout %q", name, a.Name)
		}
	}
	return &Translator{
		a: a, b: b,
		aFields: ai, bFields: bi,
		aVars: avi, bVars: bvi,
		aDisc: ad, bDisc: bd,
	}, nil
}

func buildLayout(l *Layout) (map[string]fieldInfo, map[uint64]*variantInfo, fieldInfo, error) {
	if l.FrameBytes <= 0 {
		return nil, nil, fieldInfo{}, errors.New("frame byte length must be positive")
	}
	if l.Numbering != BitNumberingLSB0 && l.Numbering != BitNumberingMSB0 {
		return nil, nil, fieldInfo{}, errors.New("invalid bit numbering")
	}
	if l.Endian != ByteOrderLittle && l.Endian != ByteOrderBig {
		return nil, nil, fieldInfo{}, errors.New("invalid byte order")
	}
	if l.Fields == nil {
		return nil, nil, fieldInfo{}, errors.New("fields map must not be nil")
	}
	if l.Variants == nil || len(l.Variants) == 0 {
		return nil, nil, fieldInfo{}, errors.New("at least one variant is required")
	}

	disc, err := makeFieldInfo(l, l.Discriminant)
	if err != nil {
		return nil, nil, fieldInfo{}, fmt.Errorf("discriminant: %w", err)
	}
	if _, dup := l.Fields[disc.field.Name]; dup {
		return nil, nil, fieldInfo{}, errors.New("discriminant must not also appear in Fields")
	}

	infos := make(map[string]fieldInfo, len(l.Fields)+1)
	infos[disc.field.Name] = disc
	names := make([]string, 0, len(l.Fields))
	for name := range l.Fields {
		names = append(names, name)
	}
	sort.Strings(names)
	for _, name := range names {
		f := l.Fields[name]
		if f.Name == "" {
			f.Name = name
		} else if f.Name != name {
			return nil, nil, fieldInfo{}, fmt.Errorf("field %q: map key and Field.Name disagree", name)
		}
		info, err := makeFieldInfo(l, f)
		if err != nil {
			return nil, nil, fieldInfo{}, fmt.Errorf("field %q: %w", name, err)
		}
		infos[name] = info
	}

	// Two fields conflict only when some variant can activate both of them.
	// Mutually exclusive variant members are allowed to reuse the same bits.
	// The discriminant coexists with every field, so it is checked against all.
	all := make([]fieldInfo, 0, len(infos))
	all = append(all, disc)
	for _, name := range names {
		all = append(all, infos[name])
	}
	for i := 0; i < len(all); i++ {
		for j := i + 1; j < len(all); j++ {
			if !intersects(all[i].positions, all[j].positions) {
				continue
			}
			nameI, nameJ := all[i].field.Name, all[j].field.Name
			if nameI == disc.field.Name || nameJ == disc.field.Name {
				return nil, nil, fieldInfo{}, fmt.Errorf("field %q overlaps discriminant %q",
					nonDisc(nameI, disc.field.Name), disc.field.Name)
			}
			if !fieldsCoexist(l.Variants, nameI, nameJ) {
				continue
			}
			return nil, nil, fieldInfo{}, fmt.Errorf("fields %q and %q overlap within a variant", nameI, nameJ)
		}
	}

	variants := make(map[uint64]*variantInfo, len(l.Variants))
	codes := make([]uint64, 0, len(l.Variants))
	for code := range l.Variants {
		codes = append(codes, code)
	}
	sort.Slice(codes, func(i, j int) bool { return codes[i] < codes[j] })
	for _, code := range codes {
		v := l.Variants[code]
		if v.Code != 0 && v.Code != code {
			return nil, nil, fieldInfo{}, fmt.Errorf("variant map code %d disagrees with Variant.Code %d", code, v.Code)
		}
		if !validValue(l.Discriminant, int64(code)) {
			return nil, nil, fieldInfo{}, fmt.Errorf("variant code %d does not fit discriminant", code)
		}
		vi := &variantInfo{
			code:    code,
			members: map[string]struct{}{disc.field.Name: {}},
		}
		seen := map[string]bool{}
		for _, name := range v.Fields {
			if name == disc.field.Name {
				return nil, nil, fieldInfo{}, fmt.Errorf("variant %d lists discriminant explicitly", code)
			}
			if _, ok := infos[name]; !ok {
				return nil, nil, fieldInfo{}, fmt.Errorf("variant %d references unknown field %q", code, name)
			}
			if seen[name] {
				return nil, nil, fieldInfo{}, fmt.Errorf("variant %d lists field %q twice", code, name)
			}
			seen[name] = true
			vi.members[name] = struct{}{}
			vi.memberLst = append(vi.memberLst, name)
		}
		variants[code] = vi
	}
	return infos, variants, disc, nil
}

func makeFieldInfo(l *Layout, f Field) (fieldInfo, error) {
	if f.Name == "" {
		return fieldInfo{}, errors.New("field name must not be empty")
	}
	pos, err := fieldBitPositions(l.Numbering, l.FrameBytes, f)
	if err != nil {
		return fieldInfo{}, err
	}
	return fieldInfo{field: f, positions: pos}, nil
}

// intersects reports whether two ascending position slices share an element.
func intersects(a, b []int) bool {
	i, j := 0, 0
	for i < len(a) && j < len(b) {
		switch {
		case a[i] == b[j]:
			return true
		case a[i] < b[j]:
			i++
		default:
			j++
		}
	}
	return false
}

// fieldsCoexist reports whether at least one variant lists both field names.
func fieldsCoexist(variants map[uint64]Variant, x, y string) bool {
	for _, v := range variants {
		hasX, hasY := false, false
		for _, name := range v.Fields {
			switch name {
			case x:
				hasX = true
			case y:
				hasY = true
			}
		}
		if hasX && hasY {
			return true
		}
	}
	return false
}

func nonDisc(x, disc string) string {
	if x == disc {
		return ""
	}
	return x
}

// AToB translates a frame declared by layout A into layout B.
//
// target carries the pre-existing frame on the B side and is never modified: a
// freshly allocated output frame is returned. Bits not interpreted by the
// selected B variant are copied from target. When target's discriminant names
// a different, known variant, bits exclusive to that old variant are cleared
// first; permanently reserved bits (owned by no variant at all) are always
// preserved. The second result lists every frame-linear bit interval that
// differs between target and the output.
//
// A source value outside the destination field's signed/unsigned fixed-width
// range fails the whole translation atomically: no result is returned and no
// input is mutated.
func (t *Translator) AToB(in, target []byte) ([]byte, []BitRange, error) {
	return t.translate(t.a, t.b, t.aFields, t.bFields, t.aVars, t.bVars, t.aDisc, t.bDisc, in, target)
}

// BToA is the inverse direction of AToB, with identical preservation and
// variant-switch clearing semantics.
func (t *Translator) BToA(in, target []byte) ([]byte, []BitRange, error) {
	return t.translate(t.b, t.a, t.bFields, t.aFields, t.bVars, t.aVars, t.bDisc, t.aDisc, in, target)
}

func (t *Translator) translate(
	srcLayout, dstLayout *Layout,
	srcFields, dstFields map[string]fieldInfo,
	srcVars, dstVars map[uint64]*variantInfo,
	srcDisc, dstDisc fieldInfo,
	in, target []byte,
) ([]byte, []BitRange, error) {
	if len(in) != srcLayout.FrameBytes {
		return nil, nil, fmt.Errorf("framex: input frame is %d bytes, layout expects %d", len(in), srcLayout.FrameBytes)
	}
	if len(target) != dstLayout.FrameBytes {
		return nil, nil, fmt.Errorf("framex: target frame is %d bytes, layout expects %d", len(target), dstLayout.FrameBytes)
	}

	code, err := readField(srcLayout, srcDisc.field, in)
	if err != nil {
		return nil, nil, err
	}
	newVar, ok := srcVars[uint64(code)]
	if !ok {
		return nil, nil, fmt.Errorf("framex: source discriminant value %d selects no declared variant", code)
	}
	dstVar, ok := dstVars[uint64(code)]
	if !ok {
		// Ruled out by NewTranslator, kept defensive.
		return nil, nil, fmt.Errorf("framex: destination layout has no variant %d", code)
	}

	// Read every source-side value of the selected variant and validate it
	// against the destination field before mutating anything, so an
	// out-of-range value fails the whole translation atomically.
	values := make(map[string]int64, len(newVar.memberLst))
	for _, name := range newVar.memberLst {
		sf := srcFields[name]
		v, err := readField(srcLayout, sf.field, in)
		if err != nil {
			return nil, nil, err
		}
		df := dstFields[name]
		if !validValue(df.field, v) {
			return nil, nil, fmt.Errorf("framex: field %q value %d outside %d-bit %s range",
				name, v, df.field.Width, signKind(df.field.Signed))
		}
		values[name] = v
	}

	out := append([]byte(nil), target...)
	orig := append([]byte(nil), target...)

	// Variant switch: clear bits owned exclusively by the old variant. An
	// unknown old discriminant means no ownership can be established, so no
	// interpreted bit is cleared; permanently reserved bits are never part of
	// any variant's member set and stay untouched regardless.
	oldCode, err := readField(dstLayout, dstDisc.field, target)
	if err != nil {
		return nil, nil, err
	}
	if oldVar, known := dstVars[uint64(oldCode)]; known && uint64(oldCode) != uint64(code) {
		for name := range oldVar.members {
			if _, stillOwned := dstVar.members[name]; stillOwned {
				continue
			}
			for _, p := range dstFields[name].positions {
				out[p/8] &^= byte(1) << (uint(p) % 8)
			}
		}
	}

	// Discriminant first, then the variant's measurement fields.
	if err := writeField(dstLayout, dstDisc.field, code, out); err != nil {
		return nil, nil, err
	}
	for _, name := range dstVar.memberLst {
		if err := writeField(dstLayout, dstFields[name].field, values[name], out); err != nil {
			return nil, nil, err
		}
	}

	return out, diffBits(orig, out), nil
}

func signKind(signed bool) string {
	if signed {
		return "signed"
	}
	return "unsigned"
}

// diffBits returns the minimal disjoint, sorted half-open frame-linear
// intervals covering every bit that differs between two equal-length frames.
func diffBits(a, b []byte) []BitRange {
	var changed []int
	for i := range a {
		diff := a[i] ^ b[i]
		if diff == 0 {
			continue
		}
		base := i * 8
		for bit := 0; bit < 8; bit++ {
			if diff&(byte(1)<<uint(bit)) != 0 {
				changed = append(changed, base+bit)
			}
		}
	}
	if len(changed) == 0 {
		return []BitRange{}
	}
	ranges := make([]BitRange, 0, len(changed))
	lo, hi := changed[0], changed[0]+1
	for _, p := range changed[1:] {
		if p == hi {
			hi = p + 1
			continue
		}
		ranges = append(ranges, BitRange{Lo: lo, Hi: hi})
		lo, hi = p, p+1
	}
	ranges = append(ranges, BitRange{Lo: lo, Hi: hi})
	return ranges
}

// FieldBitPositions returns the frame-linear bit positions (LSB0 within each
// byte, byte*8+offset) occupied by the named field of l. Positions are sorted
// ascending; under MSB0 numbering a cross-byte field can occupy a
// non-contiguous set. It lets callers map returned BitRange values back to
// declared fields regardless of the bus's document numbering.
func FieldBitPositions(l *Layout, name string) ([]int, error) {
	if l == nil {
		return nil, errors.New("framex: layout must not be nil")
	}
	if name == l.Discriminant.Name {
		return fieldBitPositions(l.Numbering, l.FrameBytes, l.Discriminant)
	}
	f, ok := l.Fields[name]
	if !ok {
		return nil, fmt.Errorf("framex: layout %q has no field %q", l.Name, name)
	}
	pos, err := fieldBitPositions(l.Numbering, l.FrameBytes, f)
	if err != nil {
		return nil, err
	}
	return append([]int(nil), pos...), nil
}

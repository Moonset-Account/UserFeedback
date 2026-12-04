package framex

import (
	"bytes"
	"testing"
)

// TestValidationBranchesAndWidth64 exercises the construction-time validation
// branches and the 64-bit width/signed paths that the main tests do not reach.
func TestValidationBranchesAndWidth64(t *testing.T) {
	t.Run("nil layout", func(t *testing.T) {
		if _, err := NewTranslator(nil, layoutB()); err == nil {
			t.Fatal("nil first layout must error")
		}
		if _, err := NewTranslator(layoutA(), nil); err == nil {
			t.Fatal("nil second layout must error")
		}
	})

	base := func() *Layout {
		l := layoutA()
		return l
	}
	t.Run("frame length and enum validation", func(t *testing.T) {
		l := base()
		l.FrameBytes = 0
		if _, err := NewTranslator(l, layoutB()); err == nil {
			t.Fatal("non-positive frame length must error")
		}
		l = base()
		l.Numbering = 9
		if _, err := NewTranslator(l, layoutB()); err == nil {
			t.Fatal("invalid bit numbering must error")
		}
		l = base()
		l.Endian = 9
		if _, err := NewTranslator(l, layoutB()); err == nil {
			t.Fatal("invalid byte order must error")
		}
		l = base()
		l.Fields = nil
		if _, err := NewTranslator(l, layoutB()); err == nil {
			t.Fatal("nil fields map must error")
		}
		l = base()
		l.Variants = nil
		if _, err := NewTranslator(l, layoutB()); err == nil {
			t.Fatal("nil variants map must error")
		}
	})

	t.Run("discriminant and field constraints", func(t *testing.T) {
		l := base()
		l.Fields["mode"] = Field{Name: "mode", StartBit: 8, Width: 2}
		if _, err := NewTranslator(l, layoutB()); err == nil {
			t.Fatal("discriminant duplicated in Fields must error")
		}
		l = base()
		l.Fields["speed"] = Field{Name: "speed", StartBit: 16, Width: 0}
		if _, err := NewTranslator(l, layoutB()); err == nil {
			t.Fatal("zero width must error")
		}
		l = base()
		l.Fields["speed"] = Field{Name: "speed", StartBit: 16, Width: 65}
		if _, err := NewTranslator(l, layoutB()); err == nil {
			t.Fatal("width above 64 must error")
		}
		l = base()
		l.Fields["speed"] = Field{Name: "speed", StartBit: 250, Width: 2}
		if _, err := NewTranslator(l, layoutB()); err == nil {
			t.Fatal("start outside frame must error")
		}
		l = base()
		l.Fields["ghost"] = Field{Name: "different", StartBit: 28, Width: 2}
		if _, err := NewTranslator(l, layoutB()); err == nil {
			t.Fatal("map key / Field.Name mismatch must error")
		}
		l = base()
		v := l.Variants[1]
		v.Fields = append(v.Fields, "mode")
		l.Variants[1] = v
		if _, err := NewTranslator(l, layoutB()); err == nil {
			t.Fatal("variant listing discriminant must error")
		}
		l = base()
		l.Variants[1] = Variant{Code: 1, Fields: []string{"temp", "unknown"}}
		if _, err := NewTranslator(l, layoutB()); err == nil {
			t.Fatal("unknown variant field must error")
		}
		l = base()
		l.Variants[1] = Variant{Code: 1, Fields: []string{"temp", "temp"}}
		if _, err := NewTranslator(l, layoutB()); err == nil {
			t.Fatal("duplicated variant field must error")
		}
		l = base()
		l.Variants[1] = Variant{Code: 7, Fields: []string{"temp", "speed"}}
		if _, err := NewTranslator(l, layoutB()); err == nil {
			t.Fatal("Variant.Code disagreement must error")
		}
	})

	t.Run("cross-layout mismatch", func(t *testing.T) {
		badLen := layoutB()
		badLen.FrameBytes = 8
		if _, err := NewTranslator(layoutA(), badLen); err == nil {
			t.Fatal("frame length mismatch must error")
		}
		renamed := layoutB()
		renamed.Fields["speed2"] = renamed.Fields["speed"]
		delete(renamed.Fields, "speed")
		renamed.Variants[1] = Variant{Code: 1, Fields: []string{"temp", "speed2"}}
		if _, err := NewTranslator(layoutA(), renamed); err == nil {
			t.Fatal("field name set mismatch must error")
		}
		extraCodeA := layoutA()
		extraCodeA.Variants[3] = Variant{Code: 3, Fields: []string{"temp", "speed"}}
		extraCodeB := layoutB()
		extraCodeB.Variants[3] = Variant{Code: 3, Fields: []string{"temp", "speed"}}
		// Same code set but different membership than the peer layout.
		if _, err := NewTranslator(extraCodeA, layoutB()); err == nil {
			t.Fatal("variant membership mismatch must error")
		}
		if _, err := NewTranslator(layoutA(), extraCodeB); err == nil {
			t.Fatal("variant code set mismatch must error")
		}
	})

	t.Run("FieldBitPositions validation", func(t *testing.T) {
		if _, err := FieldBitPositions(nil, "x"); err == nil {
			t.Fatal("nil layout must error")
		}
		if _, err := FieldBitPositions(layoutA(), "nope"); err == nil {
			t.Fatal("unknown field must error")
		}
	})

	t.Run("64-bit signed field round trip", func(t *testing.T) {
		la := &Layout{
			Name: "w64a", FrameBytes: 10, Numbering: BitNumberingLSB0, Endian: ByteOrderLittle,
			Discriminant: Field{Name: "mode", StartBit: 0, Width: 2},
			Fields: map[string]Field{
				"big": {Name: "big", StartBit: 8, Width: 64, Signed: true},
			},
			Variants: map[uint64]Variant{1: {Code: 1, Fields: []string{"big"}}},
		}
		lb := &Layout{
			Name: "w64b", FrameBytes: 10, Numbering: BitNumberingMSB0, Endian: ByteOrderBig,
			Discriminant: Field{Name: "mode", StartBit: 0, Width: 2},
			Fields: map[string]Field{
				"big": {Name: "big", StartBit: 8, Width: 64, Signed: true},
			},
			Variants: map[uint64]Variant{1: {Code: 1, Fields: []string{"big"}}},
		}
		tr, err := NewTranslator(la, lb)
		if err != nil {
			t.Fatalf("NewTranslator: %v", err)
		}
		for _, v := range []int64{-9223372036854775808, -1, 0, 1, 9223372036854775807} {
			in := make([]byte, 10)
			oraclePack(la, la.Discriminant, 1, in)
			oraclePack(la, la.Fields["big"], v, in)
			out, _, err := tr.AToB(in, make([]byte, 10))
			if err != nil {
				t.Fatalf("v=%d forward: %v", v, err)
			}
			if got := oracleUnpack(lb, lb.Fields["big"], out); got != v {
				t.Fatalf("v=%d decoded %d", v, got)
			}
			back, _, err := tr.BToA(out, make([]byte, 10))
			if err != nil {
				t.Fatalf("v=%d backward: %v", v, err)
			}
			if !bytes.Equal(back, in) {
				t.Fatalf("v=%d round trip % X != % X", v, back, in)
			}
		}
		// Unsigned 64-bit maximum fits; an unsigned field rejects negatives.
		lu := &Layout{
			Name: "w64u", FrameBytes: 10, Numbering: BitNumberingLSB0, Endian: ByteOrderLittle,
			Discriminant: Field{Name: "mode", StartBit: 0, Width: 2},
			Fields:       map[string]Field{"big": {Name: "big", StartBit: 8, Width: 64}},
			Variants:     map[uint64]Variant{1: {Code: 1, Fields: []string{"big"}}},
		}
		// An unsigned field must reject negative values regardless of width.
		if validValue(lu.Fields["big"], -1) {
			t.Fatal("unsigned 64-bit must reject -1")
		}
		// Non-negative int64 values all fit a 64-bit unsigned field.
		if !validValue(lu.Fields["big"], 0) || !validValue(lu.Fields["big"], 1<<63-1) {
			t.Fatal("non-negative 64-bit values should fit an unsigned field")
		}
	})
}

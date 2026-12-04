package identityclaim_test

import (
	"errors"
	"testing"

	ic "identityclaim"
)

// TestMalformedWireDefenses asserts the reader's defensive validation returns
// ErrMalformed (never a partial claim) for hostile/broken wire bytes. These
// are the only security-adjacent judgments required by the spec: reject
// anything that violates the ICL1 grammar rather than guessing.
func TestMalformedWireDefenses(t *testing.T) {
	validHeader := func() []byte {
		var b []byte
		b = append(b, ic.Magic...)
		b = append(b, ic.Version)
		return b
	}

	t.Run("unknown tag", func(t *testing.T) {
		doc := validHeader()
		doc = append(doc, 0x7F) // unknown value tag
		d := ic.NewDecoder(ic.Expectations{})
		err := d.Feed(doc)
		if !errors.Is(err, ic.ErrMalformed) {
			t.Fatalf("unknown tag Feed err = %v, want ErrMalformed", err)
		}
		if claim, err := d.Finish(); !errors.Is(err, ic.ErrMalformed) || claim != nil {
			t.Fatalf("Finish after malformed: claim=%v err=%v", claim, err)
		}
	})

	t.Run("unknown integer kind", func(t *testing.T) {
		doc := validHeader()
		// root map(1): key "k"; value TagInt with kind 0x09 (undefined)
		doc = append(doc, ic.TagMap, 0x01)
		doc = append(doc, ic.TagText, ic.FlagLastChunk, 0x01, 'k')
		doc = append(doc, ic.TagInt, 0x09)
		d := ic.NewDecoder(ic.Expectations{})
		if err := d.Feed(doc); !errors.Is(err, ic.ErrMalformed) {
			t.Fatalf("unknown int kind err = %v", err)
		}
	})

	t.Run("invalid UTF-8 in text", func(t *testing.T) {
		doc := validHeader()
		doc = append(doc, ic.TagMap, 0x01)
		doc = append(doc, ic.TagText, ic.FlagLastChunk, 0x01, 'k')
		// text value: one final frame declaring 2 payload bytes 0xFF 0xFE
		doc = append(doc, ic.TagText, ic.FlagLastChunk, 0x02, 0xFF, 0xFE)
		d := ic.NewDecoder(ic.Expectations{})
		if err := d.Feed(doc); !errors.Is(err, ic.ErrMalformed) {
			t.Fatalf("invalid utf8 err = %v, want ErrMalformed", err)
		}
	})

	t.Run("reserved chunk flags", func(t *testing.T) {
		doc := validHeader()
		doc = append(doc, ic.TagMap, 0x01)
		doc = append(doc, ic.TagText, ic.FlagLastChunk, 0x01, 'k')
		// bytes value frame with flags 0x02 (reserved bit)
		doc = append(doc, ic.TagBytes, 0x02, 0x01, 'a')
		d := ic.NewDecoder(ic.Expectations{})
		if err := d.Feed(doc); !errors.Is(err, ic.ErrMalformed) {
			t.Fatalf("reserved flags err = %v", err)
		}
	})

	t.Run("non-minimal uvarint length", func(t *testing.T) {
		doc := validHeader()
		doc = append(doc, ic.TagMap, 0x01)
		doc = append(doc, ic.TagText, ic.FlagLastChunk, 0x01, 'k')
		// bytes value: flags=LAST, length encoded non-minimally as 80 00 (=0)
		doc = append(doc, ic.TagBytes, ic.FlagLastChunk, 0x80, 0x00)
		d := ic.NewDecoder(ic.Expectations{})
		if err := d.Feed(doc); !errors.Is(err, ic.ErrMalformed) {
			t.Fatalf("non-minimal uvarint err = %v", err)
		}
	})

	t.Run("root is not a map", func(t *testing.T) {
		doc := validHeader()
		// root is a text value "hi" instead of a map
		doc = append(doc, ic.TagText, ic.FlagLastChunk, 0x02, 'h', 'i')
		d := ic.NewDecoder(ic.Expectations{})
		if err := d.Feed(doc); err != nil {
			t.Fatalf("complete non-map root should parse without Feed error: %v", err)
		}
		claim, err := d.Finish()
		if !errors.Is(err, ic.ErrRootNotMap) || claim != nil {
			t.Fatalf("Finish root-not-map: claim=%v err=%v", claim, err)
		}
	})
}

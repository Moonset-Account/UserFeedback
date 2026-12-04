package identityclaim_test

import (
	"crypto/sha256"
	"fmt"

	ic "identityclaim"
)

// Example shows the end-to-end registration-desk flow: build (or receive) an
// ICL1 claim, supply the issuer-approved digests, feed bytes in arbitrary
// chunks (here one byte at a time), finish, and read verified attributes with
// their original-stream positions.
func Example() {
	root := ic.NewMap(
		ic.Entry(ic.TextKey("sub"), ic.NewText("device-42")),
		ic.Entry(ic.TextKey("age"), ic.NewUint(ic.Uint8, 9)),
	)
	original := ic.Encode(root, ic.WithChunkSize(2))

	origSum := sha256.Sum256(original)
	canonical, _ := ic.CanonicalBytes(root)
	canonSum := sha256.Sum256(canonical)

	dec := ic.NewDecoder(ic.Expectations{
		OriginalSHA256:  origSum[:],
		CanonicalSHA256: canonSum[:],
	})
	// Any chunk boundaries are valid; a Feed boundary may fall inside a
	// nested map or a multi-byte UTF-8 character.
	for _, b := range original {
		if err := dec.Feed([]byte{b}); err != nil {
			panic(err)
		}
	}
	claim, err := dec.Finish()
	if err != nil {
		panic(err)
	}

	fmt.Println(claim.Status)
	sub, _ := claim.Attr("sub")
	name, _ := sub.StringValue()
	age, _ := claim.Attr("age")
	years, _ := age.Int64Value()
	fmt.Println(name)
	fmt.Println(years)
	fmt.Println(len(claim.Attributes))
	fmt.Println(sub.Span.Start, sub.Span.End)

	// Output:
	// verified
	// device-42
	// 9
	// 2
	// 7 35
}

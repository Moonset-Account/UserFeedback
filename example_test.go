package consentring_test

import (
	"fmt"

	"consentring"
)

// ExampleCache_Save walks the complete flow: capture blocks tagged with the
// consent version in effect, record a channel/interval-scoped withdrawal,
// and save a share clip. Revoked positions become zero silence and markers
// describe each contiguous segment while the output keeps the requested
// sample count.
func ExampleCache_Save() {
	guard := consentring.NewConsentGuard()
	guard.RegisterVersion("consent-v1", "share")
	guard.SetPurposeActive("share", true)

	cache, err := consentring.NewCache(16, guard)
	if err != nil {
		fmt.Println("unexpected error:", err)
		return
	}

	if err := cache.Write(consentring.Block{
		Instance: "boot-1",
		Channel:  "mic",
		StartSeq: 0,
		Samples:  []int16{100, 101, 102, 103},
		Consent:  "consent-v1",
	}); err != nil {
		fmt.Println("unexpected write error:", err)
		return
	}

	// Withdraw consent for sequences [2, 4) of this instance.
	guard.Revoke(consentring.Revocation{
		ID:       "user-withdraw-1",
		Instance: "boot-1",
		Channel:  "mic",
		Range:    &consentring.SeqRange{Start: 2, End: 4},
	})

	clip, err := cache.Save(consentring.SaveRequest{
		Instance: "boot-1",
		Channel:  "mic",
		StartSeq: 0,
		Length:   4,
		Purpose:  "share",
	})
	if err != nil {
		fmt.Println("unexpected save error:", err)
		return
	}

	fmt.Println(clip.Samples)
	for _, m := range clip.Markers {
		fmt.Printf("%d:%d %s\n", m.Offset, m.Length, m.Reason)
	}
	// Output:
	// [100 101 0 0]
	// 0:2 allowed
	// 2:2 revoked
}

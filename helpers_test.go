package channelbinding

import (
	"fmt"
	"testing"
)

// patternBytes returns a deterministic synthetic byte pattern of length n.
// Seed and position are mixed so different seeds yield distinct nonces/data.
func patternBytes(seed byte, n int) []byte {
	b := make([]byte, n)
	for i := range b {
		b[i] = seed ^ byte(i*31+7) ^ byte((i>>3)&0x7f)
	}
	return b
}

var (
	testInitNonce = patternBytes(0x11, 32)
	testRespNonce = patternBytes(0x22, 32)
)

func testSelection() Selection {
	return Selection{Choices: []Choice{
		{Key: "version", Value: "local-channel-1"},
		{Key: "cipher", Value: "SYNTH-AEAD-256"},
		{Key: "hash", Value: "SHA-256"},
	}}
}

// testExtensions returns two logical extensions whose acknowledgment order is
// ext.flow-control then ext.ack-window. Their payloads are deterministic.
func testExtensions() []Extension {
	return []Extension{
		{ID: "ext.flow-control", Version: 1, Data: patternBytes(0xA1, 40)},
		{ID: "ext.ack-window", Version: 2, Data: patternBytes(0xB2, 25)},
	}
}

func mustNewContext(t *testing.T, gen uint64, exts []Extension) *Context {
	t.Helper()
	c, err := NewContext(gen, []Party{
		{Role: RoleInitiator, Nonce: testInitNonce},
		{Role: RoleResponder, Nonce: testRespNonce},
	}, testSelection(), exts)
	if err != nil {
		t.Fatalf("NewContext failed: %v", err)
	}
	return c
}

func mustBind(t *testing.T, c *Context) Digest {
	t.Helper()
	d, err := Bind(c)
	if err != nil {
		t.Fatalf("Bind failed: %v", err)
	}
	return d
}

func mustStartLogin(t *testing.T, ch *Channel, id string) *Login {
	t.Helper()
	l, err := ch.StartLogin(id)
	if err != nil {
		t.Fatalf("StartLogin(%q) failed: %v", id, err)
	}
	return l
}

// commitRenegotiation drives a candidate through proposal + both role
// confirmations and fails the test if the commit does not happen.
func commitRenegotiation(t *testing.T, ch *Channel, candidate *Context) uint64 {
	t.Helper()
	p, err := ch.ProposeRenegotiation(candidate, RoleInitiator)
	if err != nil {
		t.Fatalf("ProposeRenegotiation failed: %v", err)
	}
	committed, err := ch.ConfirmRenegotiation(p.ID, RoleInitiator)
	if err != nil {
		t.Fatalf("confirm initiator failed: %v", err)
	}
	if committed {
		t.Fatalf("renegotiation committed after only one confirmation")
	}
	committed, err = ch.ConfirmRenegotiation(p.ID, RoleResponder)
	if err != nil {
		t.Fatalf("confirm responder failed: %v", err)
	}
	if !committed {
		t.Fatalf("renegotiation did not commit after both confirmations")
	}
	return candidate.Generation
}

func cloneEvents(events []Event) []Event {
	out := make([]Event, len(events))
	for i, e := range events {
		e.Nonce = cloneBytes(e.Nonce)
		e.Fragment.Data = cloneBytes(e.Fragment.Data)
		out[i] = e
	}
	return out
}

func recordIndexByID(t *testing.T, tr *Transcript, id uint64) int {
	t.Helper()
	for i := range tr.Records {
		if tr.Records[i].ID == id {
			return i
		}
	}
	t.Fatalf("event id %d not found in transcript", id)
	return -1
}

func contextWithGeneration(gen uint64) *Context {
	// A fresh, independently normalized context for renegotiation candidates.
	c, err := NewContext(gen, []Party{
		{Role: RoleInitiator, Nonce: patternBytes(byte(0x30+gen), 32)},
		{Role: RoleResponder, Nonce: patternBytes(byte(0x40+gen), 32)},
	}, testSelection(), testExtensions())
	if err != nil {
		panic(fmt.Sprintf("contextWithGeneration(%d): %v", gen, err))
	}
	return c
}

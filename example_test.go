package secretlink_test

import (
	"bytes"
	"crypto/hmac"
	"crypto/sha256"
	"fmt"

	"secretlink"
)

// ExampleReceiver_Receive shows the complete happy path: inject a synthetic
// whole-message verifier, subscribe, deliver the two XOR shares on the two
// routes, and observe the reconstructed message published once.
func ExampleReceiver_Receive() {
	key := []byte("example-trusted-key")
	verifier := func(message, auth []byte) bool {
		h := hmac.New(sha256.New, key)
		h.Write(message)
		return hmac.Equal(h.Sum(nil), auth)
	}

	r := secretlink.New(secretlink.WithMessageVerifier(verifier))
	r.Subscribe(func(m secretlink.Message) {
		fmt.Printf("published stream=%s seq=%d batch=%s data=%s\n",
			m.StreamID, m.Seq, m.BatchID, m.Data)
	})

	// Fixed-length 16-byte message and a fixed synthetic mask.
	message := []byte("0123456789abcdef")
	mask := bytes.Repeat([]byte{0x5A}, len(message))
	shareA := append([]byte(nil), mask...)
	shareB := make([]byte, len(message))
	for i := range message {
		shareB[i] = message[i] ^ mask[i]
	}

	mac := func(msg []byte) []byte {
		h := hmac.New(sha256.New, key)
		h.Write(msg)
		return h.Sum(nil)
	}
	auth := mac(message)

	_, _ = r.Receive(secretlink.Delivery{
		StreamID: "demo", Seq: 1, BatchID: "batch-1",
		Position: secretlink.PositionRouteA, Data: shareA, Auth: auth,
	})
	receipt, _ := r.Receive(secretlink.Delivery{
		StreamID: "demo", Seq: 1, BatchID: "batch-1",
		Position: secretlink.PositionRouteB, Data: shareB, Auth: auth,
	})
	fmt.Printf("receipt status: %s\n", receipt.Status)

	// Output:
	// published stream=demo seq=1 batch=batch-1 data=0123456789abcdef
	// receipt status: published
}

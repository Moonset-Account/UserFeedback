// Package msgrecv assembles fully authenticated message fragments received on a
// dedicated (private-line) application channel.
//
// The transport guarantees only that each *fragment* is independently
// authenticated. The application layer accepts a message only when the entire
// byte range has been received, every fragment is authenticated, and the
// assembled length matches the separately authenticated total length. This
// package is the receiver/reassembly state machine that enforces those rules.
//
// Core rules (all enforced here, tested in receiver_test.go):
//
//   - A message is identified by (ConnectionGeneration, MessageID). The same
//     MessageID on two different generations is two unrelated messages; state,
//     conflict, and quarantine never cross between generations.
//   - Fragments carry an offset and a byte range. Overlapping duplicate
//     fragments are merged only when their bytes are identical; any byte that
//     conflicts with already-received data quarantines the *whole message*.
//     A quarantined message is never delivered, and stays quarantined even if
//     later fragments would otherwise complete or "repair" it.
//   - Fragments may arrive before, between, or after the authenticated total
//     length. A fragment whose range exceeds a known total quarantines the
//     message; one that arrives before the total is buffered and re-checked
//     when the total appears.
//   - Delivery requires the covered byte count to equal the authenticated
//     total length exactly. Total length 0 is a valid, immediately-complete
//     message (delivered with no fragments).
//   - When the buffer quota is tight the receiver may evict an *unconfirmed*
//     (not yet delivered) message to make room. A stale confirmation for an
//     evicted message must not resurrect it: the message stays evicted, its
//     data is not restored, and if fragments later arrive they start a fresh
//     reassembly that still must meet all delivery rules. Confirmations are a
//     ledger only: they never allocate buffer, create a message, or complete
//     one.
//   - After a successful delivery the message's buffer is released, an
//     acknowledgement is recorded, and further fragments for the same key are
//     ignored (they cannot alter a delivered message).
package msgrecv

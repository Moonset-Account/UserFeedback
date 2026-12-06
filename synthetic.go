// SyntheticKeyModule is a deterministic, offline KeyModule for tests and
// local demonstrations. It is NOT real cryptography and must never protect
// production data.
//
// Wrapping XORs the data key with a SHA-256-derived keystream and appends an
// authentication tag over (master, data key id, body). Unwrapping fails when
// the master is unknown, the tag does not match, or the envelope is corrupted.
// Tests can inject corruption per envelope to exercise the state machine's
// damaged-envelope handling.
package envelope

import (
	"bytes"
	"crypto/sha256"
	"encoding/binary"
	"fmt"
	"sync"
)

// SyntheticKeyModule implements KeyModule deterministically and in memory.
type SyntheticKeyModule struct {
	mu       sync.Mutex
	masters  map[MasterKeyID][]byte
	seq      uint64
	corrupt  map[EnvelopeID]bool
	failWrap bool
}

// NewSyntheticKeyModule returns a module holding no master keys.
func NewSyntheticKeyModule() *SyntheticKeyModule {
	return &SyntheticKeyModule{
		masters: make(map[MasterKeyID][]byte),
		corrupt: make(map[EnvelopeID]bool),
	}
}

// AddMaster registers a master key with the given material. Calling it again
// overwrites the material, which lets tests simulate master rotation.
func (k *SyntheticKeyModule) AddMaster(id MasterKeyID, material []byte) {
	k.mu.Lock()
	defer k.mu.Unlock()
	k.masters[id] = append([]byte(nil), material...)
}

// RemoveMaster makes the master unavailable, so TryUnwrap fails for every
// envelope bound to it.
func (k *SyntheticKeyModule) RemoveMaster(id MasterKeyID) {
	k.mu.Lock()
	defer k.mu.Unlock()
	delete(k.masters, id)
}

// CorruptEnvelope marks an envelope as damaged: TryUnwrap will fail for it
// even though the key material exists.
func (k *SyntheticKeyModule) CorruptEnvelope(id EnvelopeID) {
	k.mu.Lock()
	defer k.mu.Unlock()
	k.corrupt[id] = true
}

// ClearCorruption reverses CorruptEnvelope.
func (k *SyntheticKeyModule) ClearCorruption(id EnvelopeID) {
	k.mu.Lock()
	defer k.mu.Unlock()
	delete(k.corrupt, id)
}

// FailNextWrap makes the next Wrap call return an error, to exercise a
// mid-trial failure.
func (k *SyntheticKeyModule) FailNextWrap() {
	k.mu.Lock()
	defer k.mu.Unlock()
	k.failWrap = true
}

// Wrap implements KeyModule.
func (k *SyntheticKeyModule) Wrap(master MasterKeyID, dataKey DataKeyID, key []byte) (Envelope, error) {
	k.mu.Lock()
	defer k.mu.Unlock()
	if k.failWrap {
		k.failWrap = false
		return Envelope{}, fmt.Errorf("synthetic: wrap failure injected")
	}
	mk, ok := k.masters[master]
	if !ok {
		return Envelope{}, fmt.Errorf("synthetic: unknown master %q", master)
	}
	body := xor(key, keystream(mk, master, len(key)))
	body = append(body, tag(mk, master, dataKey, body)...)
	k.seq++
	return Envelope{
		ID:          EnvelopeID(fmt.Sprintf("env-%d", k.seq)),
		MasterKeyID: master,
		DataKeyID:   dataKey,
		Wrapped:     body,
	}, nil
}

// TryUnwrap implements KeyModule.
func (k *SyntheticKeyModule) TryUnwrap(env Envelope) ([]byte, error) {
	k.mu.Lock()
	defer k.mu.Unlock()
	if k.corrupt[env.ID] {
		return nil, fmt.Errorf("%w: envelope %q marked corrupt", ErrCorruptedEnvelope, env.ID)
	}
	mk, ok := k.masters[env.MasterKeyID]
	if !ok {
		return nil, fmt.Errorf("synthetic: unknown master %q", env.MasterKeyID)
	}
	if len(env.Wrapped) < sha256.Size {
		return nil, fmt.Errorf("%w: envelope %q too short", ErrCorruptedEnvelope, env.ID)
	}
	body := env.Wrapped[:len(env.Wrapped)-sha256.Size]
	wantTag := env.Wrapped[len(env.Wrapped)-sha256.Size:]
	if !bytes.Equal(tag(mk, env.MasterKeyID, env.DataKeyID, body), wantTag) {
		return nil, fmt.Errorf("%w: envelope %q failed authentication", ErrCorruptedEnvelope, env.ID)
	}
	return xor(body, keystream(mk, env.MasterKeyID, len(body))), nil
}

// keystream derives a len(body)-byte pad from the master material and master
// ID. It is an LFG-free, purely deterministic expansion; adequate for tests
// only.
func keystream(mk []byte, master MasterKeyID, n int) []byte {
	var out bytes.Buffer
	for ctr := uint64(0); out.Len() < n; ctr++ {
		var b [8]byte
		binary.BigEndian.PutUint64(b[:], ctr)
		h := sha256.New()
		h.Write(mk)
		h.Write([]byte(master))
		h.Write(b[:])
		out.Write(h.Sum(nil))
	}
	return out.Bytes()[:n]
}

func xor(a, b []byte) []byte {
	out := make([]byte, len(a))
	for i := range a {
		out[i] = a[i] ^ b[i]
	}
	return out
}

func tag(mk []byte, master MasterKeyID, dataKey DataKeyID, body []byte) []byte {
	h := sha256.New()
	h.Write([]byte("tag\x00"))
	h.Write(mk)
	h.Write([]byte{0})
	h.Write([]byte(master))
	h.Write([]byte{0})
	h.Write([]byte(dataKey))
	h.Write([]byte{0})
	h.Write(body)
	return h.Sum(nil)
}

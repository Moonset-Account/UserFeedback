package channelbinding

import (
	"errors"
	"fmt"
	"sync"
	"sync/atomic"
	"testing"
)

func newTestChannel(t *testing.T, role Role, gen uint64) *Channel {
	t.Helper()
	c, err := NewChannel(role, contextWithGeneration(gen))
	if err != nil {
		t.Fatalf("NewChannel: %v", err)
	}
	return c
}

func TestChannel_OpenAndBinding(t *testing.T) {
	ctx := contextWithGeneration(1)
	ch, err := NewChannel(RoleInitiator, ctx)
	if err != nil {
		t.Fatal(err)
	}
	if ch.SelfRole() != RoleInitiator {
		t.Fatalf("self role = %s", ch.SelfRole())
	}
	if ch.CurrentGeneration() != 1 {
		t.Fatalf("current gen = %d", ch.CurrentGeneration())
	}
	got, err := ch.Binding()
	if err != nil {
		t.Fatal(err)
	}
	want := mustBind(t, ctx)
	if got != want {
		t.Fatal("channel binding differs from context binding")
	}

	if _, err := NewChannel(Role(42), ctx); !errors.Is(err, ErrInvalidRole) {
		t.Fatalf("bad role err = %v", err)
	}
	if _, err := NewChannel(RoleInitiator, nil); !errors.Is(err, ErrInvalidChannel) {
		t.Fatalf("nil context err = %v", err)
	}
}

func TestChannel_RenegotiationBoundUntilBothConfirm(t *testing.T) {
	ch := newTestChannel(t, RoleInitiator, 1)
	b1 := mustBind(t, ch.CurrentContext())

	cand2 := contextWithGeneration(2)
	p, err := ch.ProposeRenegotiation(cand2, RoleInitiator)
	if err != nil {
		t.Fatalf("propose: %v", err)
	}
	if p.ID != 1 || p.Proposer != RoleInitiator || len(p.ConfirmedBy) != 0 {
		t.Fatalf("unexpected pending proposal: %+v", p)
	}

	// The proposal must not replace the bound context before confirmation.
	if ch.CurrentGeneration() != 1 {
		t.Fatal("current generation changed while proposal pending")
	}
	if cur := mustBind(t, ch.CurrentContext()); cur != b1 {
		t.Fatal("committed binding changed while proposal pending")
	}
	if !ch.HasPending() || ch.PendingProposal().Candidate.Generation != 2 {
		t.Fatal("pending candidate not observable")
	}

	// First confirmation (initiator): still bound to generation 1.
	committed, err := ch.ConfirmRenegotiation(p.ID, RoleInitiator)
	if err != nil || committed {
		t.Fatalf("first confirm: committed=%v err=%v", committed, err)
	}
	if ch.CurrentGeneration() != 1 {
		t.Fatal("generation advanced after one confirmation")
	}

	// Duplicate confirmation by the same role is idempotent.
	committed, err = ch.ConfirmRenegotiation(p.ID, RoleInitiator)
	if err != nil || committed {
		t.Fatalf("duplicate confirm: committed=%v err=%v", committed, err)
	}

	// Confirmation by the responder completes the joint agreement.
	committed, err = ch.ConfirmRenegotiation(p.ID, RoleResponder)
	if err != nil || !committed {
		t.Fatalf("second confirm: committed=%v err=%v", committed, err)
	}
	if ch.CurrentGeneration() != 2 {
		t.Fatalf("current gen = %d, want 2", ch.CurrentGeneration())
	}
	if ch.HasPending() {
		t.Fatal("pending slot not cleared after commit")
	}
	b2, err := ch.Binding()
	if err != nil {
		t.Fatal(err)
	}
	if b2 == b1 {
		t.Fatal("binding did not change after committed renegotiation")
	}
	if ch.GenerationStatus(1) != GenerationRetired {
		t.Fatalf("gen1 status = %s, want retired", ch.GenerationStatus(1))
	}
	if ch.GenerationStatus(2) != GenerationCurrent {
		t.Fatalf("gen2 status = %s, want current", ch.GenerationStatus(2))
	}
	if ch.GenerationStatus(99) != GenerationUnknown {
		t.Fatalf("gen99 status = %s, want unknown", ch.GenerationStatus(99))
	}

	// The retired generation remains recomputable from history.
	oldDigest, err := ch.BindingForGeneration(1)
	if err != nil {
		t.Fatalf("BindingForGeneration(1): %v", err)
	}
	if oldDigest != b1 {
		t.Fatal("retired generation binding changed")
	}

	// Confirming a consumed proposal id is an error.
	if _, err := ch.ConfirmRenegotiation(p.ID, RoleInitiator); !errors.Is(err, ErrNoPendingProposal) {
		t.Fatalf("confirm old proposal err = %v", err)
	}
}

func TestChannel_ConfirmationOrderInterleaving(t *testing.T) {
	ch := newTestChannel(t, RoleResponder, 1)
	cand := contextWithGeneration(2)
	p, err := ch.ProposeRenegotiation(cand, RoleResponder)
	if err != nil {
		t.Fatal(err)
	}
	// Peer confirms first, then the proposer side.
	committed, err := ch.ConfirmRenegotiation(p.ID, RoleInitiator)
	if err != nil || committed {
		t.Fatalf("responder-first confirm: committed=%v err=%v", committed, err)
	}
	committed, err = ch.ConfirmRenegotiation(p.ID, RoleResponder)
	if err != nil || !committed {
		t.Fatalf("second confirm: committed=%v err=%v", committed, err)
	}
	if ch.CurrentGeneration() != 2 {
		t.Fatal("commit failed under reversed confirmation order")
	}
}

func TestChannel_AbortDiscardsCandidate(t *testing.T) {
	ch := newTestChannel(t, RoleInitiator, 1)
	before := mustBind(t, ch.CurrentContext())

	cand := contextWithGeneration(2)
	p, err := ch.ProposeRenegotiation(cand, RoleInitiator)
	if err != nil {
		t.Fatal(err)
	}
	// One side confirms, then the negotiation fails and the candidate is dropped.
	if _, err := ch.ConfirmRenegotiation(p.ID, RoleResponder); err != nil {
		t.Fatal(err)
	}

	discarded, err := ch.AbortRenegotiation(p.ID)
	if err != nil {
		t.Fatalf("abort: %v", err)
	}
	if discarded.Generation != 2 {
		t.Fatalf("discarded candidate gen = %d", discarded.Generation)
	}
	if ch.CurrentGeneration() != 1 {
		t.Fatal("abort changed current generation")
	}
	if after := mustBind(t, ch.CurrentContext()); after != before {
		t.Fatal("abort changed committed binding")
	}
	if ch.HasPending() {
		t.Fatal("pending candidate survived abort")
	}
	if _, err := ch.AbortRenegotiation(p.ID); !errors.Is(err, ErrNoPendingProposal) {
		t.Fatalf("double abort err = %v", err)
	}

	// The aborted generation number can be proposed again and committed.
	p2, err := ch.ProposeRenegotiation(contextWithGeneration(2), RoleInitiator)
	if err != nil {
		t.Fatalf("re-propose aborted generation: %v", err)
	}
	if err := commitBoth(t, ch, p2.ID); err != nil {
		t.Fatal(err)
	}
	if ch.CurrentGeneration() != 2 {
		t.Fatal("reused aborted generation did not commit")
	}
}

func commitBoth(t *testing.T, ch *Channel, id uint64) error {
	t.Helper()
	if _, err := ch.ConfirmRenegotiation(id, RoleInitiator); err != nil {
		return err
	}
	committed, err := ch.ConfirmRenegotiation(id, RoleResponder)
	if err != nil {
		return err
	}
	if !committed {
		return fmt.Errorf("proposal %d did not commit", id)
	}
	return nil
}

func TestChannel_ProposalGuards(t *testing.T) {
	ch := newTestChannel(t, RoleInitiator, 1)

	// Generation must advance.
	if _, err := ch.ProposeRenegotiation(contextWithGeneration(1), RoleInitiator); !errors.Is(err, ErrGenerationNotAdvancing) {
		t.Fatalf("same generation err = %v", err)
	}
	badGeneration := &Context{
		Generation: 0,
		Parties: []Party{
			{Role: RoleInitiator, Nonce: testInitNonce},
			{Role: RoleResponder, Nonce: testRespNonce},
		},
		Selection: testSelection(),
	}
	if _, err := ch.ProposeRenegotiation(badGeneration, RoleInitiator); err == nil {
		t.Fatal("generation 0 candidate should be rejected")
	}
	if _, err := ch.ProposeRenegotiation(contextWithGeneration(2), Role(7)); !errors.Is(err, ErrInvalidRole) {
		t.Fatalf("bad proposer role err = %v", err)
	}

	p, err := ch.ProposeRenegotiation(contextWithGeneration(2), RoleInitiator)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := ch.ProposeRenegotiation(contextWithGeneration(3), RoleInitiator); !errors.Is(err, ErrPendingExists) {
		t.Fatalf("second pending proposal err = %v", err)
	}
	if _, err := ch.ConfirmRenegotiation(999, RoleInitiator); !errors.Is(err, ErrNoPendingProposal) {
		t.Fatalf("unknown proposal confirm err = %v", err)
	}
	if _, err := ch.AbortRenegotiation(999); !errors.Is(err, ErrNoPendingProposal) {
		t.Fatalf("unknown proposal abort err = %v", err)
	}
	_ = p
}

func TestChannel_CandidateMutationDoesNotAffectChannel(t *testing.T) {
	ch := newTestChannel(t, RoleInitiator, 1)
	cand := contextWithGeneration(2)
	p, err := ch.ProposeRenegotiation(cand, RoleInitiator)
	if err != nil {
		t.Fatal(err)
	}
	// Mutate the caller's original after proposal; the stored candidate is a
	// deep copy and must remain generation 2 with intact nonces.
	cand.Generation = 999
	cand.Parties[0].Nonce[0] ^= 0xFF
	got := ch.PendingProposal()
	if got.Candidate.Generation != 2 {
		t.Fatal("proposal retained alias to caller-mutated context")
	}
	if got.Candidate.Parties[0].Nonce[0] != testPatternByte(0x32, 0) {
		t.Fatalf("proposal candidate nonce was mutated through caller alias: got %#x want %#x",
			got.Candidate.Parties[0].Nonce[0], testPatternByte(0x32, 0))
	}
	if p.ID != got.ID {
		t.Fatal("pending clone id mismatch")
	}
}

// testPatternByte reproduces patternBytes(seed, n)[0] for the
// contextWithGeneration helper's initiator nonce seed 0x30+gen.
func testPatternByte(seed byte, index int) byte {
	return seed ^ byte(index*31+7) ^ byte((index>>3)&0x7f)
}

func TestChannel_MixedLoginPinningInterleaving(t *testing.T) {
	ch := newTestChannel(t, RoleInitiator, 1)
	gen1Digest := mustBind(t, ch.CurrentContext())
	gen2Ctx := contextWithGeneration(2)
	gen2Digest := mustBind(t, gen2Ctx)

	// Five logins start while generation 1 is active.
	old := make([]*Login, 5)
	for i := range old {
		old[i] = mustStartLogin(t, ch, fmt.Sprintf("old-%d", i))
		if old[i].PinnedGeneration() != 1 {
			t.Fatalf("old login pinned %d", old[i].PinnedGeneration())
		}
	}

	// Renegotiation commits generation 2 between start and completion.
	commitRenegotiation(t, ch, gen2Ctx)

	// Five more logins start after the commit and pin generation 2.
	fresh := make([]*Login, 5)
	for i := range fresh {
		fresh[i] = mustStartLogin(t, ch, fmt.Sprintf("fresh-%d", i))
		if fresh[i].PinnedGeneration() != 2 {
			t.Fatalf("fresh login pinned %d", fresh[i].PinnedGeneration())
		}
	}

	results := make([]LoginResult, 10)
	var wg sync.WaitGroup
	for i, l := range append(append([]*Login{}, old...), fresh...) {
		wg.Add(1)
		go func(i int, l *Login) {
			defer wg.Done()
			res, err := l.Complete()
			if err != nil {
				t.Errorf("login %s complete: %v", l.ID(), err)
				return
			}
			results[i] = res
		}(i, l)
	}
	wg.Wait()

	for i := 0; i < 5; i++ {
		r := results[i]
		if !r.Rebound || r.PinnedGeneration != 1 || r.BoundGeneration != 2 {
			t.Fatalf("old login %d result wrong: %+v", i, r)
		}
		if r.Binding != gen2Digest || r.PinnedBinding != gen1Digest {
			t.Fatalf("old login %d digests wrong", i)
		}
		ok, err := r.VerifyAgainst(ch)
		if err != nil || !ok {
			t.Fatalf("old login %d VerifyAgainst: ok=%v err=%v", i, ok, err)
		}
	}
	for i := 5; i < 10; i++ {
		r := results[i]
		if r.Rebound || r.PinnedGeneration != 2 || r.BoundGeneration != 2 {
			t.Fatalf("fresh login %d result wrong: %+v", i-5, r)
		}
		if r.Binding != gen2Digest {
			t.Fatalf("fresh login %d binding mismatch", i-5)
		}
	}
}

func TestChannel_ConcurrentStressWithRenegotiationAndLogins(t *testing.T) {
	ch := newTestChannel(t, RoleInitiator, 1)

	const readers = 16
	const perReader = 25
	var idCounter uint64
	var wg sync.WaitGroup

	for r := 0; r < readers; r++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			for i := 0; i < perReader; i++ {
				id := fmt.Sprintf("stress-login-%d", atomic.AddUint64(&idCounter, 1))
				l, err := ch.StartLogin(id)
				if err != nil {
					t.Errorf("StartLogin: %v", err)
					return
				}
				res, err := l.Complete()
				if err != nil {
					t.Errorf("Complete %s: %v", id, err)
					return
				}
				ok, err := res.VerifyAgainst(ch)
				if err != nil || !ok {
					t.Errorf("result %s failed verification: ok=%v err=%v", id, ok, err)
					return
				}
				// The reported binding must equal the digest of the exact
				// bound generation recorded in the channel history.
				want, err := ch.BindingForGeneration(res.BoundGeneration)
				if err != nil || want != res.Binding {
					t.Errorf("result %s binding invariant broken: %v", id, err)
				}
			}
		}()
	}

	// Writer advances generations 2..12 with full joint confirmation.
	wg.Add(1)
	go func() {
		defer wg.Done()
		for g := uint64(2); g <= 12; g++ {
			p, err := ch.ProposeRenegotiation(contextWithGeneration(g), RoleInitiator)
			if err != nil {
				t.Errorf("propose gen %d: %v", g, err)
				return
			}
			if err := commitBoth(t, ch, p.ID); err != nil {
				t.Errorf("commit gen %d: %v", g, err)
				return
			}
		}
		// Failed negotiations that discard candidates do not advance current.
		for a := uint64(0); a < 5; a++ {
			gen := uint64(100 + a)
			p, err := ch.ProposeRenegotiation(contextWithGeneration(gen), RoleResponder)
			if err != nil {
				t.Errorf("abort-cycle propose %d: %v", gen, err)
				return
			}
			if _, err := ch.AbortRenegotiation(p.ID); err != nil {
				t.Errorf("abort %d: %v", gen, err)
				return
			}
		}
	}()

	wg.Wait()

	if ch.CurrentGeneration() != 12 {
		t.Fatalf("final current gen = %d, want 12", ch.CurrentGeneration())
	}
	if ch.HasPending() {
		t.Fatal("stress left a pending proposal")
	}
	if ch.GenerationRetired(1) != true || ch.GenerationRetired(12) != false {
		t.Fatal("retirement flags wrong after stress")
	}
}

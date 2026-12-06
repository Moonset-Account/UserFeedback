package channelbinding

import (
	"errors"
	"fmt"
	"sync"
	"testing"
)

func TestLogin_EmptyIDRejected(t *testing.T) {
	ch := newTestChannel(t, RoleInitiator, 1)
	if _, err := ch.StartLogin(""); err == nil {
		t.Fatal("empty login id should be rejected")
	}
}

func TestLogin_PinsGenerationAndRebindsOnRetirement(t *testing.T) {
	ch := newTestChannel(t, RoleInitiator, 1)
	gen1 := mustBind(t, ch.CurrentContext())

	l1 := mustStartLogin(t, ch, "login-pin-1")
	if l1.PinnedGeneration() != 1 {
		t.Fatalf("pinned gen = %d", l1.PinnedGeneration())
	}

	commitRenegotiation(t, ch, contextWithGeneration(2))
	gen2 := mustBind(t, ch.CurrentContext())

	// A login started after the commit pins generation 2.
	l2 := mustStartLogin(t, ch, "login-pin-2")
	if l2.PinnedGeneration() != 2 {
		t.Fatalf("fresh login pinned %d", l2.PinnedGeneration())
	}

	r1, err := l1.Complete()
	if err != nil {
		t.Fatalf("complete old login: %v", err)
	}
	if !r1.Rebound {
		t.Fatal("login pinned to retired generation was not rebound")
	}
	if r1.PinnedGeneration != 1 || r1.BoundGeneration != 2 {
		t.Fatalf("rebind generations wrong: %+v", r1)
	}
	if r1.PinnedBinding != gen1 {
		t.Fatal("pinned binding evidence does not match generation 1")
	}
	if r1.Binding != gen2 {
		t.Fatal("rebound binding does not match current generation 2")
	}
	if ok, err := r1.VerifyAgainst(ch); err != nil || !ok {
		t.Fatalf("VerifyAgainst rebound result: ok=%v err=%v", ok, err)
	}

	r2, err := l2.Complete()
	if err != nil {
		t.Fatalf("complete fresh login: %v", err)
	}
	if r2.Rebound || r2.BoundGeneration != 2 || r2.Binding != gen2 {
		t.Fatalf("fresh login result wrong: %+v", r2)
	}
	if ok, err := r2.VerifyAgainst(ch); err != nil || !ok {
		t.Fatalf("VerifyAgainst fresh result: ok=%v err=%v", ok, err)
	}
}

func TestLogin_RebindSkipsToLatestGenerationAfterMultipleRenegotiations(t *testing.T) {
	ch := newTestChannel(t, RoleInitiator, 1)
	gen1 := mustBind(t, ch.CurrentContext())
	l := mustStartLogin(t, ch, "login-multi")

	commitRenegotiation(t, ch, contextWithGeneration(2))
	commitRenegotiation(t, ch, contextWithGeneration(3))
	gen3 := mustBind(t, ch.CurrentContext())

	r, err := l.Complete()
	if err != nil {
		t.Fatal(err)
	}
	if !r.Rebound || r.PinnedGeneration != 1 || r.BoundGeneration != 3 {
		t.Fatalf("expected rebind 1 -> 3, got %+v", r)
	}
	if r.PinnedBinding != gen1 || r.Binding != gen3 {
		t.Fatal("multi-renegotiation rebind digests wrong")
	}
	if ch.GenerationStatus(2) != GenerationRetired || ch.GenerationStatus(3) != GenerationCurrent {
		t.Fatal("generation lifecycle wrong after two commits")
	}
}

func TestLogin_ConcurrentCompletionsAllRebind(t *testing.T) {
	ch := newTestChannel(t, RoleInitiator, 1)
	gen1 := mustBind(t, ch.CurrentContext())

	const n = 64
	logins := make([]*Login, n)
	for i := range logins {
		logins[i] = mustStartLogin(t, ch, fmt.Sprintf("concurrent-%03d", i))
	}

	commitRenegotiation(t, ch, contextWithGeneration(2))
	gen2 := mustBind(t, ch.CurrentContext())

	results := make([]LoginResult, n)
	errs := make(chan error, n)
	var wg sync.WaitGroup
	for i, l := range logins {
		wg.Add(1)
		go func(i int, l *Login) {
			defer wg.Done()
			r, err := l.Complete()
			if err != nil {
				errs <- err
				return
			}
			results[i] = r
		}(i, l)
	}
	wg.Wait()
	close(errs)
	for err := range errs {
		t.Fatalf("concurrent Complete error: %v", err)
	}

	for i, r := range results {
		if r.LoginID != fmt.Sprintf("concurrent-%03d", i) {
			t.Fatalf("result %d has login id %q", i, r.LoginID)
		}
		if !r.Rebound || r.PinnedGeneration != 1 || r.BoundGeneration != 2 {
			t.Fatalf("login %d not rebound as expected: %+v", i, r)
		}
		if r.PinnedBinding != gen1 || r.Binding != gen2 {
			t.Fatalf("login %d digest mismatch", i)
		}
	}
}

func TestLogin_CompleteAfterAbortStaysPinned(t *testing.T) {
	ch := newTestChannel(t, RoleInitiator, 1)
	gen1 := mustBind(t, ch.CurrentContext())
	l := mustStartLogin(t, ch, "login-abort")

	p, err := ch.ProposeRenegotiation(contextWithGeneration(2), RoleInitiator)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := ch.AbortRenegotiation(p.ID); err != nil {
		t.Fatal(err)
	}

	r, err := l.Complete()
	if err != nil {
		t.Fatal(err)
	}
	if r.Rebound || r.BoundGeneration != 1 || r.Binding != gen1 {
		t.Fatalf("login should remain bound to gen1 after failed renegotiation: %+v", r)
	}
}

func TestLogin_UnknownPinnedGenerationIsError(t *testing.T) {
	// A Login is only constructible through Channel.StartLogin, which always
	// pins a committed generation; exercise the defensive path directly.
	ch := newTestChannel(t, RoleInitiator, 1)
	l := &Login{channel: ch, id: "ghost", generation: 4242}
	if _, err := l.Complete(); !errors.Is(err, ErrUnknownGeneration) {
		t.Fatalf("complete with unknown pinned gen err = %v", err)
	}
}

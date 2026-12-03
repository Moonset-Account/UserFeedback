package localauth_test

import (
	"errors"
	"fmt"
	"sync"
	"testing"

	"example.com/localauthenticator"
)

// recordingSigner records every call and can be forced to fail. It is the
// injected signer the tests observe.
type recordingSigner struct {
	mu      sync.Mutex
	calls   []localauth.SignRequest
	failErr error
	nextSig byte
}

func (s *recordingSigner) Sign(req localauth.SignRequest) (localauth.Signature, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.calls = append(s.calls, req)
	if s.failErr != nil {
		return nil, s.failErr
	}
	s.nextSig++
	return localauth.Signature{0xA5, s.nextSig}, nil
}

func (s *recordingSigner) count() int {
	s.mu.Lock()
	defer s.mu.Unlock()
	return len(s.calls)
}

func (s *recordingSigner) last() (localauth.SignRequest, bool) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if len(s.calls) == 0 {
		return localauth.SignRequest{}, false
	}
	return s.calls[len(s.calls)-1], true
}

func mustRegister(t *testing.T, a *localauth.Authenticator, site string, account string, methods ...localauth.Method) localauth.CredentialID {
	t.Helper()
	id, err := a.Register(localauth.SiteID(site), localauth.AccountID(account), methods...)
	if err != nil {
		t.Fatalf("Register(%q,%q): %v", site, account, err)
	}
	if id == "" {
		t.Fatal("Register returned empty credential id")
	}
	return id
}

func mustStart(t *testing.T, a *localauth.Authenticator, site string) (localauth.DiscoveryID, localauth.DiscoveryPage) {
	t.Helper()
	id, page, err := a.StartDiscovery(localauth.SiteID(site))
	if err != nil {
		t.Fatalf("StartDiscovery(%q): %v", site, err)
	}
	return id, page
}

func mustVerify(t *testing.T, a *localauth.Authenticator, id localauth.DiscoveryID) {
	t.Helper()
	if err := a.VerifyDevice(id); err != nil {
		t.Fatalf("VerifyDevice: %v", err)
	}
}

func collectPages(t *testing.T, a *localauth.Authenticator, id localauth.DiscoveryID, size int) ([]localauth.Candidate, []string) {
	t.Helper()
	var out []localauth.Candidate
	var pages []string
	cursor := localauth.Cursor("")
	for n := 0; ; n++ {
		page, err := a.Discover(id, cursor, size)
		if err != nil {
			t.Fatalf("Discover page %d: %v", n, err)
		}
		if page.Status != localauth.DiscoveryReady {
			t.Fatalf("page %d status = %q, want ready after verify", n, page.Status)
		}
		pages = append(pages, fmt.Sprintf("page%d=%d,next=%v", n, len(page.Candidates), page.NextCursor != ""))
		out = append(out, page.Candidates...)
		if page.NextCursor == "" {
			break
		}
		cursor = page.NextCursor
	}
	return out, pages
}

// -- normal registration / discovery / selection -------------------------

func TestDiscoveryWaitingIsUniformBeforeVerification(t *testing.T) {
	signer := &recordingSigner{}
	auth := localauth.New(signer)
	_ = mustRegister(t, auth, "site.example", "alice", localauth.MethodPresence)

	withCreds, pageWith, err := auth.StartDiscovery("site.example")
	if err != nil {
		t.Fatalf("StartDiscovery site with creds: %v", err)
	}
	_ = withCreds

	_, pageEmpty, err := auth.StartDiscovery("empty.example")
	if err != nil {
		t.Fatalf("StartDiscovery site without creds: %v", err)
	}

	for name, p := range map[string]localauth.DiscoveryPage{"with-creds": pageWith, "no-creds": pageEmpty} {
		if p.Status != localauth.DiscoveryWaiting {
			t.Fatalf("%s status = %q, want waiting", name, p.Status)
		}
		if len(p.Candidates) != 0 {
			t.Fatalf("%s leaked %d candidates before verification", name, len(p.Candidates))
		}
		if p.NextCursor != "" {
			t.Fatalf("%s leaked a cursor before verification", name)
		}
	}

	// Even after verification, a site with no credentials yields a ready but
	// empty page and no cursor.
	verifyEmpty, pageEmpty2, _ := auth.StartDiscovery("empty.example")
	if err := auth.VerifyDevice(verifyEmpty); err != nil {
		t.Fatalf("VerifyDevice empty site: %v", err)
	}
	ready, err := auth.Discover(verifyEmpty, "", 0)
	if err != nil {
		t.Fatalf("Discover empty site: %v", err)
	}
	if ready.Status != localauth.DiscoveryReady || len(ready.Candidates) != 0 || ready.NextCursor != "" {
		t.Fatalf("empty verified page = %+v, want ready+empty+no-cursor", ready)
	}
	_ = pageEmpty2
	if signer.count() != 0 {
		t.Fatalf("signer called during discovery: %d", signer.count())
	}
}

func TestPaginationIsStableAndOrdered(t *testing.T) {
	signer := &recordingSigner{}
	auth := localauth.New(signer)
	var want []localauth.CredentialID
	for i := 0; i < 7; i++ {
		want = append(want, mustRegister(t, auth, "site.example", fmt.Sprintf("acct-%d", i), localauth.MethodPresence))
	}
	// A credential for a different site must not appear.
	_ = mustRegister(t, auth, "other.example", "mallory", localauth.MethodPIN)

	id, _ := mustStart(t, auth, "site.example")
	mustVerify(t, auth, id)

	got, pages := collectPages(t, auth, id, 3)
	if len(got) != 7 {
		t.Fatalf("got %d candidates, want 7 (%v)", len(got), pages)
	}
	for i, c := range got {
		if c.CredentialID != want[i] {
			t.Fatalf("candidate %d = %v, want %v (order unstable)", i, c.CredentialID, want[i])
		}
		if c.Site != "site.example" {
			t.Fatalf("candidate %d has site %q", i, c.Site)
		}
	}

	// Re-reading independently gives the identical sequence and cursor pages.
	got2, pages2 := collectPages(t, auth, id, 3)
	if fmt.Sprint(got2) != fmt.Sprint(got) {
		t.Fatalf("second pass differs:\n first=%v\nsecond=%v", got, got2)
	}
	if fmt.Sprint(pages) != fmt.Sprint(pages2) {
		t.Fatalf("page boundaries differ: %v vs %v", pages, pages2)
	}
}

func TestRegistrationAfterVerifyWaitsForNextRound(t *testing.T) {
	auth := localauth.New(&recordingSigner{})
	_ = mustRegister(t, auth, "site.example", "alice", localauth.MethodPresence)
	id, _ := mustStart(t, auth, "site.example")
	mustVerify(t, auth, id)

	late := mustRegister(t, auth, "site.example", "bob", localauth.MethodPIN)
	got, _ := collectPages(t, auth, id, 10)
	for _, c := range got {
		if c.CredentialID == late {
			t.Fatal("credential registered after verify appeared in the frozen round")
		}
	}

	nextID, _ := mustStart(t, auth, "site.example")
	mustVerify(t, auth, nextID)
	gotNext, _ := collectPages(t, auth, nextID, 10)
	foundLate := false
	for _, c := range gotNext {
		if c.CredentialID == late {
			foundLate = true
		}
	}
	if !foundLate {
		t.Fatal("credential missing from the following round")
	}
}

func TestRemovedCredentialCannotSignFromStalePage(t *testing.T) {
	signer := &recordingSigner{}
	auth := localauth.New(signer)
	first := mustRegister(t, auth, "site.example", "alice", localauth.MethodPresence)
	second := mustRegister(t, auth, "site.example", "bob", localauth.MethodPIN)

	id, _ := mustStart(t, auth, "site.example")
	mustVerify(t, auth, id)

	// Capture the stale page that still lists both credentials.
	stale, err := auth.Discover(id, "", 2)
	if err != nil {
		t.Fatalf("Discover: %v", err)
	}
	if len(stale.Candidates) != 2 {
		t.Fatalf("expected stale page of 2, got %d", len(stale.Candidates))
	}

	if ok := auth.Remove(second); !ok {
		t.Fatal("Remove reported false for a live credential")
	}
	// It is also gone from the live registry.
	if _, err := auth.Select(localauth.SelectRequest{
		DiscoveryID:  id,
		CredentialID: second,
		Method:       localauth.MethodPIN,
		Challenge:    []byte("challenge"),
		Receipt:      "r-removed",
	}); !errors.Is(err, localauth.ErrCredentialRemoved) {
		t.Fatalf("Select removed credential = %v, want ErrCredentialRemoved", err)
	}
	if signer.count() != 0 {
		t.Fatalf("signer called for removed credential")
	}

	// The surviving credential still signs from the same stale page view.
	res, err := auth.Select(localauth.SelectRequest{
		DiscoveryID:  id,
		CredentialID: first,
		Method:       localauth.MethodPresence,
		Challenge:    []byte("challenge"),
		Receipt:      "r-first",
	})
	if err != nil {
		t.Fatalf("Select live credential: %v", err)
	}
	if res.CredentialID != first || res.Site != "site.example" {
		t.Fatalf("unexpected result: %+v", res)
	}
	if signer.count() != 1 {
		t.Fatalf("signer count = %d, want 1", signer.count())
	}
}

func TestOnlySelectedCandidateInvokesSignerOnce(t *testing.T) {
	signer := &recordingSigner{}
	auth := localauth.New(signer)
	a := mustRegister(t, auth, "site.example", "alice", localauth.MethodPresence, localauth.MethodPIN)
	b := mustRegister(t, auth, "site.example", "bob", localauth.MethodBiometric)
	c := mustRegister(t, auth, "site.example", "carol", localauth.MethodPresence)

	id, _ := mustStart(t, auth, "site.example")
	mustVerify(t, auth, id)

	// Discovery alone never signs.
	if _, err := auth.Discover(id, "", 10); err != nil {
		t.Fatalf("Discover: %v", err)
	}
	if signer.count() != 0 {
		t.Fatalf("discovery invoked signer")
	}

	res, err := auth.Select(localauth.SelectRequest{
		DiscoveryID:  id,
		CredentialID: b,
		Method:       localauth.MethodBiometric,
		Challenge:    []byte("c-1"),
		Receipt:      "r-b",
	})
	if err != nil {
		t.Fatalf("Select: %v", err)
	}
	if res.CredentialID != b || res.Account != "bob" || res.Method != localauth.MethodBiometric {
		t.Fatalf("wrong result: %+v", res)
	}
	if signer.count() != 1 {
		t.Fatalf("signer count = %d after one selection, want 1", signer.count())
	}
	call, _ := signer.last()
	if call.CredentialID != b || call.Account != "bob" || call.Method != localauth.MethodBiometric {
		t.Fatalf("signer got wrong request: %+v", call)
	}
	// The other candidates were never signed.
	for _, other := range []localauth.CredentialID{a, c} {
		for _, got := range signer.calls {
			if got.CredentialID == other {
				t.Fatalf("signer was invoked for unselected candidate %v", other)
			}
		}
	}
}

func TestSelectionRejectsMethodNotAllowed(t *testing.T) {
	signer := &recordingSigner{}
	auth := localauth.New(signer)
	id1 := mustRegister(t, auth, "site.example", "alice", localauth.MethodPresence)

	round, _ := mustStart(t, auth, "site.example")
	mustVerify(t, auth, round)

	_, err := auth.Select(localauth.SelectRequest{
		DiscoveryID:  round,
		CredentialID: id1,
		Method:       localauth.MethodBiometric,
		Challenge:    []byte("c"),
		Receipt:      "r",
	})
	if !errors.Is(err, localauth.ErrMethodNotAllowed) {
		t.Fatalf("Select disallowed method = %v, want ErrMethodNotAllowed", err)
	}
	if signer.count() != 0 {
		t.Fatalf("signer called for disallowed method")
	}
}

func TestSelectionRejectsNonCandidateAndUnverifiedRounds(t *testing.T) {
	signer := &recordingSigner{}
	auth := localauth.New(signer)
	onSite := mustRegister(t, auth, "site.example", "alice", localauth.MethodPresence)
	otherSite := mustRegister(t, auth, "other.example", "bob", localauth.MethodPresence)

	round, _ := mustStart(t, auth, "site.example")
	// Before verification selection must not sign.
	_, err := auth.Select(localauth.SelectRequest{
		DiscoveryID: round, CredentialID: onSite, Method: localauth.MethodPresence,
		Challenge: []byte("c"), Receipt: "r-early",
	})
	if !errors.Is(err, localauth.ErrDiscoveryNotVerified) {
		t.Fatalf("Select before verify = %v, want ErrDiscoveryNotVerified", err)
	}
	mustVerify(t, auth, round)

	// A credential from another site is not in this round snapshot.
	_, err = auth.Select(localauth.SelectRequest{
		DiscoveryID: round, CredentialID: otherSite, Method: localauth.MethodPresence,
		Challenge: []byte("c"), Receipt: "r-foreign",
	})
	if !errors.Is(err, localauth.ErrCredentialNotCandidate) {
		t.Fatalf("Select foreign credential = %v, want ErrCredentialNotCandidate", err)
	}
	if signer.count() != 0 {
		t.Fatalf("signer called for rejected selections")
	}
}

// -- idempotency and cursor lifetime --------------------------------------

func TestRepeatedReceiptReturnsFirstResultWithoutSecondSignature(t *testing.T) {
	signer := &recordingSigner{}
	auth := localauth.New(signer)
	cid := mustRegister(t, auth, "site.example", "alice", localauth.MethodPresence)
	round, _ := mustStart(t, auth, "site.example")
	mustVerify(t, auth, round)

	req := localauth.SelectRequest{
		DiscoveryID:  round,
		CredentialID: cid,
		Method:       localauth.MethodPresence,
		Challenge:    []byte("c"),
		Receipt:      "r-same",
	}
	first, err := auth.Select(req)
	if err != nil {
		t.Fatalf("first Select: %v", err)
	}
	second, err := auth.Select(req)
	if err != nil {
		t.Fatalf("replayed Select: %v", err)
	}
	if string(first.Signature) != string(second.Signature) {
		t.Fatalf("replay returned a different signature: %x vs %x", first.Signature, second.Signature)
	}
	if signer.count() != 1 {
		t.Fatalf("signer count = %d, want 1 for replay", signer.count())
	}

	// A conflicting receipt is rejected and does not sign.
	conflict := req
	conflict.Challenge = []byte("other")
	if _, err := auth.Select(conflict); !errors.Is(err, localauth.ErrReceiptConflict) {
		t.Fatalf("conflicting receipt = %v, want ErrReceiptConflict", err)
	}
	if signer.count() != 1 {
		t.Fatalf("conflicting receipt reached the signer")
	}
}

func TestReceiptCachesFailure(t *testing.T) {
	signer := &recordingSigner{failErr: errors.New("hardware offline")}
	auth := localauth.New(signer)
	cid := mustRegister(t, auth, "site.example", "alice", localauth.MethodPresence)
	round, _ := mustStart(t, auth, "site.example")
	mustVerify(t, auth, round)

	req := localauth.SelectRequest{
		DiscoveryID: round, CredentialID: cid, Method: localauth.MethodPresence,
		Challenge: []byte("c"), Receipt: "r-fail",
	}
	_, err1 := auth.Select(req)
	_, err2 := auth.Select(req)
	if !errors.Is(err1, localauth.ErrSignFailed) || !errors.Is(err2, localauth.ErrSignFailed) {
		t.Fatalf("errors = %v / %v, want ErrSignFailed twice", err1, err2)
	}
	if signer.count() != 1 {
		t.Fatalf("failed receipt was retried: %d signer calls", signer.count())
	}
}

func TestOldCursorDiesAfterSwitchingSites(t *testing.T) {
	signer := &recordingSigner{}
	auth := localauth.New(signer)
	for i := 0; i < 5; i++ {
		mustRegister(t, auth, "site-a", fmt.Sprintf("a-%d", i), localauth.MethodPresence)
		mustRegister(t, auth, "site-b", fmt.Sprintf("b-%d", i), localauth.MethodPresence)
	}
	roundA, _ := mustStart(t, auth, "site-a")
	mustVerify(t, auth, roundA)
	pageA, err := auth.Discover(roundA, "", 2)
	if err != nil {
		t.Fatalf("Discover A: %v", err)
	}
	if pageA.NextCursor == "" {
		t.Fatal("expected a cursor on the first page of 5")
	}

	// Switching to site B supersedes round A entirely.
	roundB, _ := mustStart(t, auth, "site-b")
	mustVerify(t, auth, roundB)

	// The old site-A cursor must not be usable, even on a structurally valid
	// new round.
	if _, err := auth.Discover(roundB, pageA.NextCursor, 2); !errors.Is(err, localauth.ErrInvalidCursor) {
		t.Fatalf("old cursor against new round = %v, want ErrInvalidCursor", err)
	}
	// Nor against the old round, which no longer exists.
	if _, err := auth.Discover(roundA, pageA.NextCursor, 2); !errors.Is(err, localauth.ErrDiscoveryNotFound) {
		t.Fatalf("old cursor against retired round = %v, want ErrDiscoveryNotFound", err)
	}
	// And a forged cursor is rejected.
	if _, err := auth.Discover(roundB, "not-a-cursor", 2); !errors.Is(err, localauth.ErrInvalidCursor) {
		t.Fatalf("forged cursor = %v, want ErrInvalidCursor", err)
	}

	// Receipts are scoped to their round as well: a superseded round cannot be
	// selected through even with a syntactically valid credential.
	if _, err := auth.Select(localauth.SelectRequest{
		DiscoveryID: roundA, CredentialID: localauth.CredentialID("c-made-up"),
		Method: localauth.MethodPresence, Challenge: []byte("c"), Receipt: "r",
	}); !errors.Is(err, localauth.ErrDiscoveryNotFound) {
		t.Fatalf("Select on retired round = %v, want ErrDiscoveryNotFound", err)
	}
}

func TestPaginationSurvivesMidRoundRemoval(t *testing.T) {
	auth := localauth.New(&recordingSigner{})
	ids := make([]localauth.CredentialID, 5)
	for i := range ids {
		ids[i] = mustRegister(t, auth, "site.example", fmt.Sprintf("acct-%d", i), localauth.MethodPresence)
	}
	round, _ := mustStart(t, auth, "site.example")
	mustVerify(t, auth, round)

	first, err := auth.NextPage(round, "")
	if err != nil {
		t.Fatalf("first page: %v", err)
	}
	if first.NextCursor == "" {
		t.Fatal("expected a cursor")
	}
	// Removing one of the not-yet-paged credentials must not renumber or shrink
	// the frozen snapshot: the next page is still drawn from the original list.
	removed := ids[len(ids)-1]
	if ok := auth.Remove(removed); !ok {
		t.Fatal("Remove returned false")
	}
	rest, err := auth.Discover(round, first.NextCursor, 10)
	if err != nil {
		t.Fatalf("second page: %v", err)
	}
	seen := map[localauth.CredentialID]bool{}
	for _, c := range first.Candidates {
		seen[c.CredentialID] = true
	}
	for _, c := range rest.Candidates {
		seen[c.CredentialID] = true
	}
	if len(seen) != 5 {
		t.Fatalf("frozen pagination yielded %d unique candidates, want 5", len(seen))
	}
	if rest.NextCursor != "" {
		t.Fatal("final page should have no cursor")
	}
}

func TestMultipleAccountsShareOneAuthenticator(t *testing.T) {
	signer := &recordingSigner{}
	auth := localauth.New(signer)
	alice := mustRegister(t, auth, "site.example", "alice", localauth.MethodPresence)
	bob := mustRegister(t, auth, "site.example", "bob", localauth.MethodPIN)
	carol := mustRegister(t, auth, "other.example", "carol", localauth.MethodBiometric)

	round, _ := mustStart(t, auth, "site.example")
	mustVerify(t, auth, round)
	cands, _ := collectPages(t, auth, round, 10)
	if len(cands) != 2 || cands[0].Account != "alice" || cands[1].Account != "bob" {
		t.Fatalf("unexpected candidate set: %+v", cands)
	}

	if _, err := auth.Select(localauth.SelectRequest{
		DiscoveryID: round, CredentialID: alice, Method: localauth.MethodPresence,
		Challenge: []byte("c-a"), Receipt: "r-a",
	}); err != nil {
		t.Fatalf("select alice: %v", err)
	}
	if _, err := auth.Select(localauth.SelectRequest{
		DiscoveryID: round, CredentialID: bob, Method: localauth.MethodPIN,
		Challenge: []byte("c-b"), Receipt: "r-b",
	}); err != nil {
		t.Fatalf("select bob: %v", err)
	}
	// carol belongs to another site and never signs in this round.
	if signer.count() != 2 {
		t.Fatalf("signer count = %d, want 2", signer.count())
	}
	for _, c := range signer.calls {
		if c.CredentialID == carol {
			t.Fatal("foreign-site account was signed")
		}
	}
}

func TestSelectRequiresReceiptAndChallenge(t *testing.T) {
	signer := &recordingSigner{}
	auth := localauth.New(signer)
	cid := mustRegister(t, auth, "site.example", "alice", localauth.MethodPresence)
	round, _ := mustStart(t, auth, "site.example")
	mustVerify(t, auth, round)

	base := localauth.SelectRequest{
		DiscoveryID: round, CredentialID: cid, Method: localauth.MethodPresence,
		Challenge: []byte("c"), Receipt: "r",
	}
	noReceipt := base
	noReceipt.Receipt = ""
	if _, err := auth.Select(noReceipt); !errors.Is(err, localauth.ErrReceiptRequired) {
		t.Fatalf("missing receipt = %v, want ErrReceiptRequired", err)
	}
	noChallenge := base
	noChallenge.Challenge = nil
	if _, err := auth.Select(noChallenge); !errors.Is(err, localauth.ErrChallengeRequired) {
		t.Fatalf("missing challenge = %v, want ErrChallengeRequired", err)
	}
	if signer.count() != 0 {
		t.Fatalf("signer called for invalid requests")
	}
}

func TestReceiptsAreScopedPerRound(t *testing.T) {
	signer := &recordingSigner{}
	auth := localauth.New(signer)
	cid := mustRegister(t, auth, "site.example", "alice", localauth.MethodPresence)

	round1, _ := mustStart(t, auth, "site.example")
	mustVerify(t, auth, round1)
	_, err := auth.Select(localauth.SelectRequest{
		DiscoveryID: round1, CredentialID: cid, Method: localauth.MethodPresence,
		Challenge: []byte("c1"), Receipt: "shared",
	})
	if err != nil {
		t.Fatalf("round1 select: %v", err)
	}

	round2, _ := mustStart(t, auth, "site.example")
	mustVerify(t, auth, round2)
	res, err := auth.Select(localauth.SelectRequest{
		DiscoveryID: round2, CredentialID: cid, Method: localauth.MethodPresence,
		Challenge: []byte("c2"), Receipt: "shared",
	})
	if err != nil {
		t.Fatalf("round2 select with same receipt text: %v", err)
	}
	if res.Signature == nil {
		t.Fatal("round2 returned no signature")
	}
	if signer.count() != 2 {
		t.Fatalf("signer count = %d, want one per round", signer.count())
	}
}

func TestRemovedCredentialReplayStillReturnsFirstResult(t *testing.T) {
	signer := &recordingSigner{}
	auth := localauth.New(signer)
	cid := mustRegister(t, auth, "site.example", "alice", localauth.MethodPresence)
	round, _ := mustStart(t, auth, "site.example")
	mustVerify(t, auth, round)

	req := localauth.SelectRequest{
		DiscoveryID: round, CredentialID: cid, Method: localauth.MethodPresence,
		Challenge: []byte("c"), Receipt: "r",
	}
	first, err := auth.Select(req)
	if err != nil {
		t.Fatalf("first Select: %v", err)
	}
	auth.Remove(cid)

	// A repeated receipt is a replay, not a new attestation: it returns the
	// first result and never re-signs. A *new* receipt is refused, as covered
	// by TestRemovedCredentialCannotSignFromStalePage.
	replay, err := auth.Select(req)
	if err != nil {
		t.Fatalf("replay after removal: %v", err)
	}
	if string(first.Signature) != string(replay.Signature) {
		t.Fatalf("replay signature changed: %x vs %x", first.Signature, replay.Signature)
	}
	if signer.count() != 1 {
		t.Fatalf("replay after removal re-signed: %d", signer.count())
	}
}

// -- registration validation ---------------------------------------------

func TestRegistrationValidation(t *testing.T) {
	auth := localauth.New(&recordingSigner{})
	cases := []struct {
		name    string
		site    string
		account string
		methods []localauth.Method
		want    error
	}{
		{"no site", "", "alice", []localauth.Method{localauth.MethodPresence}, localauth.ErrInvalidSite},
		{"no account", "s", "", []localauth.Method{localauth.MethodPresence}, localauth.ErrInvalidRegistration},
		{"no methods", "s", "alice", nil, localauth.ErrInvalidRegistration},
		{"bad method", "s", "alice", []localauth.Method{"magic"}, localauth.ErrInvalidMethod},
	}
	for _, tc := range cases {
		if _, err := auth.Register(localauth.SiteID(tc.site), localauth.AccountID(tc.account), tc.methods...); !errors.Is(err, tc.want) {
			t.Fatalf("%s: err = %v, want %v", tc.name, err, tc.want)
		}
	}
}

func TestNilSignerFailsClosed(t *testing.T) {
	auth := localauth.New(nil)
	cid := mustRegister(t, auth, "site.example", "alice", localauth.MethodPresence)
	round, _ := mustStart(t, auth, "site.example")
	mustVerify(t, auth, round)
	_, err := auth.Select(localauth.SelectRequest{
		DiscoveryID: round, CredentialID: cid, Method: localauth.MethodPresence,
		Challenge: []byte("c"), Receipt: "r",
	})
	if !errors.Is(err, localauth.ErrSignerUnavailable) {
		t.Fatalf("nil signer = %v, want ErrSignerUnavailable", err)
	}
}

func TestConcurrentReplaySignsOnce(t *testing.T) {
	signer := &recordingSigner{}
	auth := localauth.New(signer)
	cid := mustRegister(t, auth, "site.example", "alice", localauth.MethodPresence)
	round, _ := mustStart(t, auth, "site.example")
	mustVerify(t, auth, round)

	req := localauth.SelectRequest{
		DiscoveryID: round, CredentialID: cid, Method: localauth.MethodPresence,
		Challenge: []byte("c"), Receipt: "r-race",
	}
	var wg sync.WaitGroup
	for i := 0; i < 8; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			if _, err := auth.Select(req); err != nil {
				t.Errorf("concurrent Select: %v", err)
			}
		}()
	}
	wg.Wait()
	if signer.count() != 1 {
		t.Fatalf("concurrent replay signed %d times, want 1", signer.count())
	}
}

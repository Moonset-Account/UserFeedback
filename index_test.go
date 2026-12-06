package encryptedindex

import (
	"context"
	"errors"
	"fmt"
	"sort"
	"sync"
	"sync/atomic"
	"testing"
)

// ----------------------------- test helpers -----------------------------

func fixedTestKey() []byte {
	k := make([]byte, tokenKeySize)
	for i := range k {
		k[i] = byte(0xA0 + i)
	}
	return k
}

func newTestClient(t *testing.T) (*Client, *MemoryStore, []byte) {
	t.Helper()
	store := NewMemoryStore()
	key := fixedTestKey()
	c, err := NewClient(store, WithClientTokenKey(key))
	if err != nil {
		t.Fatalf("NewClient: %v", err)
	}
	return c, store, key
}

// restartClient models a process restart: the Client's in-memory coordination
// state is discarded and a fresh Client/Index is built over the same durable
// Store and the same service token key.
func restartClient(t *testing.T, store Store, key []byte, hooks ...Hooks) *Client {
	t.Helper()
	opts := []ClientOption{WithClientTokenKey(key)}
	if len(hooks) == 1 {
		opts = append(opts, WithClientHooks(hooks[0]))
	}
	c, err := NewClient(store, opts...)
	if err != nil {
		t.Fatalf("restart NewClient: %v", err)
	}
	return c
}

func mustWire(t *testing.T, tok *Token, key []byte) string {
	t.Helper()
	w, err := tok.Encode(key)
	if err != nil {
		t.Fatalf("encode token: %v", err)
	}
	return w
}

func mustQuery(t *testing.T, ix *Index, wire string) *QueryResult {
	t.Helper()
	q, err := ix.Query(context.Background(), wire)
	if err != nil {
		t.Fatalf("Query returned unexpected error: %v", err)
	}
	if q == nil || !q.Complete {
		t.Fatalf("Query result not complete: %+v", q)
	}
	return q
}

func assertListed(t *testing.T, q *QueryResult, want []string) {
	t.Helper()
	got := make([]string, len(q.Listed))
	for i, d := range q.Listed {
		got[i] = string(d)
	}
	wantSorted := append([]string(nil), want...)
	sort.Strings(wantSorted)
	if !equalStrings(got, wantSorted) {
		t.Fatalf("listed docs mismatch: got %v, want %v (fault=%+v)", got, wantSorted, q.Fault)
	}
}

func equalStrings(a, b []string) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}

// recordingStore wraps a Store and records every GetRecord location, so tests
// can prove which chain prefix a query actually traversed.
type recordingStore struct {
	inner Store
	mu    sync.Mutex
	gets  [][32]byte
	puts  int
}

var _ Store = (*recordingStore)(nil)

func (r *recordingStore) PutRecord(ctx context.Context, loc [32]byte, blob []byte) error {
	r.mu.Lock()
	r.puts++
	r.mu.Unlock()
	return r.inner.PutRecord(ctx, loc, blob)
}

func (r *recordingStore) GetRecord(ctx context.Context, loc [32]byte) ([]byte, error) {
	r.mu.Lock()
	r.gets = append(r.gets, loc)
	r.mu.Unlock()
	return r.inner.GetRecord(ctx, loc)
}

func (r *recordingStore) GetHead(ctx context.Context, kw Keyword) (HeadState, error) {
	return r.inner.GetHead(ctx, kw)
}

func (r *recordingStore) GetIntent(ctx context.Context, id string) (IntentRecord, error) {
	return r.inner.GetIntent(ctx, id)
}

func (r *recordingStore) CommitMutation(ctx context.Context, m MutationCommit) (IntentRecord, bool, error) {
	return r.inner.CommitMutation(ctx, m)
}

func (r *recordingStore) ConsumeToken(ctx context.Context, id [tokenIDSize]byte) (bool, error) {
	return r.inner.ConsumeToken(ctx, id)
}

func (r *recordingStore) gotLocations() [][32]byte {
	r.mu.Lock()
	defer r.mu.Unlock()
	out := make([][32]byte, len(r.gets))
	copy(out, r.gets)
	return out
}

func locationsContain(locs [][32]byte, want [32]byte) bool {
	for _, l := range locs {
		if l == want {
			return true
		}
	}
	return false
}

// flakyCASStore fails the first CommitMutation with ErrHeadConflict to
// deterministically exercise the client's CAS-retry path.
type flakyCASStore struct {
	*MemoryStore
	failFirst atomic.Bool
}

var _ Store = (*flakyCASStore)(nil)

func (f *flakyCASStore) CommitMutation(ctx context.Context, m MutationCommit) (IntentRecord, bool, error) {
	if f.failFirst.CompareAndSwap(true, false) {
		return IntentRecord{}, false, fmt.Errorf("%w: injected", ErrHeadConflict)
	}
	return f.MemoryStore.CommitMutation(ctx, m)
}

// scriptedStore returns crafted records for chosen locations and delegates the
// rest to a MemoryStore (used for chain-metadata fault injection).
type scriptedStore struct {
	Store
	locs map[[32]byte][]byte
}

func (s *scriptedStore) GetRecord(ctx context.Context, loc [32]byte) ([]byte, error) {
	if b, ok := s.locs[loc]; ok {
		return append([]byte(nil), b...), nil
	}
	return nil, fmt.Errorf("%w: scripted store has no loc %x", ErrNotFound, loc[:8])
}

// ----------------------------- normal scenarios -----------------------------

func TestLifecycleSnapshotAndLatestOpReduction(t *testing.T) {
	ctx := context.Background()
	c, store, key := newTestClient(t)
	ix := c.Index()
	kw := Keyword("档案外包-合同关键词")

	t1, err := c.Add(ctx, "req-1", kw, "DOC-A")
	if err != nil {
		t.Fatal(err)
	}
	if t1.Seq != 1 {
		t.Fatalf("first seq = %d, want 1", t1.Seq)
	}
	w1 := mustWire(t, t1, key)

	t2, err := c.Add(ctx, "req-2", kw, "DOC-B")
	if err != nil {
		t.Fatal(err)
	}
	w2 := mustWire(t, t2, key)
	if t2.Seq != 2 || t2.Head == t1.Head {
		t.Fatal("second link must have seq 2 and an independent secret")
	}

	t3, err := c.Revoke(ctx, "req-3", kw, "DOC-A")
	if err != nil {
		t.Fatal(err)
	}
	w3 := mustWire(t, t3, key)
	if t3.Seq != 3 || t3.Head == t2.Head {
		t.Fatal("third link must have seq 3 and an independent secret")
	}

	t4, err := c.Add(ctx, "req-4", kw, "DOC-C")
	if err != nil {
		t.Fatal(err)
	}
	w4 := mustWire(t, t4, key)

	// Point-in-time views at each checkpoint.
	q1 := mustQuery(t, ix, w1)
	assertListed(t, q1, []string{"DOC-A"})
	if len(q1.History) != 1 || q1.History[0].Seq != 1 || q1.History[0].Op != OpAdd {
		t.Fatalf("q1 history wrong: %+v", q1.History)
	}

	q2 := mustQuery(t, ix, w2)
	assertListed(t, q2, []string{"DOC-A", "DOC-B"})

	q3 := mustQuery(t, ix, w3)
	assertListed(t, q3, []string{"DOC-B"})
	if q3.States[DocCode("DOC-A")] != OpRevoke {
		t.Fatalf("DOC-A latest op should be revoke, got %v", q3.States[DocCode("DOC-A")])
	}
	// Traversal order is newest-first: revoke A(seq3), add B(seq2), add A(seq1).
	wantHistory := []DocState{
		{Doc: "DOC-A", Op: OpRevoke, Seq: 3},
		{Doc: "DOC-B", Op: OpAdd, Seq: 2},
		{Doc: "DOC-A", Op: OpAdd, Seq: 1},
	}
	if !reflectDeepEqualDocStates(q3.History, wantHistory) {
		t.Fatalf("q3 history order wrong:\ngot  %+v\nwant %+v", q3.History, wantHistory)
	}

	q4 := mustQuery(t, ix, w4)
	assertListed(t, q4, []string{"DOC-B", "DOC-C"})
	if q4.States[DocCode("DOC-A")] != OpRevoke {
		t.Fatal("DOC-A must remain revoked in the latest view")
	}

	// The core snapshot property: re-querying old tokens after later appends
	// returns exactly the original results, byte-for-byte in content.
	for _, tc := range []struct {
		wire string
		want []string
	}{
		{w1, []string{"DOC-A"}},
		{w2, []string{"DOC-A", "DOC-B"}},
		{w3, []string{"DOC-B"}},
	} {
		q := mustQuery(t, ix, tc.wire)
		assertListed(t, q, tc.want)
		if !q.Complete {
			t.Fatalf("old token query must be complete: %+v", q.Fault)
		}
	}

	// Head commitment is the latest secret and exactly one record per request.
	head, err := store.GetHead(ctx, kw)
	if err != nil {
		t.Fatal(err)
	}
	if head.Seq != 4 || head.Secret != t4.Head {
		t.Fatalf("committed head mismatch: %+v", head)
	}
	if got := store.RecordCount(); got != 4 {
		t.Fatalf("record count = %d, want 4", got)
	}

	// IssueToken reads the committed head (the storage-layer token issuance
	// path used by the query service for the outsourcing party). It mints a
	// fresh one-time token id for the same head secret/sequence.
	tokLatest, wireLatest, err := ix.IssueToken(ctx, kw)
	if err != nil {
		t.Fatal(err)
	}
	if tokLatest.Seq != 4 || tokLatest.Head != t4.Head {
		t.Fatal("IssueToken must bind a token to the committed head")
	}
	reparsed, err := ParseToken(wireLatest, key)
	if err != nil {
		t.Fatalf("issued token wire must parse: %v", err)
	}
	if reparsed.Seq != 4 || reparsed.Head != t4.Head || reparsed.ID != tokLatest.ID {
		t.Fatal("issued token wire round-trip mismatch")
	}
	qLatest := mustQuery(t, ix, wireLatest)
	assertListed(t, qLatest, []string{"DOC-B", "DOC-C"})

	// A keyword with no chain cannot issue a token.
	if _, _, err := ix.IssueToken(ctx, Keyword("never-written")); !errors.Is(err, ErrNotFound) {
		t.Fatalf("IssueToken on empty keyword: want ErrNotFound, got %v", err)
	}
}

func reflectDeepEqualDocStates(got, want []DocState) bool {
	if len(got) != len(want) {
		return false
	}
	for i := range got {
		if got[i] != want[i] {
			return false
		}
	}
	return true
}

func TestOldTokenTraversalNeverReachesLaterLinks(t *testing.T) {
	ctx := context.Background()
	mem := NewMemoryStore()
	rec := &recordingStore{inner: mem}
	key := fixedTestKey()
	c, err := NewClient(rec, WithClientTokenKey(key))
	if err != nil {
		t.Fatal(err)
	}
	kw := Keyword("trace-keyword")

	t1, err := c.Add(ctx, "r1", kw, "D1")
	if err != nil {
		t.Fatal(err)
	}
	t2, err := c.Add(ctx, "r2", kw, "D2")
	if err != nil {
		t.Fatal(err)
	}
	t3, err := c.Add(ctx, "r3", kw, "D3")
	if err != nil {
		t.Fatal(err)
	}

	ix, err := NewIndex(rec, WithTokenKey(key))
	if err != nil {
		t.Fatal(err)
	}

	// Query the oldest token: it must touch only loc(s1).
	rec.mu.Lock()
	rec.gets = nil
	rec.mu.Unlock()
	q1, err := ix.QueryToken(ctx, t1)
	if err != nil {
		t.Fatalf("query t1: %v", err)
	}
	assertListed(t, q1, []string{"D1"})
	got1 := rec.gotLocations()
	if len(got1) != 1 || got1[0] != Location(t1.Head) {
		t.Fatalf("t1 traversal locations = %x, want only %x", got1, Location(t1.Head))
	}

	// Query the middle token: loc(s2) then loc(s1), never loc(s3).
	rec.mu.Lock()
	rec.gets = nil
	rec.mu.Unlock()
	q2, err := ix.QueryToken(ctx, t2)
	if err != nil {
		t.Fatalf("query t2: %v", err)
	}
	assertListed(t, q2, []string{"D1", "D2"})
	got2 := rec.gotLocations()
	if len(got2) != 2 {
		t.Fatalf("t2 traversal touched %d locations, want 2: %x", len(got2), got2)
	}
	if !locationsContain(got2, Location(t2.Head)) || !locationsContain(got2, Location(t1.Head)) {
		t.Fatalf("t2 traversal missing expected prefix locations: %x", got2)
	}
	if locationsContain(got2, Location(t3.Head)) {
		t.Fatal("old token traversal must not fetch the later head record")
	}

	// The newest token traverses all three.
	q3, err := ix.QueryToken(ctx, t3)
	if err != nil {
		t.Fatalf("query t3: %v", err)
	}
	assertListed(t, q3, []string{"D1", "D2", "D3"})
}

// ----------------------------- fault handling -----------------------------

func TestAuthenticationFailureReportsIncomplete(t *testing.T) {
	ctx := context.Background()
	c, store, key := newTestClient(t)
	ix := c.Index()
	kw := Keyword("fault-auth")

	if _, err := c.Add(ctx, "a1", kw, "D1"); err != nil {
		t.Fatal(err)
	}
	if _, err := c.Add(ctx, "a2", kw, "D2"); err != nil {
		t.Fatal(err)
	}
	t3, err := c.Add(ctx, "a3", kw, "D3")
	if err != nil {
		t.Fatal(err)
	}
	w3 := mustWire(t, t3, key)

	// Case 1: tamper the head record itself -> nothing recoverable.
	headLoc := Location(t3.Head)
	store.tamperRecordForTest(headLoc, len(store.records[headLoc])-1)
	q, err := ix.Query(ctx, w3)
	if err == nil {
		t.Fatal("tampered head query must return an error")
	}
	if !errors.Is(err, ErrIncompleteQuery) || !errors.Is(err, ErrAuthenticationFailed) {
		t.Fatalf("error chain mismatch: %v", err)
	}
	if q == nil || q.Complete {
		t.Fatalf("result must be incomplete: %+v", q)
	}
	if q.Fault == nil || q.Fault.Kind != FaultAuthentication {
		t.Fatalf("want authentication fault, got %+v", q.Fault)
	}
	if len(q.History) != 0 || len(q.Listed) != 0 {
		t.Fatalf("head failure must yield no recovered docs, got history=%+v listed=%v", q.History, q.Listed)
	}

	// Case 2: tamper a middle link -> the newer head op is recovered, then
	// traversal stops with an authentication fault at seq 2.
	c2, store2, key2 := newTestClient(t)
	ix2 := c2.Index()
	k2 := Keyword("fault-auth-middle")
	mt1, _ := c2.Add(ctx, "m1", k2, "D1")
	mt2, _ := c2.Add(ctx, "m2", k2, "D2")
	mt3, _ := c2.Add(ctx, "m3", k2, "D3")
	w3b := mustWire(t, mt3, key2)
	middleLoc := Location(mt2.Head)
	store2.tamperRecordForTest(middleLoc, len(store2.records[middleLoc])/2)

	q2, err := ix2.Query(ctx, w3b)
	if err == nil || !errors.Is(err, ErrAuthenticationFailed) {
		t.Fatalf("middle tamper: want auth error, got q=%+v err=%v", q2, err)
	}
	if q2.Complete || q2.Fault.Kind != FaultAuthentication || q2.Fault.Seq != 2 {
		t.Fatalf("want auth fault at seq 2, got %+v", q2.Fault)
	}
	assertListed(t, q2, []string{"D3"}) // only the newer head link survived
	if len(q2.History) != 1 || q2.History[0].Doc != "D3" {
		t.Fatalf("expected only head history D3, got %+v", q2.History)
	}
	_ = mt1
}

func TestMissingRecordReportsBrokenChain(t *testing.T) {
	ctx := context.Background()

	// Case 1: head record missing.
	c, store, key := newTestClient(t)
	ix := c.Index()
	kw := Keyword("fault-missing-head")
	if _, err := c.Add(ctx, "h1", kw, "D1"); err != nil {
		t.Fatal(err)
	}
	t2, err := c.Add(ctx, "h2", kw, "D2")
	if err != nil {
		t.Fatal(err)
	}
	w2 := mustWire(t, t2, key)
	store.deleteRecordForTest(Location(t2.Head))

	q, err := ix.Query(ctx, w2)
	if err == nil || !errors.Is(err, ErrIncompleteQuery) || !errors.Is(err, ErrNotFound) {
		t.Fatalf("missing head: want incomplete/not-found, got q=%+v err=%v", q, err)
	}
	if q.Complete || q.Fault.Kind != FaultMissingRecord {
		t.Fatalf("want missing-record fault, got %+v", q.Fault)
	}
	if len(q.History) != 0 {
		t.Fatalf("no links should be recovered when head is missing")
	}

	// Case 2: an older link missing after the head decodes.
	c2, store2, key2 := newTestClient(t)
	ix2 := c2.Index()
	k2 := Keyword("fault-missing-middle")
	mt1, _ := c2.Add(ctx, "mm1", k2, "D1")
	mt2, _ := c2.Add(ctx, "mm2", k2, "D2")
	mt3, _ := c2.Add(ctx, "mm3", k2, "D3")
	w3 := mustWire(t, mt3, key2)
	store2.deleteRecordForTest(Location(mt2.Head))

	q2, err := ix2.Query(ctx, w3)
	if err == nil || q2.Complete {
		t.Fatalf("missing middle: want incomplete result, got q=%+v err=%v", q2, err)
	}
	if q2.Fault.Kind != FaultMissingRecord || q2.Fault.Seq != 2 {
		t.Fatalf("want missing fault at seq 2, got %+v", q2.Fault)
	}
	assertListed(t, q2, []string{"D3"})
	_ = mt1
}

func TestChainMetadataFaultsWithScriptedStore(t *testing.T) {
	ctx := context.Background()
	key := fixedTestKey()

	// Sequence gap: a validly sealed record that claims seq 2 while the token
	// authorizes head seq 1.
	s, err := newLinkSecret()
	if err != nil {
		t.Fatal(err)
	}
	loc := Location(s)
	blob, err := sealRecord(s, loc, encodeRecordData(&recordData{
		Version: protocolVersion, Keyword: "k", Seq: 2, Prev: LinkSecret{},
		Doc: "D", Op: OpAdd,
	}))
	if err != nil {
		t.Fatal(err)
	}
	st := &scriptedStore{Store: NewMemoryStore(), locs: map[[32]byte][]byte{loc: blob}}
	ix, err := NewIndex(st, WithTokenKey(key))
	if err != nil {
		t.Fatal(err)
	}
	tok := &Token{Keyword: "k", Seq: 1, Head: s, ID: [tokenIDSize]byte{1}, IssuedAt: 1}
	w, _ := tok.Encode(key)
	q, err := ix.Query(ctx, w)
	if err == nil || !errors.Is(err, ErrChainBroken) {
		t.Fatalf("seq gap: want ErrChainBroken, got q=%+v err=%v", q, err)
	}
	if q.Fault == nil || q.Fault.Kind != FaultChainGap {
		t.Fatalf("want chain-gap fault, got %+v", q.Fault)
	}

	// Keyword mismatch inside an authenticated record.
	s2, _ := newLinkSecret()
	loc2 := Location(s2)
	blob2, _ := sealRecord(s2, loc2, encodeRecordData(&recordData{
		Version: protocolVersion, Keyword: "other-keyword", Seq: 1, Prev: LinkSecret{},
		Doc: "D", Op: OpAdd,
	}))
	st2 := &scriptedStore{Store: NewMemoryStore(), locs: map[[32]byte][]byte{loc2: blob2}}
	ix2, _ := NewIndex(st2, WithTokenKey(key))
	tok2 := &Token{Keyword: "k", Seq: 1, Head: s2, ID: [tokenIDSize]byte{2}, IssuedAt: 1}
	w2, _ := tok2.Encode(key)
	q2, err := ix2.Query(ctx, w2)
	if err == nil || q2.Fault == nil || q2.Fault.Kind != FaultKeywordMismatch {
		t.Fatalf("keyword mismatch: want keyword_mismatch fault, got q=%+v err=%v", q2, err)
	}

	// Genesis marker (zero prev) appearing at seq 3 is inconsistent.
	s3, _ := newLinkSecret()
	loc3 := Location(s3)
	blob3, _ := sealRecord(s3, loc3, encodeRecordData(&recordData{
		Version: protocolVersion, Keyword: "k", Seq: 3, Prev: LinkSecret{},
		Doc: "D", Op: OpAdd,
	}))
	st3 := &scriptedStore{Store: NewMemoryStore(), locs: map[[32]byte][]byte{loc3: blob3}}
	ix3, _ := NewIndex(st3, WithTokenKey(key))
	tok3 := &Token{Keyword: "k", Seq: 3, Head: s3, ID: [tokenIDSize]byte{3}, IssuedAt: 1}
	w3, _ := tok3.Encode(key)
	q3, err := ix3.Query(ctx, w3)
	if err == nil || q3.Fault == nil || q3.Fault.Kind != FaultChainGap {
		t.Fatalf("premature genesis: want chain-gap fault, got q=%+v err=%v", q3, err)
	}
}

func TestInvalidTokenAndWrongKey(t *testing.T) {
	ctx := context.Background()
	c, _, key := newTestClient(t)
	tok, err := c.Add(ctx, "r", Keyword("k"), "D")
	if err != nil {
		t.Fatal(err)
	}
	w := mustWire(t, tok, key)

	if _, err := c.Index().Query(ctx, "not-a-token"); !errors.Is(err, ErrInvalidToken) {
		t.Fatalf("garbage token: want ErrInvalidToken, got %v", err)
	}
	otherIX, err := NewIndex(NewMemoryStore(), WithTokenKey(testTokenKey(t)))
	if err != nil {
		t.Fatal(err)
	}
	if _, err := otherIX.Query(ctx, w); !errors.Is(err, ErrInvalidToken) {
		t.Fatalf("wrong signing key: want ErrInvalidToken, got %v", err)
	}
}

// ----------------------------- one-time token -----------------------------

func TestQueryOnceConsumesTokenDurably(t *testing.T) {
	ctx := context.Background()
	c, store, key := newTestClient(t)
	ix := c.Index()
	tok, err := c.Add(ctx, "once-1", Keyword("once-k"), "D1")
	if err != nil {
		t.Fatal(err)
	}
	w := mustWire(t, tok, key)

	q1, err := ix.QueryOnce(ctx, w)
	if err != nil {
		t.Fatalf("first QueryOnce: %v", err)
	}
	assertListed(t, q1, []string{"D1"})

	if _, err := ix.QueryOnce(ctx, w); !errors.Is(err, ErrTokenConsumed) {
		t.Fatalf("second QueryOnce on same index: want ErrTokenConsumed, got %v", err)
	}

	// Consumption is durable in the store: a "restarted" query service with a
	// fresh Index still rejects the same one-time token.
	restarted := restartClient(t, store, key)
	if _, err := restarted.Index().QueryOnce(ctx, w); !errors.Is(err, ErrTokenConsumed) {
		t.Fatalf("QueryOnce after restart: want ErrTokenConsumed, got %v", err)
	}

	// A new token for the same keyword is still usable once.
	tok2, err := c.Add(ctx, "once-2", Keyword("once-k"), "D2")
	if err != nil {
		t.Fatal(err)
	}
	w2 := mustWire(t, tok2, key)
	q2, err := restarted.Index().QueryOnce(ctx, w2)
	if err != nil {
		t.Fatalf("new token QueryOnce: %v", err)
	}
	assertListed(t, q2, []string{"D1", "D2"})
}

// ----------------------------- power-loss simulation -----------------------------

func TestCrashBeforeRecordPersist(t *testing.T) {
	ctx := context.Background()
	store := NewMemoryStore()
	key := fixedTestKey()

	base := restartClient(t, store, key)
	t0, err := base.Add(ctx, "base-1", Keyword("crash-before"), "D0")
	if err != nil {
		t.Fatal(err)
	}
	w0 := mustWire(t, t0, key)

	var captured PendingLink
	crashed := restartClient(t, store, key, Hooks{
		BeforeRecordPersist: func(p PendingLink) error {
			captured = p
			return fmt.Errorf("%w: before PutRecord", ErrSimulatedPowerLoss)
		},
	})
	_, err = crashed.Add(ctx, "req-crash-before", Keyword("crash-before"), "D1")
	if !errors.Is(err, ErrSimulatedPowerLoss) {
		t.Fatalf("expected simulated power loss, got %v", err)
	}

	// Nothing durable was written for the interrupted attempt.
	if store.HasRecord(captured.Location) {
		t.Fatal("record must not exist when crash happens before persistence")
	}
	if got := store.RecordCount(); got != 1 {
		t.Fatalf("record count after pre-persist crash = %d, want 1 (base only)", got)
	}
	head, err := store.GetHead(ctx, Keyword("crash-before"))
	if err != nil {
		t.Fatal(err)
	}
	if head.Seq != 1 || head.Secret != t0.Head {
		t.Fatalf("committed head must remain the base head: %+v", head)
	}
	if _, err := store.GetIntent(ctx, "req-crash-before"); !errors.Is(err, ErrNotFound) {
		t.Fatal("no intent may exist for a request that never reached commit")
	}

	// Reboot writer and retry the same logical request id. It succeeds once.
	recovered := restartClient(t, store, key)
	t1, err := recovered.Add(ctx, "req-crash-before", Keyword("crash-before"), "D1")
	if err != nil {
		t.Fatalf("retry after reboot: %v", err)
	}
	if t1.Seq != 2 {
		t.Fatalf("retry should commit as seq 2, got %d", t1.Seq)
	}
	w1 := mustWire(t, t1, key)

	reader, err := NewIndex(store, WithTokenKey(key))
	if err != nil {
		t.Fatal(err)
	}
	assertListed(t, mustQuery(t, reader, w0), []string{"D0"})
	q1 := mustQuery(t, reader, w1)
	assertListed(t, q1, []string{"D0", "D1"})
	if len(q1.History) != 2 {
		t.Fatalf("committed chain must contain exactly 2 links, got %d", len(q1.History))
	}
	if got := store.RecordCount(); got != 2 {
		t.Fatalf("record count after successful retry = %d, want 2", got)
	}
}

func TestCrashAfterPersistBeforeCommitOrphanUnreachable(t *testing.T) {
	ctx := context.Background()
	mem := NewMemoryStore()
	rec := &recordingStore{inner: mem}
	key := fixedTestKey()
	kw := Keyword("crash-after")

	base := restartClient(t, rec, key)
	t0, err := base.Add(ctx, "base-1", kw, "D0")
	if err != nil {
		t.Fatal(err)
	}
	w0 := mustWire(t, t0, key)

	var orphanLoc [32]byte
	var orphanSecret LinkSecret
	crashed := restartClient(t, rec, key, Hooks{
		AfterRecordPersist: func(p PendingLink) error {
			orphanLoc = p.Location
			orphanSecret = p.Secret
			return fmt.Errorf("%w: after PutRecord, before head commit", ErrSimulatedPowerLoss)
		},
	})
	_, err = crashed.Add(ctx, "req-crash-after", kw, "D1")
	if !errors.Is(err, ErrSimulatedPowerLoss) {
		t.Fatalf("expected simulated power loss, got %v", err)
	}

	// The record is durable (persistence boundary passed) but the head is not
	// committed and no intent exists: it is an orphan.
	if !mem.HasRecord(orphanLoc) {
		t.Fatal("record must be durable after AfterRecordPersist hook")
	}
	head, err := mem.GetHead(ctx, kw)
	if err != nil {
		t.Fatal(err)
	}
	if head.Seq != 1 || head.Secret != t0.Head {
		t.Fatalf("head must still point at base after post-persist crash: %+v", head)
	}
	if _, err := mem.GetIntent(ctx, "req-crash-after"); !errors.Is(err, ErrNotFound) {
		t.Fatal("intent must not exist before atomic commit")
	}

	// Reboot and retry the same request id: a fresh independent secret/record
	// is produced and committed as seq 2.
	recovered := restartClient(t, rec, key)
	t1, err := recovered.Add(ctx, "req-crash-after", kw, "D1")
	if err != nil {
		t.Fatalf("retry after reboot: %v", err)
	}
	if t1.Seq != 2 || t1.Head == orphanSecret || Location(t1.Head) == orphanLoc {
		t.Fatal("retry must use a new independent secret/location")
	}
	w1 := mustWire(t, t1, key)

	reader, err := NewIndex(rec, WithTokenKey(key))
	if err != nil {
		t.Fatal(err)
	}
	// Old token keeps the original result.
	assertListed(t, mustQuery(t, reader, w0), []string{"D0"})
	// New token sees exactly the retried modification.
	q1 := mustQuery(t, reader, w1)
	assertListed(t, q1, []string{"D0", "D1"})
	if len(q1.History) != 2 {
		t.Fatalf("new chain must have exactly 2 reachable links, got %d", len(q1.History))
	}

	// The orphan remains on disk but the new query never derives/fetches it.
	if !mem.HasRecord(orphanLoc) {
		t.Fatal("orphan record should remain in durable storage (no deletion assumed)")
	}
	rec.mu.Lock()
	rec.gets = nil
	rec.mu.Unlock()
	if _, err := reader.QueryToken(ctx, t1); err != nil {
		t.Fatalf("trace query: %v", err)
	}
	locs := rec.gotLocations()
	if locationsContain(locs, orphanLoc) {
		t.Fatalf("query traversed orphan location %x; locations=%x", orphanLoc[:8], locs)
	}
	if !locationsContain(locs, Location(t1.Head)) || !locationsContain(locs, Location(t0.Head)) {
		t.Fatalf("query did not traverse the committed prefix: %x", locs)
	}
}

// ----------------------------- duplicate submission -----------------------------

func TestDuplicateSubmissionReturnsSameTokenAndOneLink(t *testing.T) {
	ctx := context.Background()
	c, store, key := newTestClient(t)
	kw := Keyword("dup-k")

	if _, err := c.Add(ctx, "base", kw, "D0"); err != nil {
		t.Fatal(err)
	}
	first, err := c.Add(ctx, "dup-1", kw, "D1")
	if err != nil {
		t.Fatal(err)
	}
	wFirst := mustWire(t, first, key)

	// Immediate duplicate submission with the same request id and payload.
	second, err := c.Add(ctx, "dup-1", kw, "D1")
	if err != nil {
		t.Fatalf("duplicate submit must be idempotent: %v", err)
	}
	wSecond := mustWire(t, second, key)
	if wFirst != wSecond {
		t.Fatal("duplicate submission must return the original token wire")
	}
	if second.ID != first.ID || second.Head != first.Head || second.Seq != first.Seq {
		t.Fatal("duplicate token must be identical to the committed one")
	}

	// Retry after a simulated response loss / process restart.
	c2 := restartClient(t, store, key)
	third, err := c2.Add(ctx, "dup-1", kw, "D1")
	if err != nil {
		t.Fatalf("restarted duplicate submit: %v", err)
	}
	if mustWire(t, third, key) != wFirst {
		t.Fatal("post-restart duplicate must still return the original token")
	}

	head, _ := store.GetHead(ctx, kw)
	if head.Seq != 2 || head.Secret != first.Head {
		t.Fatalf("duplicate must not advance the head: %+v", head)
	}
	if got := store.RecordCount(); got != 2 {
		t.Fatalf("exactly two records expected (base + one mutation), got %d", got)
	}

	q := mustQuery(t, c.Index(), wFirst)
	assertListed(t, q, []string{"D0", "D1"})
	if len(q.History) != 2 {
		t.Fatalf("chain must contain 2 links, got %d", len(q.History))
	}

	// Same request id with a different payload is a protocol conflict.
	if _, err := c.Add(ctx, "dup-1", kw, "D2"); !errors.Is(err, ErrRequestConflict) {
		t.Fatalf("reused request id with different doc: want ErrRequestConflict, got %v", err)
	}
}

func TestCommitMutationSameRequestIDAtStoreLevel(t *testing.T) {
	ctx := context.Background()
	store := NewMemoryStore()
	key := fixedTestKey()
	c, err := NewClient(store, WithClientTokenKey(key))
	if err != nil {
		t.Fatal(err)
	}
	tok, err := c.Add(ctx, "store-dup", Keyword("k"), "D")
	if err != nil {
		t.Fatal(err)
	}
	head, _ := store.GetHead(ctx, Keyword("k"))
	commit := MutationCommit{
		RequestID:   "store-dup",
		Fingerprint: Request{RequestID: "store-dup", Keyword: "k", Doc: "D", Op: OpAdd}.fingerprint(),
		TokenWire:   mustWire(t, tok, key),
		Expected:    &HeadState{}, // deliberately wrong expected? no: use actual
		NewHead:     head,
	}
	// First direct re-commit of the same request id must be reported duplicate.
	ir, dup, err := store.CommitMutation(ctx, commit)
	if err != nil || !dup {
		t.Fatalf("re-commit same intent: dup=%v err=%v", dup, err)
	}
	if ir.TokenWire != commit.TokenWire {
		t.Fatal("duplicate intent must return the stored record")
	}
}

// ----------------------------- concurrency / interleaving -----------------------------

func TestConcurrentSameRequestIDAcrossClientsDedupes(t *testing.T) {
	ctx := context.Background()
	store := NewMemoryStore()
	key := fixedTestKey()
	base := restartClient(t, store, key)
	t0, err := base.Add(ctx, "base", Keyword("conc-dup"), "D0")
	if err != nil {
		t.Fatal(err)
	}
	wBase := mustWire(t, t0, key)

	const n = 16
	var wg sync.WaitGroup
	tokens := make([]*Token, n)
	errs := make([]error, n)
	start := make(chan struct{})
	for i := 0; i < n; i++ {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			<-start
			cc := restartClient(t, store, key) // independent client/process
			tokens[i], errs[i] = cc.Add(ctx, "same-request", Keyword("conc-dup"), "DUP")
		}(i)
	}
	close(start)
	wg.Wait()

	for i, e := range errs {
		if e != nil {
			t.Fatalf("goroutine %d failed: %v", i, e)
		}
	}
	wantWire := mustWire(t, tokens[0], key)
	for i, tk := range tokens {
		if mustWire(t, tk, key) != wantWire {
			t.Fatalf("goroutine %d returned a different token; all duplicate submissions must converge", i)
		}
	}

	head, err := store.GetHead(ctx, Keyword("conc-dup"))
	if err != nil {
		t.Fatal(err)
	}
	if head.Seq != 2 || head.Secret != tokens[0].Head {
		t.Fatalf("same request id must commit exactly one new link: head=%+v", head)
	}
	reader, _ := NewIndex(store, WithTokenKey(key))
	q := mustQuery(t, reader, wantWire)
	assertListed(t, q, []string{"D0", "DUP"})
	if len(q.History) != 2 {
		t.Fatalf("reachable chain must be exactly base+dup (2 links), got %d", len(q.History))
	}
	// The base token is unaffected by the concurrent duplicate storm.
	qBase := mustQuery(t, reader, wBase)
	assertListed(t, qBase, []string{"D0"})
}

func TestConcurrentDistinctRequestsAcrossClientsAllCommit(t *testing.T) {
	ctx := context.Background()
	store := NewMemoryStore()
	key := fixedTestKey()
	seed := restartClient(t, store, key)
	if _, err := seed.Add(ctx, "seed", Keyword("conc-many"), "D0"); err != nil {
		t.Fatal(err)
	}

	const n = 12
	var wg sync.WaitGroup
	errs := make([]error, n)
	start := make(chan struct{})
	for i := 0; i < n; i++ {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			<-start
			cc := restartClient(t, store, key)
			reqID := fmt.Sprintf("req-%02d", i)
			doc := DocCode(fmt.Sprintf("D%02d", i+1))
			_, errs[i] = cc.Add(ctx, reqID, Keyword("conc-many"), doc)
		}(i)
	}
	close(start)
	wg.Wait()
	for i, e := range errs {
		if e != nil {
			t.Fatalf("concurrent request %d failed after retries: %v", i, e)
		}
	}

	reader, err := NewIndex(store, WithTokenKey(key))
	if err != nil {
		t.Fatal(err)
	}
	_, latestWire, err := reader.IssueToken(ctx, Keyword("conc-many"))
	if err != nil {
		t.Fatal(err)
	}
	q, err := reader.Query(ctx, latestWire)
	if err != nil {
		t.Fatalf("latest query must be complete: %v", err)
	}
	if !q.Complete {
		t.Fatalf("concurrent chain must traverse completely: %+v", q.Fault)
	}
	want := []string{"D0"}
	for i := 0; i < n; i++ {
		want = append(want, fmt.Sprintf("D%02d", i+1))
	}
	assertListed(t, q, want)
	if len(q.History) != n+1 {
		t.Fatalf("history length = %d, want %d (contiguous committed chain)", len(q.History), n+1)
	}
	// Sequence numbers must be exactly n+1 .. 1 with no gaps (Query enforces
	// contiguity; this makes the expectation explicit).
	for i, ds := range q.History {
		wantSeq := uint64(n + 1 - i)
		if ds.Seq != wantSeq {
			t.Fatalf("history[%d] seq = %d, want %d", i, ds.Seq, wantSeq)
		}
	}
}

func TestCASConflictRetryBuildsFreshLink(t *testing.T) {
	ctx := context.Background()
	mem := NewMemoryStore()
	flaky := &flakyCASStore{MemoryStore: mem}
	flaky.failFirst.Store(true)
	key := fixedTestKey()
	c, err := NewClient(flaky, WithClientTokenKey(key))
	if err != nil {
		t.Fatal(err)
	}
	t0, err := c.Add(ctx, "base", Keyword("cas-k"), "D0")
	if err != nil {
		t.Fatal(err)
	}
	t1, err := c.Add(ctx, "cas-req", Keyword("cas-k"), "D1")
	if err != nil {
		t.Fatalf("Submit must retry through injected head conflict: %v", err)
	}
	if t1.Seq != 2 {
		t.Fatalf("retried commit should be seq 2, got %d", t1.Seq)
	}
	head, _ := mem.GetHead(ctx, Keyword("cas-k"))
	if head.Secret != t1.Head {
		t.Fatal("committed head must be the retried link secret")
	}
	// Attempt 1 persisted an orphan record before its failed commit; attempt 2
	// persisted the reachable record; plus the base record.
	if got := mem.RecordCount(); got != 3 {
		t.Fatalf("record count = %d, want 3 (base + orphan + committed)", got)
	}
	q := mustQuery(t, c.Index(), mustWire(t, t1, key))
	assertListed(t, q, []string{"D0", "D1"})
	if len(q.History) != 2 {
		t.Fatalf("reachable chain must have 2 links, got %d", len(q.History))
	}
	_ = t0
}

func TestMultipleKeywordsInterleavedAreIsolated(t *testing.T) {
	ctx := context.Background()
	c, store, key := newTestClient(t)
	ix := c.Index()
	k1 := Keyword("keyword-alpha")
	k2 := Keyword("keyword-beta")

	// Interleave operations across two keywords on one client.
	ta1, _ := c.Add(ctx, "k1-1", k1, "A1")
	tb1, _ := c.Add(ctx, "k2-1", k2, "B1")
	ta2, _ := c.Add(ctx, "k1-2", k1, "A2")
	tb2, _ := c.Revoke(ctx, "k2-2", k2, "B1")
	ta3, _ := c.Revoke(ctx, "k1-3", k1, "A1")
	tb3, _ := c.Add(ctx, "k2-3", k2, "B2")

	qa := mustQuery(t, ix, mustWire(t, ta3, key))
	assertListed(t, qa, []string{"A2"})
	qb := mustQuery(t, ix, mustWire(t, tb3, key))
	assertListed(t, qb, []string{"B2"})

	// Old per-keyword checkpoints stay isolated.
	assertListed(t, mustQuery(t, ix, mustWire(t, ta1, key)), []string{"A1"})
	assertListed(t, mustQuery(t, ix, mustWire(t, tb1, key)), []string{"B1"})
	assertListed(t, mustQuery(t, ix, mustWire(t, ta2, key)), []string{"A1", "A2"})
	assertListed(t, mustQuery(t, ix, mustWire(t, tb2, key)), []string{}) // B1 revoked, B2 not yet added

	// The store holds records for both chains; keyword binding and independent
	// locations prevent cross-keyword traversal.
	if store.RecordCount() != 6 {
		t.Fatalf("want 6 records, got %d", store.RecordCount())
	}
}

// ----------------------------- validation -----------------------------

func TestRequestValidation(t *testing.T) {
	c, _, _ := newTestClient(t)
	ctx := context.Background()
	bad := []Request{
		{RequestID: "", Keyword: "k", Doc: "d", Op: OpAdd},
		{RequestID: "r", Keyword: "", Doc: "d", Op: OpAdd},
		{RequestID: "r", Keyword: "k", Doc: "", Op: OpAdd},
		{RequestID: "r", Keyword: "k", Doc: "d", Op: Op(99)},
	}
	for i, rq := range bad {
		if _, err := c.Submit(ctx, rq); err == nil {
			t.Fatalf("bad request %d must fail validation", i)
		}
	}
}

// ----------------------------- end-to-end narrative -----------------------------

// TestSimulation_ArchiveOutsourcingStory runs the full scenario from the task
// statement as one script: synthetic archive data, checkpoint tokens for the
// outsourcing party, power loss at both windows, duplicate submission, and the
// final old-vs-new query verification.
func TestSimulation_ArchiveOutsourcingStory(t *testing.T) {
	ctx := context.Background()
	store := NewMemoryStore()
	key := fixedTestKey()
	kw := Keyword("档案外包/合同关键词-2026")

	writer := restartClient(t, store, key)

	// Initial committed history: add C001, add C002, revoke C001.
	v1, err := writer.Add(ctx, "init-1", kw, "DOC-C001")
	if err != nil {
		t.Fatal(err)
	}
	v2, err := writer.Add(ctx, "init-2", kw, "DOC-C002")
	if err != nil {
		t.Fatal(err)
	}
	v3, err := writer.Revoke(ctx, "init-3", kw, "DOC-C001")
	if err != nil {
		t.Fatal(err)
	}
	wV1 := mustWire(t, v1, key)
	wV2 := mustWire(t, v2, key)
	wV3 := mustWire(t, v3, key)

	// The query service (which the outsourcing party talks to) is a separate
	// Index over the same durable store and service key.
	reader, err := NewIndex(store, WithTokenKey(key))
	if err != nil {
		t.Fatal(err)
	}

	// Checkpoint snapshots before any crash.
	assertListed(t, mustQuery(t, reader, wV1), []string{"DOC-C001"})
	assertListed(t, mustQuery(t, reader, wV2), []string{"DOC-C001", "DOC-C002"})
	assertListed(t, mustQuery(t, reader, wV3), []string{"DOC-C002"})

	// Power loss #1: before the new record is persisted.
	var preLoc [32]byte
	preCrash := restartClient(t, store, key, Hooks{BeforeRecordPersist: func(p PendingLink) error {
		preLoc = p.Location
		return fmt.Errorf("%w: pre-persist", ErrSimulatedPowerLoss)
	}})
	if _, err := preCrash.Add(ctx, "op-add-C003", kw, "DOC-C003"); !errors.Is(err, ErrSimulatedPowerLoss) {
		t.Fatalf("pre-persist crash not injected: %v", err)
	}
	if store.HasRecord(preLoc) {
		t.Fatal("pre-persist crash left a record")
	}
	writer = restartClient(t, store, key)
	v4, err := writer.Add(ctx, "op-add-C003", kw, "DOC-C003") // retry after reboot
	if err != nil {
		t.Fatal(err)
	}

	// Power loss #2: after the record is durable but before the head commit.
	var orphanLoc [32]byte
	postCrash := restartClient(t, store, key, Hooks{AfterRecordPersist: func(p PendingLink) error {
		orphanLoc = p.Location
		return fmt.Errorf("%w: post-persist", ErrSimulatedPowerLoss)
	}})
	if _, err := postCrash.Add(ctx, "op-add-C004", kw, "DOC-C004"); !errors.Is(err, ErrSimulatedPowerLoss) {
		t.Fatalf("post-persist crash not injected: %v", err)
	}
	if !store.HasRecord(orphanLoc) {
		t.Fatal("post-persist crash must leave the durable record")
	}
	writer = restartClient(t, store, key)
	v5, err := writer.Add(ctx, "op-add-C004", kw, "DOC-C004") // retry after reboot
	if err != nil {
		t.Fatal(err)
	}

	// Duplicate submission: the init-2 response was lost; the client retries
	// the same request id and must receive the original token with no new link.
	vDup, err := writer.Add(ctx, "init-2", kw, "DOC-C002")
	if err != nil {
		t.Fatal(err)
	}
	if mustWire(t, vDup, key) != wV2 {
		t.Fatal("duplicate init-2 submission must return the original checkpoint token")
	}

	_, wLatest, err := reader.IssueToken(ctx, kw)
	if err != nil {
		t.Fatal(err)
	}

	// Required verification: old tokens still correspond to the original
	// results despite all later writes, crashes, orphans and duplicates.
	assertListed(t, mustQuery(t, reader, wV1), []string{"DOC-C001"})
	assertListed(t, mustQuery(t, reader, wV2), []string{"DOC-C001", "DOC-C002"})
	assertListed(t, mustQuery(t, reader, wV3), []string{"DOC-C002"})

	// New query contains exactly the committed modifications:
	// C001 revoked (init-3), C002 present (init-2), C003 and C004 added by the
	// two recovered retries. The post-persist orphan and the duplicate created
	// no reachable link.
	latest := mustQuery(t, reader, wLatest)
	assertListed(t, latest, []string{"DOC-C002", "DOC-C003", "DOC-C004"})
	if len(latest.History) != 5 {
		t.Fatalf("latest chain must have exactly 5 committed links, got %d", len(latest.History))
	}
	wantSeqs := []DocState{
		{Doc: "DOC-C004", Op: OpAdd, Seq: 5},
		{Doc: "DOC-C003", Op: OpAdd, Seq: 4},
		{Doc: "DOC-C001", Op: OpRevoke, Seq: 3},
		{Doc: "DOC-C002", Op: OpAdd, Seq: 2},
		{Doc: "DOC-C001", Op: OpAdd, Seq: 1},
	}
	if !reflectDeepEqualDocStates(latest.History, wantSeqs) {
		t.Fatalf("latest history mismatch:\ngot  %+v\nwant %+v", latest.History, wantSeqs)
	}
	if latest.Token.Seq != 5 || latest.Token.Head != v5.Head {
		t.Fatal("latest token must point at the final committed head")
	}
	_ = v4
}

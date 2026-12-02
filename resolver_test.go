package minres

import (
	"errors"
	"fmt"
	"sync"
	"testing"
)

// fixture bundles a fresh synthetic world used by each test:
//
//	.                 server root-a
//	└─ com.           server com-a        (cut TTL 30)
//	   ├─ example.    server example-a    (cut TTL default 100)
//	   │  ├─ host.    server host-a       (cut TTL 20)
//	   │  └─ empty/   (no delegation; empty non-terminal path)
//	   └─ other.      server other-a
//	└─ net.           server net-a        (cut TTL 30)
//	   └─ target.     server target-a
type fixture struct {
	tree     *ZoneTree
	book     *AnswerBook
	auth     *Authority
	clock    *FakeClock
	resolver *Resolver

	root    *Zone
	com     *Zone
	net     *Zone
	example *Zone
	host    *Zone
	other   *Zone
	target  *Zone

	tables map[string]*ZoneAnswers
}

const defaultCutTTL = 100

func newFixture(t *testing.T) *fixture {
	t.Helper()

	root := &Zone{Name: MustParseName("."), ServerID: "root-a", DelegTTL: 30}
	com := &Zone{Name: MustParseName("com."), ServerID: "com-a"}
	net := &Zone{Name: MustParseName("net."), ServerID: "net-a", DelegTTL: 30}
	// example delegates host with a deliberately short cut TTL (20); cut TTL
	// is the delegating zone's choice, so it lives on example, not on host.
	example := &Zone{Name: MustParseName("example.com."), ServerID: "example-a", DelegTTL: 20}
	host := &Zone{Name: MustParseName("host.example.com."), ServerID: "host-a"}
	other := &Zone{Name: MustParseName("other.com."), ServerID: "other-a"}
	target := &Zone{Name: MustParseName("target.net."), ServerID: "target-a"}

	root.AddChild(com)
	root.AddChild(net)
	com.AddChild(example)
	com.AddChild(other)
	example.AddChild(host)
	net.AddChild(target)

	tree := NewZoneTree(root, defaultCutTTL)
	book := NewAnswerBook()
	auth := NewAuthority(tree, book)
	clock := NewFakeClock()
	res := NewResolver(auth, tree, clock)

	return &fixture{
		tree:     tree,
		book:     book,
		auth:     auth,
		clock:    clock,
		resolver: res,
		root:     root,
		com:      com,
		net:      net,
		example:  example,
		host:     host,
		other:    other,
		target:   target,
		tables:   make(map[string]*ZoneAnswers),
	}
}

// table returns the single preset table shared by all presets of one server,
// creating it on first use and registering it on the answer book.
func (f *fixture) table(serverID string) *ZoneAnswers {
	a, ok := f.tables[serverID]
	if !ok {
		a = NewZoneAnswers(serverID)
		f.tables[serverID] = a
		f.book.Add(a)
	}
	return a
}

// install registers a preset table on the shared answer book.
func (f *fixture) install(a *ZoneAnswers) { f.book.Add(a) }

func aRecord(name string, ttl int64, data string) Record {
	return Record{Name: MustParseName(name), Type: TypeA, TTL: ttl, Data: data}
}

func noDataPreset(serverID, name string, t RType, ttl int64) *ZoneAnswers {
	return NewZoneAnswers(serverID).Add(Preset{
		Name: MustParseName(name), Type: t, RCode: NoError, TTL: ttl,
	})
}

func nxPreset(serverID, name string, t RType, ttl int64) *ZoneAnswers {
	return NewZoneAnswers(serverID).Add(Preset{
		Name: MustParseName(name), Type: t, RCode: NXDomain, TTL: ttl,
	})
}

func answerPreset(serverID, name string, t RType, ttl int64, recs ...Record) *ZoneAnswers {
	return NewZoneAnswers(serverID).Add(Preset{
		Name: MustParseName(name), Type: t, RCode: NoError, Records: recs, TTL: ttl,
	})
}

func cnamePreset(serverID, name string, t RType, ttl int64, target string) *ZoneAnswers {
	return NewZoneAnswers(serverID).Add(Preset{
		Name: MustParseName(name), Type: t, Alias: MustParseName(target), TTL: ttl,
	})
}

// wantEvent is one expected (server, qname, qtype) observation.
type wantEvent struct {
	server string
	qname  string
	qtype  RType
}

func assertEvents(t *testing.T, got []QueryEvent, want []wantEvent) {
	t.Helper()
	if len(got) != len(want) {
		t.Fatalf("query count = %d, want %d\nobserved:\n%s", len(got), len(want), renderEvents(got))
	}
	for i, w := range want {
		g := got[i]
		if g.ServerID != w.server || g.QName.String() != w.qname || g.QType != w.qtype {
			t.Fatalf("event %d = (%s, %s, %s), want (%s, %s, %s)\nall observed:\n%s",
				i, g.ServerID, g.QName.String(), g.QType.String(),
				w.server, w.qname, w.qtype.String(), renderEvents(got))
		}
	}
}

func renderEvents(events []QueryEvent) string {
	s := ""
	for _, e := range events {
		s += fmt.Sprintf("  tick %d -> %s  %s %s\n", e.Tick, e.ServerID, e.QName.String(), e.QType.String())
	}
	if s == "" {
		return "  <none>"
	}
	return s
}

func assertNeverSees(t *testing.T, obs *Observer, serverID, forbiddenLabel string) {
	t.Helper()
	for _, e := range obs.ForServer(serverID) {
		for _, l := range e.QName.Labels() {
			if l == forbiddenLabel {
				t.Fatalf("server %q observed forbidden label %q in %s (type %s)",
					serverID, forbiddenLabel, e.QName.String(), e.QType.String())
			}
		}
	}
}

// TestMinimisedQuerySequence walks one full name and asserts every single
// query triple: parent zones see one-label NS probes, the final authority is
// the only server that sees the full name and the real type.
func TestMinimisedQuerySequence(t *testing.T) {
	f := newFixture(t)
	f.install(answerPreset("host-a", "www.host.example.com.", TypeA, 60,
		aRecord("www.host.example.com.", 60, "192.0.2.10")))

	res, err := f.resolver.Resolve(MustParseName("www.host.example.com."), TypeA)
	if err != nil {
		t.Fatalf("Resolve returned error: %v", err)
	}
	if len(res.Records) != 1 || res.Records[0].Data != "192.0.2.10" {
		t.Fatalf("unexpected records: %+v", res.Records)
	}

	assertEvents(t, f.resolver.Observer().Events(), []wantEvent{
		{"root-a", "com.", TypeNS},
		{"com-a", "example.com.", TypeNS},
		{"example-a", "host.example.com.", TypeNS},
		{"host-a", "www.host.example.com.", TypeA},
	})
}

// TestTwoNamesShareParentPrivacy is the headline privacy test: two names with
// different terminal labels but the same parent zone are resolved. The
// parent (and every ancestor) must never observe the leftmost host labels;
// each parent only sees the single label needed to find the next delegation.
func TestTwoNamesShareParentPrivacy(t *testing.T) {
	f := newFixture(t)
	host := f.table("host-a")
	host.Add(Preset{Name: MustParseName("www.host.example.com."), Type: TypeA, RCode: NoError,
		Records: []Record{aRecord("www.host.example.com.", 60, "192.0.2.11")}, TTL: 60})
	host.Add(Preset{Name: MustParseName("api.host.example.com."), Type: TypeA, RCode: NoError,
		Records: []Record{aRecord("api.host.example.com.", 60, "192.0.2.12")}, TTL: 60})

	for _, name := range []string{"www.host.example.com.", "api.host.example.com."} {
		if _, err := f.resolver.Resolve(MustParseName(name), TypeA); err != nil {
			t.Fatalf("Resolve(%s): %v", name, err)
		}
	}

	// Exact, ordered trace of everything that went onto the wire.
	assertEvents(t, f.resolver.Observer().Events(), []wantEvent{
		// first name: full cold descent
		{"root-a", "com.", TypeNS},
		{"com-a", "example.com.", TypeNS},
		{"example-a", "host.example.com.", TypeNS},
		{"host-a", "www.host.example.com.", TypeA},
		// second name: cached cuts mean only the terminal query is new
		{"host-a", "api.host.example.com.", TypeA},
	})

	// The two differing leaf labels must never reach any parent zone.
	for _, parent := range []string{"root-a", "com-a", "example-a"} {
		assertNeverSees(t, f.resolver.Observer(), parent, "www")
		assertNeverSees(t, f.resolver.Observer(), parent, "api")
	}

	// And the parents never see the real A question type at all.
	for _, e := range f.resolver.Observer().Events() {
		if e.ServerID != "host-a" && e.QType == TypeA {
			t.Fatalf("non-authoritative server %q saw terminal A query for %s",
				e.ServerID, e.QName.String())
		}
	}
}

// TestEmptyNonTerminalContinues covers a level that is only an empty node
// (no delegation in the tree). The resolver keeps descending inside the same
// zone without inventing a cut, and the authoritative zone still receives the
// full name and real type exactly once.
func TestEmptyNonTerminalContinues(t *testing.T) {
	f := newFixture(t)
	// "empty." and "leaf." exist only as names inside example.com: neither
	// label names a child delegation in the tree.
	f.install(nxPreset("example-a", "leaf.empty.example.com.", TypeA, 60))

	_, err := f.resolver.Resolve(MustParseName("leaf.empty.example.com."), TypeA)
	if !errors.Is(err, ErrNXDomain) {
		t.Fatalf("want ErrNXDOMAIN, got %v", err)
	}

	assertEvents(t, f.resolver.Observer().Events(), []wantEvent{
		{"root-a", "com.", TypeNS},
		{"com-a", "example.com.", TypeNS},
		// No delegation for "empty" or "leaf": no extra NS probes, no new
		// cuts. example.com stays authoritative and gets the real question.
		{"example-a", "leaf.empty.example.com.", TypeA},
	})

	// Only the two real cuts may be cached; nothing for the empty path.
	if f.resolver.Cache().Len() != 2 {
		t.Fatalf("cached cuts = %d, want 2 (empty node must not create a cut)",
			f.resolver.Cache().Len())
	}
	for _, n := range f.resolver.Cache().SnapshotZoneNames() {
		if n.String() == "empty.example.com." {
			t.Fatalf("empty non-terminal was cached as a delegation cut")
		}
	}
}

// TestCacheReuse proves a second resolution reuses trusted cuts and skips the
// ancestor queries entirely.
func TestCacheReuse(t *testing.T) {
	f := newFixture(t)
	host := f.table("host-a")
	host.Add(Preset{Name: MustParseName("www.host.example.com."), Type: TypeA, RCode: NoError,
		Records: []Record{aRecord("www.host.example.com.", 60, "192.0.2.21")}, TTL: 60})
	host.Add(Preset{Name: MustParseName("api.host.example.com."), Type: TypeA, RCode: NoError,
		Records: []Record{aRecord("api.host.example.com.", 60, "192.0.2.22")}, TTL: 60})

	if _, err := f.resolver.Resolve(MustParseName("www.host.example.com."), TypeA); err != nil {
		t.Fatal(err)
	}
	if f.resolver.Cache().Len() != 3 {
		t.Fatalf("cold resolve cached %d cuts, want 3", f.resolver.Cache().Len())
	}

	before := f.resolver.Observer().Count()
	if _, err := f.resolver.Resolve(MustParseName("api.host.example.com."), TypeA); err != nil {
		t.Fatal(err)
	}
	newEvents := f.resolver.Observer().Events()[before:]
	assertEvents(t, newEvents, []wantEvent{
		{"host-a", "api.host.example.com.", TypeA},
	})
}

// TestCutExpiryFallsBackToNearestAncestor advances a controllable clock so
// specific cuts expire and checks the resolver re-enters at the nearest
// still-trusted ancestor, evicting stale cuts and everything beneath them.
func TestCutExpiryFallsBackToNearestAncestor(t *testing.T) {
	f := newFixture(t)
	f.install(answerPreset("host-a", "www.host.example.com.", TypeA, 60,
		aRecord("www.host.example.com.", 60, "192.0.2.31")))

	if _, err := f.resolver.Resolve(MustParseName("www.host.example.com."), TypeA); err != nil {
		t.Fatal(err)
	}
	if f.resolver.Cache().Len() != 3 {
		t.Fatalf("want 3 cached cuts, got %d", f.resolver.Cache().Len())
	}

	// Cut TTLs as installed at tick 0: com=30, example=100, host=20.
	// At tick 25 only the host cut has expired; example and com are still
	// trusted, so the nearest trusted ancestor is example.com.
	f.clock.Advance(25)
	zone, _, ok := f.resolver.Cache().TrustedStart(MustParseName("www.host.example.com."))
	if !ok || zone.String() != "example.com." {
		t.Fatalf("trusted start at tick 25 = %q (ok=%v), want example.com.", zone, ok)
	}
	// Stale host cut and everything beneath it must have been evicted.
	for _, n := range f.resolver.Cache().SnapshotZoneNames() {
		if n.String() == "host.example.com." {
			t.Fatalf("stale host cut was not evicted; cache=%v", f.resolver.Cache().SnapshotZoneNames())
		}
	}

	before := f.resolver.Observer().Count()
	if _, err := f.resolver.Resolve(MustParseName("www.host.example.com."), TypeA); err != nil {
		t.Fatal(err)
	}
	// Re-enter at example.com: only the host cut is re-fetched, then the
	// terminal query. root/com are not re-asked.
	assertEvents(t, f.resolver.Observer().Events()[before:], []wantEvent{
		{"example-a", "host.example.com.", TypeNS},
		{"host-a", "www.host.example.com.", TypeA},
	})

	// The rebuilt host cut (tick 25, ttl 20) expires at 45 and com (tick 0,
	// ttl 30) expired at 30. At tick 200 every cut, including example (ttl
	// 100), is stale: the whole chain is rebuilt from the root.
	f.clock.Advance(175) // now at tick 200
	if _, _, ok := f.resolver.Cache().TrustedStart(MustParseName("www.host.example.com.")); ok {
		t.Fatal("all cuts should have expired")
	}
	before = f.resolver.Observer().Count()
	if _, err := f.resolver.Resolve(MustParseName("www.host.example.com."), TypeA); err != nil {
		t.Fatal(err)
	}
	assertEvents(t, f.resolver.Observer().Events()[before:], []wantEvent{
		{"root-a", "com.", TypeNS},
		{"com-a", "example.com.", TypeNS},
		{"example-a", "host.example.com.", TypeNS},
		{"host-a", "www.host.example.com.", TypeA},
	})
}

// TestCNAMERestartsFromAvailableDelegation points an authoritative answer at
// an alias living in a different tree (com -> net). The new name must restart
// minimised resolution from available delegations, and the target's parent
// zones must likewise only see minimised NS probes.
func TestCNAMERestartsFromAvailableDelegation(t *testing.T) {
	f := newFixture(t)
	f.install(cnamePreset("host-a", "alias.host.example.com.", TypeA, 60, "www.target.net."))
	f.install(answerPreset("target-a", "www.target.net.", TypeA, 60,
		aRecord("www.target.net.", 60, "198.51.100.7")))

	res, err := f.resolver.Resolve(MustParseName("alias.host.example.com."), TypeA)
	if err != nil {
		t.Fatalf("Resolve: %v", err)
	}
	if len(res.AliasChain) != 1 || res.AliasChain[0].String() != "www.target.net." {
		t.Fatalf("alias chain = %+v", res.AliasChain)
	}
	if len(res.Records) != 1 || res.Records[0].Data != "198.51.100.7" {
		t.Fatalf("final records = %+v", res.Records)
	}

	assertEvents(t, f.resolver.Observer().Events(), []wantEvent{
		// minimised descent in the com tree
		{"root-a", "com.", TypeNS},
		{"com-a", "example.com.", TypeNS},
		{"example-a", "host.example.com.", TypeNS},
		// full name + real type only at the first authority
		{"host-a", "alias.host.example.com.", TypeA},
		// alias restarts in the net tree from the available root cut
		{"root-a", "net.", TypeNS},
		{"net-a", "target.net.", TypeNS},
		// target authority gets full name + type
		{"target-a", "www.target.net.", TypeA},
	})

	// The net parent must never learn the leaf label from either tree.
	assertNeverSees(t, f.resolver.Observer(), "net-a", "www")
	assertNeverSees(t, f.resolver.Observer(), "net-a", "alias")
}

// TestCNAMELoopAndLimit exercises the defensive alias guards.
func TestCNAMELoopAndLimit(t *testing.T) {
	f := newFixture(t)
	host := f.table("host-a")
	host.Add(Preset{Name: MustParseName("a.host.example.com."), Type: TypeA,
		Alias: MustParseName("b.host.example.com."), TTL: 10})
	host.Add(Preset{Name: MustParseName("b.host.example.com."), Type: TypeA,
		Alias: MustParseName("a.host.example.com."), TTL: 10})

	_, err := f.resolver.Resolve(MustParseName("a.host.example.com."), TypeA)
	if !errors.Is(err, ErrCNAMELoop) {
		t.Fatalf("want ErrCNAMELoop, got %v", err)
	}
}

// TestNXDOMAINAndApex covers an authoritative NXDOMAIN reached by minimised
// probes, plus a query whose name is a zone apex itself (no NS probes at all).
func TestNXDOMAINAndApex(t *testing.T) {
	f := newFixture(t)
	f.install(nxPreset("host-a", "nope.host.example.com.", TypeA, 60))
	f.install(answerPreset("example-a", "example.com.", TypeSOA, 60,
		Record{Name: MustParseName("example.com."), Type: TypeSOA, TTL: 60, Data: "ns.example.com."}))

	if _, err := f.resolver.Resolve(MustParseName("nope.host.example.com."), TypeA); !errors.Is(err, ErrNXDomain) {
		t.Fatalf("want ErrNXDOMAIN, got %v", err)
	}
	apexRes, err := f.resolver.Resolve(MustParseName("example.com."), TypeSOA)
	if err != nil {
		t.Fatalf("apex resolve: %v", err)
	}
	if len(apexRes.Records) != 1 || apexRes.Records[0].Type != TypeSOA {
		t.Fatalf("apex records = %+v", apexRes.Records)
	}

	assertEvents(t, f.resolver.Observer().Events(), []wantEvent{
		// NXDOMAIN name still descends with one-label probes
		{"root-a", "com.", TypeNS},
		{"com-a", "example.com.", TypeNS},
		{"example-a", "host.example.com.", TypeNS},
		{"host-a", "nope.host.example.com.", TypeA},
		// apex name: authoritative zone queried directly, no descent
		{"example-a", "example.com.", TypeSOA},
	})
}

// TestNoData verifies an existing name lacking the requested type.
func TestNoData(t *testing.T) {
	f := newFixture(t)
	f.install(noDataPreset("host-a", "www.host.example.com.", TypeAAAA, 60))

	res, err := f.resolver.Resolve(MustParseName("www.host.example.com."), TypeAAAA)
	if !errors.Is(err, ErrNoData) {
		t.Fatalf("want ErrNoData, got %v", err)
	}
	if !res.NoData || len(res.Records) != 0 {
		t.Fatalf("unexpected result: %+v", res)
	}
	last := f.resolver.Observer().Events()[len(f.resolver.Observer().Events())-1]
	if last.ServerID != "host-a" || last.QType != TypeAAAA || last.QName.String() != "www.host.example.com." {
		t.Fatalf("terminal query was not minimised correctly: %+v", last)
	}
}

// TestInterleavedConcurrentResolutions fires several different leaf names in
// parallel through one resolver (interleaving). Each delegation cut must be
// learned at most once, every resolution must succeed, and parent zones must
// never observe any leaf host label.
func TestInterleavedConcurrentResolutions(t *testing.T) {
	f := newFixture(t)
	names := []string{
		"w1.host.example.com.",
		"w2.host.example.com.",
		"w3.host.example.com.",
	}
	answers := NewZoneAnswers("host-a")
	for _, n := range names {
		answers.Add(Preset{Name: MustParseName(n), Type: TypeA, RCode: NoError,
			Records: []Record{aRecord(n, 60, "203.0.113.1")}, TTL: 60})
	}
	f.install(answers)

	var wg sync.WaitGroup
	errs := make(chan error, len(names))
	for _, n := range names {
		wg.Add(1)
		go func(name string) {
			defer wg.Done()
			if _, err := f.resolver.Resolve(MustParseName(name), TypeA); err != nil {
				errs <- err
			}
		}(n)
	}
	wg.Wait()
	close(errs)
	for err := range errs {
		t.Fatalf("concurrent resolve failed: %v", err)
	}

	// Exactly one set of delegation cuts for the shared ancestry.
	if f.resolver.Cache().Len() != 3 {
		t.Fatalf("cached cuts = %d, want 3", f.resolver.Cache().Len())
	}

	// Each parent saw each minimised NS probe at most once despite the
	// interleaving.
	counts := map[string]int{}
	for _, e := range f.resolver.Observer().Events() {
		if e.QType == TypeNS {
			counts[e.ServerID+"|"+e.QName.String()]++
		}
	}
	for key, c := range counts {
		if c != 1 {
			t.Fatalf("NS probe %s sent %d times, want exactly 1", key, c)
		}
	}

	for _, parent := range []string{"root-a", "com-a", "example-a"} {
		for _, leaf := range []string{"w1", "w2", "w3"} {
			assertNeverSees(t, f.resolver.Observer(), parent, leaf)
		}
	}
}

// TestMisconfiguredAuthoritySurfaced ensures a missing preset is reported
// rather than silently swallowed.
func TestMisconfiguredAuthoritySurfaced(t *testing.T) {
	f := newFixture(t)
	_, err := f.resolver.Resolve(MustParseName("www.host.example.com."), TypeA)
	if !errors.Is(err, ErrMisconfiguredAuthority) {
		t.Fatalf("want ErrMisconfiguredAuthority, got %v", err)
	}
}

// TestNameBasics locks in the small name algebra used throughout.
func TestNameBasics(t *testing.T) {
	root := MustParseName(".")
	if !root.IsRoot() || root.String() != "." {
		t.Fatalf("root rendering wrong: %q", root.String())
	}
	n := MustParseName("WWW.Example.COM.")
	if n.String() != "www.example.com." {
		t.Fatalf("case folding failed: %q", n.String())
	}
	ex := MustParseName("example.com.")
	rel, err := ex.RelativeLabels(n)
	if err != nil || len(rel) != 1 || rel[0] != "www" {
		t.Fatalf("relative labels = %v, err=%v", rel, err)
	}
	if !ex.IsSuffixOf(n) || n.IsSuffixOf(ex) {
		t.Fatal("suffix relation wrong")
	}
	parent, _ := n.Parent()
	if parent.String() != "example.com." {
		t.Fatalf("parent = %q", parent.String())
	}
	if _, err := root.Parent(); err == nil {
		t.Fatal("root parent should error")
	}
	if _, err := ParseName("a..com."); err == nil {
		t.Fatal("empty label should be rejected")
	}
}

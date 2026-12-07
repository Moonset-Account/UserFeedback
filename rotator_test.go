package pseudorot

import (
	"bytes"
	"crypto/hmac"
	"crypto/sha256"
	"errors"
	"fmt"
	"reflect"
	"sort"
	"sync"
	"testing"
	"time"
)

// ---------- test helpers ----------

func mustKey(t *testing.T, seed byte) []byte {
	t.Helper()
	k := make([]byte, MinKeyLen)
	for i := range k {
		k[i] = seed
	}
	return k
}

func newTestIssuer(t *testing.T, groups ...string) *Issuer {
	t.Helper()
	iss := NewIssuer()
	for i, g := range groups {
		if err := iss.AddGroup([]byte(g), mustKey(t, byte(0xA0+i))); err != nil {
			t.Fatalf("AddGroup(%q): %v", g, err)
		}
	}
	return iss
}

func mustRegister(t *testing.T, iss *Issuer, tenant, subject string) {
	t.Helper()
	if err := iss.RegisterIdentity([]byte(tenant), []byte(subject)); err != nil {
		t.Fatalf("RegisterIdentity(%q,%q): %v", tenant, subject, err)
	}
}

func mustAttach(t *testing.T, iss *Issuer, sys, group string) {
	t.Helper()
	if err := iss.AttachSystem([]byte(sys), []byte(group)); err != nil {
		t.Fatalf("AttachSystem(%q,%q): %v", sys, group, err)
	}
}

func mustConfirm(t *testing.T, iss *Issuer, group string, rid uint64) *ConfirmResult {
	t.Helper()
	res, err := iss.Confirm([]byte(group), rid)
	if err != nil {
		t.Fatalf("Confirm(%q,%d): %v", group, rid, err)
	}
	return res
}

func mustPrimary(t *testing.T, iss *Issuer, group, tenant, subject string) []byte {
	t.Helper()
	p, err := iss.PrimaryPseudonym([]byte(group), []byte(tenant), []byte(subject))
	if err != nil {
		t.Fatalf("PrimaryPseudonym: %v", err)
	}
	return p
}

func wantErrIs(t *testing.T, err error, target error) {
	t.Helper()
	if !errors.Is(err, target) {
		t.Fatalf("error = %v, want errors.Is %v", err, target)
	}
}

// ---------- 1. tuple encoding is unambiguous ----------

func TestLengthPrefixedEncodingUnambiguous(t *testing.T) {
	// Different field tuples must produce different encodings, including
	// pairs whose naive concatenation ("ab"+"c" vs "a"+"bc") collides.
	// ("",nil) and ("","") are the same tuple and must stay equal.
	pairs := []struct {
		a, b, c, d []byte
	}{
		{[]byte("ab"), []byte("c"), []byte("a"), []byte("bc")},
		{[]byte(""), []byte("x"), []byte("x"), []byte("")},
		{[]byte("abc"), nil, []byte("ab"), []byte("c")},
	}
	for _, tc := range pairs {
		enc := encodeTuple(tc.a, tc.b)
		enc2 := encodeTuple(tc.c, tc.d)
		if bytes.Equal(enc, enc2) {
			t.Fatalf("ambiguous encoding: %q/%q == %q/%q", tc.a, tc.b, tc.c, tc.d)
		}
	}

	// Semantically identical tuples (empty slice vs nil) stay identical.
	if !bytes.Equal(encodeTuple(nil, []byte("z")), encodeTuple([]byte{}, []byte("z"))) {
		t.Fatal("nil and empty fields must encode identically")
	}

	// Round-trip sanity: lengths decode back exactly.
	enc := encodeTuple([]byte("g"), []byte("tenant-x"), []byte("subject-y"))
	if len(enc) != 8*3+len("g")+len("tenant-x")+len("subject-y") {
		t.Fatalf("encoded length %d unexpected", len(enc))
	}
	n0 := uint64FromBE(enc[0:8])
	if n0 != 1 {
		t.Fatalf("first field length = %d, want 1", n0)
	}
}

func uint64FromBE(b []byte) uint64 {
	var v uint64
	for _, x := range b {
		v = v<<8 | uint64(x)
	}
	return v
}

// ---------- 2. derivation determinism, length and domain separation ----------

func TestDerivePseudonymProperties(t *testing.T) {
	key := mustKey(t, 1)
	gid, tenant, subject := []byte("grp"), []byte("ten"), []byte("sub")

	p1 := derivePseudonym(key, gid, tenant, subject, 0)
	p2 := derivePseudonym(key, gid, tenant, subject, 0)
	if !bytes.Equal(p1, p2) {
		t.Fatal("derivation not deterministic")
	}
	if len(p1) != PseudonymLen {
		t.Fatalf("pseudonym length = %d, want %d", len(p1), PseudonymLen)
	}

	// Every input dimension changes the output.
	variants := [][][]byte{
		{mustKey(t, 2), gid, tenant, subject},  // different key
		{key, []byte("grp2"), tenant, subject}, // different group
		{key, gid, []byte("ten2"), subject},    // different tenant
		{key, gid, tenant, []byte("sub2")},     // different subject
	}
	for i, v := range variants {
		got := derivePseudonym(v[0], v[1], v[2], v[3], 0)
		if bytes.Equal(got, p1) {
			t.Fatalf("variant %d collided with base pseudonym", i)
		}
	}
	// Different versions must differ (rotation actually changes names).
	if bytes.Equal(p1, derivePseudonym(key, gid, tenant, subject, 1)) {
		t.Fatal("version 0 and version 1 pseudonyms are equal")
	}

	// HMAC golden value fixes the derivation contract.
	golden := derivePseudonym(key, gid, tenant, subject, 0)
	mac := hmac.New(sha256.New, key)
	mac.Write(manualInput(gid, tenant, subject, 0))
	if !hmac.Equal(golden, mac.Sum(nil)) {
		t.Fatal("derivation does not match documented HMAC input layout")
	}
}

func manualInput(gid, tenant, subject []byte, v uint64) []byte {
	buf := []byte{domainPseudonym}
	buf = encodeField(buf, gid)
	buf = encodeField(buf, tenant)
	buf = encodeField(buf, subject)
	var vb [8]byte
	for i := 7; i >= 0; i-- {
		vb[i] = byte(v)
		v >>= 8
	}
	return append(buf, vb[:]...)
}

// ---------- 3. normal two-phase rotation flow ----------

func TestNormalRotationFlow(t *testing.T) {
	iss := newTestIssuer(t, "g1", "g2")
	mustRegister(t, iss, "t1", "alice")
	mustRegister(t, iss, "t1", "bob")
	mustAttach(t, iss, "sys-a", "g1")
	mustAttach(t, iss, "sys-b", "g2")

	v0a := mustPrimary(t, iss, "g1", "t1", "alice")
	v0b := mustPrimary(t, iss, "g2", "t1", "alice")
	if bytes.Equal(v0a, v0b) {
		t.Fatal("pseudonyms of different groups must differ")
	}

	rid, err := iss.BeginRotation(time.Unix(100, 0))
	if err != nil {
		t.Fatalf("BeginRotation: %v", err)
	}
	if rid != 1 {
		t.Fatalf("first rotation id = %d, want 1", rid)
	}

	// Before confirmation the primary is unchanged.
	if !bytes.Equal(mustPrimary(t, iss, "g1", "t1", "alice"), v0a) {
		t.Fatal("primary changed before confirmation")
	}

	// Pre-generated candidate is already available and stable.
	cand, err := iss.RotationPseudonym([]byte("g1"), []byte("t1"), []byte("alice"), rid)
	if err != nil {
		t.Fatalf("RotationPseudonym: %v", err)
	}
	cand2, _ := iss.RotationPseudonym([]byte("g1"), []byte("t1"), []byte("alice"), rid)
	if !hmac.Equal(cand, cand2) {
		t.Fatal("pre-generated candidate not stable")
	}
	if bytes.Equal(cand, v0a) {
		t.Fatal("successor pseudonym equals current primary")
	}

	// g1 confirms: only g1 moves. g2 stays on version 0.
	res := mustConfirm(t, iss, "g1", rid)
	if !res.Applied || res.Stale || res.Idempotent || res.PrimaryVersion != 1 {
		t.Fatalf("unexpected confirm result: %+v", res)
	}
	if v, _ := iss.PrimaryVersion([]byte("g1")); v != 1 {
		t.Fatalf("g1 version = %d, want 1", v)
	}
	if v, _ := iss.PrimaryVersion([]byte("g2")); v != 0 {
		t.Fatalf("g2 version = %d, want 0 (unconfirmed group must not move)", v)
	}
	if !bytes.Equal(mustPrimary(t, iss, "g1", "t1", "alice"), cand) {
		t.Fatal("primary is not the pre-generated candidate after confirm")
	}

	// g2 confirms the same rotation afterwards.
	res2 := mustConfirm(t, iss, "g2", rid)
	if !res2.Applied || res2.PrimaryVersion != 1 {
		t.Fatalf("unexpected g2 confirm result: %+v", res2)
	}

	// Migration list of sys-a contains only g1 entries (one per identity).
	list, err := iss.MigrationList([]byte("sys-a"))
	if err != nil {
		t.Fatalf("MigrationList: %v", err)
	}
	if len(list) != 2 {
		t.Fatalf("sys-a migration entries = %d, want 2", len(list))
	}
	keys := []string{}
	for _, e := range list {
		if e.RotationID != rid || e.FromVersion != 0 || e.ToVersion != 1 {
			t.Fatalf("unexpected entry versions: %+v", e)
		}
		if !hmac.Equal(e.OldPseudonym, derivePseudonym(
			iss.groups["g1"].key, []byte("g1"), e.Tenant, e.Subject, 0)) {
			t.Fatal("old pseudonym mismatch")
		}
		keys = append(keys, string(e.Tenant)+"/"+string(e.Subject))
	}
	sort.Strings(keys)
	if !reflect.DeepEqual(keys, []string{"t1/alice", "t1/bob"}) {
		t.Fatalf("migration identities = %v", keys)
	}

	// sys-b never sees g1's mapping.
	listB, _ := iss.MigrationList([]byte("sys-b"))
	for _, e := range listB {
		if bytes.Equal(e.NewPseudonym, list[0].NewPseudonym) {
			t.Fatal("group isolation broken: g2 system received g1 pseudonym")
		}
	}
}

// ---------- 4. interleaved rotations; stale confirmation cannot roll back ----------

func TestInterleavedRotations(t *testing.T) {
	iss := newTestIssuer(t, "g1")
	mustRegister(t, iss, "t", "u1")
	mustAttach(t, iss, "sys-a", "g1")

	r1, err := iss.BeginRotation(time.Unix(1, 0))
	if err != nil {
		t.Fatal(err)
	}
	r2, err := iss.BeginRotation(time.Unix(2, 0))
	if err != nil {
		t.Fatal(err)
	}
	if r1 == r2 {
		t.Fatal("rotation ids must be unique")
	}

	pending, err := iss.PendingRotations([]byte("g1"))
	if err != nil {
		t.Fatal(err)
	}
	if !reflect.DeepEqual(pending, []uint64{r1, r2}) {
		t.Fatalf("pending = %v, want [%d %d]", pending, r1, r2)
	}

	// Confirm the newer rotation first.
	resNew := mustConfirm(t, iss, "g1", r2)
	if !resNew.Applied || resNew.PrimaryVersion != 1 {
		t.Fatalf("newer rotation confirm: %+v", resNew)
	}
	primaryAfterNew := mustPrimary(t, iss, "g1", "t", "u1")

	// The old rotation now arrives late: it must be stale and must not
	// move the primary version backwards.
	resOld, err := iss.Confirm([]byte("g1"), r1)
	if err != nil {
		t.Fatalf("late confirm returned error: %v", err)
	}
	if resOld.Applied || !resOld.Stale || resOld.PrimaryVersion != 1 {
		t.Fatalf("late confirm result = %+v, want stale no-op at version 1", resOld)
	}
	if !bytes.Equal(mustPrimary(t, iss, "g1", "t", "u1"), primaryAfterNew) {
		t.Fatal("stale confirmation rolled the primary pseudonym back")
	}

	// Only r2 produced a migration entry; r1 was never applied.
	list, _ := iss.MigrationList([]byte("sys-a"))
	if len(list) != 1 || list[0].RotationID != r2 {
		t.Fatalf("migration list = %+v, want only rotation %d", list, r2)
	}

	// A third rotation pre-generated after the version moved targets v2
	// and applies cleanly.
	r3, err := iss.BeginRotation(time.Unix(3, 0))
	if err != nil {
		t.Fatal(err)
	}
	res3 := mustConfirm(t, iss, "g1", r3)
	if !res3.Applied || res3.PrimaryVersion != 2 {
		t.Fatalf("r3 confirm = %+v", res3)
	}

	// Re-confirming r1 again is still stale and still harmless.
	resOldAgain, _ := iss.Confirm([]byte("g1"), r1)
	if resOldAgain.Applied || !resOldAgain.Stale {
		t.Fatalf("repeated stale confirm = %+v", resOldAgain)
	}
	if v, _ := iss.PrimaryVersion([]byte("g1")); v != 2 {
		t.Fatalf("version = %d, want 2", v)
	}
}

// ---------- 5. idempotent confirmation import ----------

func TestIdempotentConfirmationImport(t *testing.T) {
	iss := newTestIssuer(t, "g1", "g2")
	mustRegister(t, iss, "t", "u1")
	mustAttach(t, iss, "sys-a", "g1")

	rid, err := iss.BeginRotation(time.Unix(1, 0))
	if err != nil {
		t.Fatal(err)
	}

	conf, err := iss.ExportConfirmation([]byte("g1"), rid)
	if err != nil {
		t.Fatalf("ExportConfirmation: %v", err)
	}
	if len(conf.Token) == 0 {
		t.Fatal("empty confirmation token")
	}
	// Exporting again yields an identical token (deterministic).
	conf2, _ := iss.ExportConfirmation([]byte("g1"), rid)
	if !bytes.Equal(conf.Token, conf2.Token) {
		t.Fatal("confirmation token not deterministic")
	}

	first, err := iss.ImportConfirmation(conf)
	if err != nil {
		t.Fatalf("first import: %v", err)
	}
	if !first.Applied || first.Idempotent || first.PrimaryVersion != 1 {
		t.Fatalf("first import = %+v", first)
	}
	primary1 := mustPrimary(t, iss, "g1", "t", "u1")
	list1, _ := iss.MigrationList([]byte("sys-a"))

	// Re-import the exact same record.
	second, err := iss.ImportConfirmation(conf)
	if err != nil {
		t.Fatalf("second import: %v", err)
	}
	if !second.Applied || !second.Idempotent || second.PrimaryVersion != 1 {
		t.Fatalf("second import = %+v, want idempotent", second)
	}
	third, err := iss.ImportConfirmation(Confirmation{
		GroupID:    append([]byte(nil), conf.GroupID...),
		RotationID: conf.RotationID,
		Token:      append([]byte(nil), conf.Token...),
	})
	if err != nil {
		t.Fatalf("third import: %v", err)
	}
	if !third.Idempotent {
		t.Fatalf("third import = %+v", third)
	}

	// State is byte-identical: same primary, no duplicated history.
	if !bytes.Equal(mustPrimary(t, iss, "g1", "t", "u1"), primary1) {
		t.Fatal("primary changed on repeated import")
	}
	list2, _ := iss.MigrationList([]byte("sys-a"))
	if len(list2) != len(list1) {
		t.Fatalf("history grew on repeated import: %d -> %d", len(list1), len(list2))
	}
	if v, _ := iss.PrimaryVersion([]byte("g1")); v != 1 {
		t.Fatalf("version = %d, want 1", v)
	}

	// The other group's identical confirmation is independently valid.
	confG2, _ := iss.ExportConfirmation([]byte("g2"), rid)
	resG2, err := iss.ImportConfirmation(confG2)
	if err != nil {
		t.Fatalf("g2 import: %v", err)
	}
	if !resG2.Applied || resG2.Idempotent {
		t.Fatalf("g2 import = %+v", resG2)
	}
}

// ---------- 6. migration scoping and group split ----------

func TestMigrationScopingAndSplit(t *testing.T) {
	iss := newTestIssuer(t, "old")
	mustRegister(t, iss, "t", "u1")
	mustAttach(t, iss, "stayer", "old")
	mustAttach(t, iss, "mover", "old")

	// Rotation #1 while both systems are in the original group.
	r1, err := iss.BeginRotation(time.Unix(1, 0))
	if err != nil {
		t.Fatal(err)
	}
	mustConfirm(t, iss, "old", r1)

	// Split: mover goes to a brand-new group with a fresh key.
	if err := iss.SplitGroup(
		[]byte("old"), []byte("spin"), mustKey(t, 0x55),
		[]byte("mover"),
	); err != nil {
		t.Fatalf("SplitGroup: %v", err)
	}

	// The mover must not receive the original group's history.
	moverList, err := iss.MigrationList([]byte("mover"))
	if err != nil {
		t.Fatalf("mover MigrationList: %v", err)
	}
	if len(moverList) != 0 {
		t.Fatalf("mover got %d historical mappings from the original group", len(moverList))
	}
	// The stayer keeps full history.
	stayerList, _ := iss.MigrationList([]byte("stayer"))
	if len(stayerList) != 1 || stayerList[0].RotationID != r1 {
		t.Fatalf("stayer list = %+v, want rotation %d", stayerList, r1)
	}

	// The new group starts at version 0 with its own key: its v0
	// pseudonym differs from the old group's v0 pseudonym.
	oldV0, _ := iss.PseudonymAt([]byte("old"), []byte("t"), []byte("u1"), 0)
	spinV0 := mustPrimary(t, iss, "spin", "t", "u1")
	if bytes.Equal(oldV0, spinV0) {
		t.Fatal("split group pseudonym equals original group pseudonym")
	}
	if v, _ := iss.PrimaryVersion([]byte("spin")); v != 0 {
		t.Fatalf("spin version = %d, want 0", v)
	}

	// Rotation #2 after the split touches both groups.
	r2, err := iss.BeginRotation(time.Unix(2, 0))
	if err != nil {
		t.Fatal(err)
	}
	mustConfirm(t, iss, "old", r2)
	mustConfirm(t, iss, "spin", r2)

	// Mover now sees only the post-split mapping.
	moverList, _ = iss.MigrationList([]byte("mover"))
	if len(moverList) != 1 || moverList[0].RotationID != r2 ||
		moverList[0].FromVersion != 0 || moverList[0].ToVersion != 1 {
		t.Fatalf("mover post-split list = %+v", moverList)
	}
	// Stayer sees the complete history.
	stayerList, _ = iss.MigrationList([]byte("stayer"))
	if len(stayerList) != 2 ||
		stayerList[0].RotationID != r1 || stayerList[1].RotationID != r2 {
		t.Fatalf("stayer list = %+v, want rotations %d,%d", stayerList, r1, r2)
	}

	// A brand-new system attached to the old group mid-life also gets no
	// pre-join history.
	mustAttach(t, iss, "latecomer", "old")
	r3, err := iss.BeginRotation(time.Unix(3, 0))
	if err != nil {
		t.Fatal(err)
	}
	mustConfirm(t, iss, "old", r3)
	late, err := iss.MigrationList([]byte("latecomer"))
	if err != nil {
		t.Fatal(err)
	}
	if len(late) != 1 || late[0].RotationID != r3 {
		t.Fatalf("latecomer list = %+v, want only rotation %d", late, r3)
	}
}

// ---------- 7. token tampering is rejected ----------

func TestImportTamperedToken(t *testing.T) {
	iss := newTestIssuer(t, "g1", "g2")
	mustRegister(t, iss, "t", "u1")
	rid, err := iss.BeginRotation(time.Unix(1, 0))
	if err != nil {
		t.Fatal(err)
	}
	conf, err := iss.ExportConfirmation([]byte("g1"), rid)
	if err != nil {
		t.Fatal(err)
	}

	// Flip a byte inside the group-id payload (after the 8-byte length
	// prefix) so the token stays structurally valid but fails the MAC.
	tampered := append([]byte(nil), conf.Token...)
	tampered[8] ^= 0xFF
	if _, err := iss.ImportConfirmation(Confirmation{
		GroupID: conf.GroupID, RotationID: rid, Token: tampered,
	}); !errors.Is(err, ErrTokenAuth) {
		t.Fatalf("body tamper err = %v, want ErrTokenAuth", err)
	}

	// Corrupting the length prefix itself makes the token unparseable.
	badPrefix := append([]byte(nil), conf.Token...)
	badPrefix[0] ^= 0xFF
	if _, err := iss.ImportConfirmation(Confirmation{
		GroupID: conf.GroupID, RotationID: rid, Token: badPrefix,
	}); !errors.Is(err, ErrInvalidToken) {
		t.Fatalf("prefix tamper err = %v, want ErrInvalidToken", err)
	}

	// Flip a byte inside the MAC tag.
	tamperedTag := append([]byte(nil), conf.Token...)
	tamperedTag[len(tamperedTag)-1] ^= 0x01
	if _, err := iss.ImportConfirmation(Confirmation{
		GroupID: conf.GroupID, RotationID: rid, Token: tamperedTag,
	}); !errors.Is(err, ErrTokenAuth) {
		t.Fatalf("tag tamper err = %v, want ErrTokenAuth", err)
	}

	// Replay g1's valid token under g2's envelope: key mismatch.
	if _, err := iss.ImportConfirmation(Confirmation{
		GroupID: []byte("g2"), RotationID: rid, Token: conf.Token,
	}); !errors.Is(err, ErrTokenAuth) {
		t.Fatalf("cross-group replay err = %v, want ErrTokenAuth", err)
	}

	// Rotation id mismatch between envelope and body.
	if _, err := iss.ImportConfirmation(Confirmation{
		GroupID: conf.GroupID, RotationID: rid + 99, Token: conf.Token,
	}); !errors.Is(err, ErrTokenAuth) {
		t.Fatalf("id mismatch err = %v, want ErrTokenAuth", err)
	}

	// Truncated garbage.
	if _, err := iss.ImportConfirmation(Confirmation{
		GroupID: conf.GroupID, RotationID: rid, Token: []byte("short"),
	}); !errors.Is(err, ErrInvalidToken) {
		t.Fatalf("truncated token err = %v, want ErrInvalidToken", err)
	}

	// State untouched by all failed imports.
	if v, _ := iss.PrimaryVersion([]byte("g1")); v != 0 {
		t.Fatalf("g1 version = %d after failed imports, want 0", v)
	}
}

// ---------- 8. boundary and error cases ----------

func TestBoundaryErrors(t *testing.T) {
	iss := NewIssuer()

	wantErrIs(t, iss.AddGroup(nil, mustKey(t, 1)), ErrEmptyGroupID)
	wantErrIs(t, iss.AddGroup([]byte("g"), make([]byte, MinKeyLen-1)), ErrKeyTooShort)

	if err := iss.AddGroup([]byte("g1"), mustKey(t, 1)); err != nil {
		t.Fatal(err)
	}
	wantErrIs(t, iss.AddGroup([]byte("g1"), mustKey(t, 2)), ErrGroupExists)

	// Rotation requires groups and identities.
	_, err := iss.BeginRotation(time.Now())
	wantErrIs(t, err, ErrNoIdentities)

	iss2 := NewIssuer()
	mustRegister(t, iss2, "t", "u")
	_, err = iss2.BeginRotation(time.Now())
	wantErrIs(t, err, ErrNoGroups)

	// System attachment rules.
	wantErrIs(t, iss.AttachSystem(nil, []byte("g1")), ErrEmptySystemID)
	wantErrIs(t, iss.AttachSystem([]byte("s"), []byte("nope")), ErrUnknownGroup)
	mustAttach(t, iss, "s1", "g1")
	wantErrIs(t, iss.AttachSystem([]byte("s1"), []byte("g1")), ErrSystemInGroup)

	// Unknown groups/systems/rotations.
	_, err = iss.PrimaryPseudonym([]byte("nope"), []byte("t"), []byte("u"))
	wantErrIs(t, err, ErrUnknownGroup)
	_, err = iss.MigrationList([]byte("ghost"))
	wantErrIs(t, err, ErrUnknownSystem)
	_, err = iss.Confirm([]byte("g1"), 4242)
	wantErrIs(t, err, ErrUnknownRotation)
	_, err = iss.ExportConfirmation([]byte("g1"), 4242)
	wantErrIs(t, err, ErrUnknownRotation)

	// Split validation.
	wantErrIs(t, iss.SplitGroup([]byte("ghost"), []byte("new"), mustKey(t, 3), []byte("s1")),
		ErrUnknownGroup)
	wantErrIs(t, iss.SplitGroup([]byte("g1"), []byte("g1"), mustKey(t, 3), []byte("s1")),
		ErrGroupExists)
	if err := iss.SplitGroup([]byte("g1"), []byte("new"), mustKey(t, 3), []byte("ghost")); !errors.Is(err, ErrUnknownSystem) {
		t.Fatalf("split unknown system err = %v", err)
	}
}

// ---------- 9. pre-generation freezes the identity set ----------

func TestPreGenerationFreezesIdentitySet(t *testing.T) {
	iss := newTestIssuer(t, "g1")
	mustRegister(t, iss, "t", "early")
	mustAttach(t, iss, "sys-a", "g1")

	rid, err := iss.BeginRotation(time.Unix(1, 0))
	if err != nil {
		t.Fatal(err)
	}

	// An identity registered after pre-generation is not part of the
	// rotation and has no successor candidate.
	mustRegister(t, iss, "t", "late")
	if _, err := iss.RotationPseudonym(
		[]byte("g1"), []byte("t"), []byte("late"), rid,
	); !errors.Is(err, ErrUnknownIdentity) {
		t.Fatalf("late identity candidate err = %v, want ErrUnknownIdentity", err)
	}

	mustConfirm(t, iss, "g1", rid)

	// The applied rotation carries only the frozen identity set.
	list, _ := iss.MigrationList([]byte("sys-a"))
	if len(list) != 1 || string(list[0].Subject) != "early" {
		t.Fatalf("migration list = %+v, want only the pre-registered identity", list)
	}

	// The late identity still derives normally at the new primary version.
	p, err := iss.PrimaryPseudonym([]byte("g1"), []byte("t"), []byte("late"))
	if err != nil || len(p) != PseudonymLen {
		t.Fatalf("late identity primary: p=%x err=%v", p, err)
	}
}

// ---------- 10. duplicate registration is a no-op ----------

func TestDuplicateRegistration(t *testing.T) {
	iss := newTestIssuer(t, "g1")
	mustRegister(t, iss, "t", "u")
	if err := iss.RegisterIdentity([]byte("t"), []byte("u")); err != nil {
		t.Fatalf("duplicate register: %v", err)
	}
	rid, err := iss.BeginRotation(time.Unix(1, 0))
	if err != nil {
		t.Fatal(err)
	}
	mustConfirm(t, iss, "g1", rid)
	// Only one identity participated, so only one migration entry.
	g := iss.groups["g1"]
	if len(g.history) != 1 {
		t.Fatalf("history entries = %d, want 1", len(g.history))
	}
}

// ---------- 11. returned byte slices are independent copies ----------

func TestReturnedSlicesAreCopies(t *testing.T) {
	iss := newTestIssuer(t, "g1")
	mustRegister(t, iss, "t", "u")
	mustAttach(t, iss, "s1", "g1")
	rid, _ := iss.BeginRotation(time.Unix(1, 0))
	mustConfirm(t, iss, "g1", rid)

	p, _ := iss.PrimaryPseudonym([]byte("g1"), []byte("t"), []byte("u"))
	p[0] ^= 0xFF
	list, _ := iss.MigrationList([]byte("s1"))
	if bytes.Equal(list[0].NewPseudonym, p) {
		t.Fatal("mutating a returned pseudonym mutated issuer state")
	}
	list[0].Tenant[0] = 'X'
	again, _ := iss.MigrationList([]byte("s1"))
	if string(again[0].Tenant) != "t" {
		t.Fatal("mutating a returned entry mutated issuer state")
	}
}

// ---------- 12. concurrent confirmations preserve the version invariant ----------

func TestConcurrentConfirmations(t *testing.T) {
	iss := newTestIssuer(t, "g1")
	mustRegister(t, iss, "t", "u")

	const n = 8
	ids := make([]uint64, n)
	for i := 0; i < n; i++ {
		rid, err := iss.BeginRotation(time.Unix(int64(i+1), 0))
		if err != nil {
			t.Fatal(err)
		}
		ids[i] = rid
	}

	var wg sync.WaitGroup
	for _, rid := range ids {
		wg.Add(1)
		go func(id uint64) {
			defer wg.Done()
			res, err := iss.Confirm([]byte("g1"), id)
			if err != nil {
				t.Errorf("confirm %d: %v", id, err)
				return
			}
			// Every reported version is a legal monotonic value.
			if res.PrimaryVersion > n {
				t.Errorf("illegal version %d", res.PrimaryVersion)
			}
		}(rid)
	}
	wg.Wait()

	// Exactly one rotation applied (the one that was pending when
	// version 0 was current); every later pre-generated rotation targets
	// version 1 as well and the first confirm wins, the rest go stale.
	v, _ := iss.PrimaryVersion([]byte("g1"))
	if v != 1 {
		t.Fatalf("final version = %d, want 1", v)
	}
	applied := 0
	for _, rid := range ids {
		if iss.rotations[rotationMapKey(rid, []byte("g1"))].applied {
			applied++
		}
	}
	if applied != 1 {
		t.Fatalf("applied rotations = %d, want exactly 1", applied)
	}
}

// ---------- 13. interleaving across groups is independent ----------

func TestInterleavingAcrossGroups(t *testing.T) {
	iss := newTestIssuer(t, "g1", "g2")
	mustRegister(t, iss, "t", "u")

	r1, _ := iss.BeginRotation(time.Unix(1, 0))
	r2, _ := iss.BeginRotation(time.Unix(2, 0))

	// g1 applies r2; g2 applies r1: each group's decision is independent
	// and the shared rotation ids carry no cross-group ordering.
	mustConfirm(t, iss, "g1", r2)
	mustConfirm(t, iss, "g2", r1)

	if v, _ := iss.PrimaryVersion([]byte("g1")); v != 1 {
		t.Fatal("g1 version mismatch")
	}
	if v, _ := iss.PrimaryVersion([]byte("g2")); v != 1 {
		t.Fatal("g2 version mismatch")
	}

	// The stale counterpart is harmless in each group.
	for _, g := range []string{"g1", "g2"} {
		old := r1
		if g == "g2" {
			old = r2
		}
		res, err := iss.Confirm([]byte(g), old)
		if err != nil {
			t.Fatal(err)
		}
		if !res.Stale {
			t.Fatalf("%s stale confirm = %+v", g, res)
		}
	}

	// Sanity: pseudonyms remain group-distinct after rotation.
	p1 := mustPrimary(t, iss, "g1", "t", "u")
	p2 := mustPrimary(t, iss, "g2", "t", "u")
	if bytes.Equal(p1, p2) {
		t.Fatal("group pseudonyms collided after rotation")
	}

	// Next rotation targets version 2 for both groups and applies.
	r3, err := iss.BeginRotation(time.Unix(3, 0))
	if err != nil {
		t.Fatal(err)
	}
	res := mustConfirm(t, iss, "g1", r3)
	if res.PrimaryVersion != 2 {
		t.Fatalf("g1 r3 = %+v", res)
	}
}

func ExampleIssuer() {
	iss := NewIssuer()
	_ = iss.AddGroup([]byte("site-eu"), make([]byte, MinKeyLen))
	_ = iss.RegisterIdentity([]byte("tenant-7"), []byte("login-3"))
	rid, _ := iss.BeginRotation(time.Unix(1700000000, 0))
	conf, _ := iss.ExportConfirmation([]byte("site-eu"), rid)
	res, _ := iss.ImportConfirmation(conf)
	fmt.Println(res.Applied, res.PrimaryVersion)
	// Output: true 1
}

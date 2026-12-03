package stripejournal_test

import (
	"bytes"
	"errors"
	"path/filepath"
	"reflect"
	"strconv"
	"strings"
	"testing"

	"stripejournal"
)

// ---------------------------------------------------------------------------
// Test helpers (independent of the implementation's own parity logic)
// ---------------------------------------------------------------------------

func testConfig() stripejournal.Config {
	return stripejournal.Config{
		Layout:   stripejournal.Layout{BlockSize: 8, DataBlocks: 2},
		Stripes:  2,
		LogSlots: 8,
	}
}

func xorBytes(t *testing.T, blocks ...[]byte) []byte {
	t.Helper()
	if len(blocks) == 0 {
		t.Fatal("xorBytes: at least one block required")
	}
	out := make([]byte, len(blocks[0]))
	for i, b := range blocks {
		if len(b) != len(out) {
			t.Fatalf("xorBytes: block %d has length %d, want %d", i, len(b), len(out))
		}
		for j := range out {
			out[j] ^= b[j]
		}
	}
	return out
}

func block8(t *testing.T, s string) []byte {
	t.Helper()
	if len(s) != 8 {
		t.Fatalf("synthetic block %q has length %d, want exactly 8", s, len(s))
	}
	return []byte(s)
}

func assertBytes(t *testing.T, got, want []byte, what string) {
	t.Helper()
	if !bytes.Equal(got, want) {
		t.Fatalf("%s mismatch:\n got  bytes=%v string=%q\n want bytes=%v string=%q",
			what, got, string(got), want, string(want))
	}
}

func assertSnapshotEqual(t *testing.T, got, want stripejournal.ArraySnapshot) {
	t.Helper()
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("array snapshot mismatch.\n got:  %s\n want: %s",
			snapshotString(got), snapshotString(want))
	}
}

func snapshotString(s stripejournal.ArraySnapshot) string {
	var b strings.Builder
	for _, st := range s.Stripes {
		b.WriteString("stripe ")
		b.WriteString(strconv.Itoa(st.Stripe))
		b.WriteString(" data=")
		for i, d := range st.Data {
			b.WriteString("[")
			b.WriteString(strconv.Itoa(i))
			b.WriteString("]=")
			b.WriteString(string(d))
			b.WriteString(" ")
		}
		b.WriteString("parity=")
		b.WriteString(string(st.Parity))
		b.WriteString("\n")
	}
	return b.String()
}

func admitOK(t *testing.T, eng *stripejournal.Engine, req stripejournal.Request) uint64 {
	t.Helper()
	seq, err := eng.Admit(req)
	if err != nil {
		t.Fatalf("Admit(%s) unexpected error: %v", req.ID, err)
	}
	return seq
}

// ---------------------------------------------------------------------------
// Headline scenario: two requests share one data block; revoke the earlier
// or the later request and check remaining images, parity and slot counts.
// ---------------------------------------------------------------------------

func TestTwoRequestsShareDataBlock_RevokeEither(t *testing.T) {
	baseD0 := block8(t, "baseD0!!")
	baseD1 := block8(t, "baseD1!!")

	cases := []struct {
		name       string
		revokeID   string
		wantD0     string
		wantParity []byte
	}{
		{
			// A (arrival first) patched offset 0 with "AAAA"; B (second)
			// patched offset 4 with "BBBB". Revoking A leaves only B:
			// base "baseD0!!" with bytes [4:8] overwritten -> "baseBBBB".
			name:       "revoke-earlier-request-A",
			revokeID:   "A-first",
			wantD0:     "baseBBBB",
			wantParity: xorBytes(t, []byte("baseBBBB"), baseD1),
		},
		{
			// Revoking B leaves only A: base with [0:4] overwritten ->
			// "AAAA" + untouched "D0!!" = "AAAAD0!!".
			name:       "revoke-later-request-B",
			revokeID:   "B-second",
			wantD0:     "AAAAD0!!",
			wantParity: xorBytes(t, []byte("AAAAD0!!"), baseD1),
		},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			log := stripejournal.NewMemoryLog()
			eng, err := stripejournal.NewEngine(testConfig(), log)
			if err != nil {
				t.Fatal(err)
			}
			if err := eng.SeedStripe(0,
				[][]byte{append([]byte(nil), baseD0...), append([]byte(nil), baseD1...)}, nil); err != nil {
				t.Fatal(err)
			}

			reqA := stripejournal.Request{ID: "A-first", Writes: []stripejournal.Write{
				{Stripe: 0, Block: 0, Offset: 0, Data: []byte("AAAA")},
			}}
			reqB := stripejournal.Request{ID: "B-second", Writes: []stripejournal.Write{
				{Stripe: 0, Block: 0, Offset: 4, Data: []byte("BBBB")},
			}}

			if seq := admitOK(t, eng, reqA); seq != 0 {
				t.Fatalf("A seq=%d want 0", seq)
			}
			if seq := admitOK(t, eng, reqB); seq != 1 {
				t.Fatalf("B seq=%d want 1", seq)
			}

			// Both requests touch the same data block and the same stripe:
			// the reservation layer coalesces to one data slot + one parity.
			if got := eng.ReservedSlots(); got != 2 {
				t.Fatalf("ReservedSlots with two sharing requests = %d, want 2", got)
			}
			if got := eng.AvailableSlots(); got != 6 {
				t.Fatalf("AvailableSlots = %d, want 6 (capacity 8 - 2)", got)
			}

			// Pre-revocation final image is A then B in arrival order.
			planBefore, err := eng.Plan()
			if err != nil {
				t.Fatal(err)
			}
			if planBefore.SlotCount() != 2 {
				t.Fatalf("pre-revoke plan slots = %d, want 2", planBefore.SlotCount())
			}
			assertBytes(t, planBefore.Slots[0].Image, []byte("AAAABBBB"), "pre-revoke merged D0")
			assertBytes(t, planBefore.Slots[1].Image, xorBytes(t, []byte("AAAABBBB"), baseD1), "pre-revoke parity")

			// Revoke the chosen request before sealing.
			if err := eng.Revoke(tc.revokeID); err != nil {
				t.Fatalf("Revoke(%s): %v", tc.revokeID, err)
			}
			if pending := eng.Pending(); len(pending) != 1 {
				t.Fatalf("pending requests after revoke = %d, want 1", len(pending))
			}

			// The survivor still owns the same block/stripe keys, so the
			// occupied slot count is unchanged even though images change.
			if got := eng.ReservedSlots(); got != 2 {
				t.Fatalf("ReservedSlots after revoke = %d, want 2", got)
			}
			if got := eng.AvailableSlots(); got != 6 {
				t.Fatalf("AvailableSlots after revoke = %d, want 6", got)
			}

			// Recomputed plan must reflect exactly the surviving request.
			plan, err := eng.Plan()
			if err != nil {
				t.Fatal(err)
			}
			if plan.DataSlots != 1 || plan.ParitySlots != 1 || plan.SlotCount() != 2 {
				t.Fatalf("recomputed plan counts data=%d parity=%d total=%d, want 1/1/2",
					plan.DataSlots, plan.ParitySlots, plan.SlotCount())
			}
			if len(plan.AffectedStripes) != 1 || plan.AffectedStripes[0] != 0 {
				t.Fatalf("AffectedStripes = %#v, want [0]", plan.AffectedStripes)
			}
			if plan.Slots[0].Kind != stripejournal.SlotData || plan.Slots[0].Stripe != 0 || plan.Slots[0].Block != 0 {
				t.Fatalf("slot 0 = %+v, want data stripe0 block0", plan.Slots[0])
			}
			assertBytes(t, plan.Slots[0].Image, []byte(tc.wantD0), "recomputed final D0 after revoke")
			if plan.Slots[1].Kind != stripejournal.SlotParity || plan.Slots[1].Stripe != 0 || plan.Slots[1].Block != -1 {
				t.Fatalf("slot 1 = %+v, want parity stripe0 block -1", plan.Slots[1])
			}
			assertBytes(t, plan.Slots[1].Image, tc.wantParity, "recomputed parity after revoke")

			// Seal and check the committed array.
			res, err := eng.Seal()
			if err != nil {
				t.Fatalf("Seal: %v", err)
			}
			if res.BatchID != 1 {
				t.Fatalf("BatchID = %d, want 1", res.BatchID)
			}
			snap := eng.Snapshot()
			assertBytes(t, snap.Stripes[0].Data[0], []byte(tc.wantD0), "committed D0")
			assertBytes(t, snap.Stripes[0].Parity, tc.wantParity, "committed parity")
			assertBytes(t, snap.Stripes[0].Data[1], baseD1, "untouched D1 must equal base")
			if bytes.Contains(snap.Stripes[0].Data[0], []byte("AAAA")) && tc.revokeID == "A-first" {
				t.Fatal("revoked earlier request A's bytes still appear in the final image")
			}

			// Durable log: exactly two coalesced slots and one marker.
			recs, err := log.Load()
			if err != nil {
				t.Fatal(err)
			}
			var slotN, commitN int
			for _, r := range recs {
				switch {
				case r.Slot != nil:
					slotN++
					if r.Slot.BatchID != 1 {
						t.Fatalf("slot batch id = %d, want 1", r.Slot.BatchID)
					}
				case r.Commit != nil:
					commitN++
					if r.Commit.BatchID != 1 || r.Commit.SlotCount != 2 {
						t.Fatalf("commit marker = %+v, want batch1 slotCount2", r.Commit)
					}
				}
			}
			if slotN != 2 || commitN != 1 {
				t.Fatalf("log records: slots=%d commits=%d, want slots=2 commits=1", slotN, commitN)
			}

			// After sealing the reservation window is fully released.
			if got := eng.ReservedSlots(); got != 0 || eng.AvailableSlots() != 8 {
				t.Fatalf("after seal reserved=%d available=%d, want 0/8", eng.ReservedSlots(), eng.AvailableSlots())
			}
		})
	}
}

// ---------------------------------------------------------------------------
// Arrival order: overlapping small writes merge in admission order.
// ---------------------------------------------------------------------------

func TestSmallWritesApplyInArrivalOrder(t *testing.T) {
	cfg := stripejournal.Config{
		Layout:   stripejournal.Layout{BlockSize: 8, DataBlocks: 1},
		Stripes:  1,
		LogSlots: 4,
	}
	eng, err := stripejournal.NewEngine(cfg, stripejournal.NewMemoryLog())
	if err != nil {
		t.Fatal(err)
	}

	w1 := stripejournal.Request{ID: "w1", Writes: []stripejournal.Write{{0, 0, 0, []byte("ABCD")}}}
	w2 := stripejournal.Request{ID: "w2", Writes: []stripejournal.Write{{0, 0, 1, []byte("XY")}}}
	w3 := stripejournal.Request{ID: "w3", Writes: []stripejournal.Write{{0, 0, 0, []byte("Z")}}}
	admitOK(t, eng, w1)
	admitOK(t, eng, w2)
	admitOK(t, eng, w3)

	// 00000000 -> ABCD0000 -> AXYD0000 -> ZXYD0000.
	wantD0 := []byte{'Z', 'X', 'Y', 'D', 0, 0, 0, 0}
	plan, err := eng.Plan()
	if err != nil {
		t.Fatal(err)
	}
	if plan.SlotCount() != 2 { // one data + one parity for the single stripe
		t.Fatalf("SlotCount = %d, want 2", plan.SlotCount())
	}
	assertBytes(t, plan.Slots[0].Image, wantD0, "ordered merge image")

	if _, err := eng.Seal(); err != nil {
		t.Fatal(err)
	}
	snap := eng.Snapshot()
	assertBytes(t, snap.Stripes[0].Data[0], wantD0, "committed ordered D0")
	// With one data block, parity is exactly that block.
	assertBytes(t, snap.Stripes[0].Parity, wantD0, "single-data-block parity equals D0")
}

// ---------------------------------------------------------------------------
// Revocation releases keys no survivor uses; available count recomputes and
// a previously waiting request can then be admitted atomically.
// ---------------------------------------------------------------------------

func TestRevokeReleasesSlotKeysAndRecomputesAvailability(t *testing.T) {
	cfg := stripejournal.Config{
		Layout:   stripejournal.Layout{BlockSize: 8, DataBlocks: 2},
		Stripes:  2,
		LogSlots: 3,
	}
	eng, err := stripejournal.NewEngine(cfg, stripejournal.NewMemoryLog())
	if err != nil {
		t.Fatal(err)
	}

	r1 := stripejournal.Request{ID: "r1-stripe0-d0", Writes: []stripejournal.Write{{0, 0, 0, []byte("R1D00000")}}}
	r2 := stripejournal.Request{ID: "r2-stripe0-d1", Writes: []stripejournal.Write{{0, 1, 0, []byte("R1D10000")}}}
	r3 := stripejournal.Request{ID: "r3-stripe1-d0", Writes: []stripejournal.Write{{1, 0, 0, []byte("R2D00000")}}}

	admitOK(t, eng, r1) // keys d(0,0), p(0)            -> 2 slots
	if got := eng.ReservedSlots(); got != 2 {
		t.Fatalf("after r1 reserved=%d want 2", got)
	}
	admitOK(t, eng, r2) // new d(0,1); p(0) shared      -> 3 slots
	if got := eng.ReservedSlots(); got != 3 {
		t.Fatalf("after r2 reserved=%d want 3", got)
	}

	// r3 needs d(1,0)+p(1) = 2 new slots; 3+2 > 3 -> whole request waits.
	if _, err := eng.Admit(r3); !errors.Is(err, stripejournal.ErrLogFull) {
		t.Fatalf("Admit(r3) error = %v, want ErrLogFull", err)
	}
	if got := eng.ReservedSlots(); got != 3 {
		t.Fatalf("after rejected r3 reserved=%d want 3 (no partial reservation)", got)
	}
	if len(eng.Pending()) != 2 {
		t.Fatalf("pending=%d want 2", len(eng.Pending()))
	}

	// Revoke r2: only d(0,1) is released; p(0) stays for r1.
	if err := eng.Revoke("r2-stripe0-d1"); err != nil {
		t.Fatal(err)
	}
	if got := eng.ReservedSlots(); got != 2 {
		t.Fatalf("after revoke r2 reserved=%d want 2", got)
	}
	if got := eng.AvailableSlots(); got != 1 {
		t.Fatalf("after revoke r2 available=%d want 1", got)
	}
	// r3 still needs 2 new keys and only 1 slot is free -> still waits.
	if _, err := eng.Admit(r3); !errors.Is(err, stripejournal.ErrLogFull) {
		t.Fatalf("retry r3 error = %v, want ErrLogFull", err)
	}

	// Revoke r1: d(0,0) and p(0) are both released.
	if err := eng.Revoke("r1-stripe0-d0"); err != nil {
		t.Fatal(err)
	}
	if got := eng.ReservedSlots(); got != 0 {
		t.Fatalf("after revoke r1 reserved=%d want 0", got)
	}
	if got := eng.AvailableSlots(); got != 3 {
		t.Fatalf("after revoke r1 available=%d want 3", got)
	}

	// Now r3 fits as a whole. Successful admission sequence continues at 2
	// because failed admissions do not consume arrival sequences.
	seq, err := eng.Admit(r3)
	if err != nil {
		t.Fatalf("Admit(r3) after freeing space: %v", err)
	}
	if seq != 2 {
		t.Fatalf("r3 seq=%d want 2", seq)
	}
	if got := eng.ReservedSlots(); got != 2 {
		t.Fatalf("after r3 admitted reserved=%d want 2", got)
	}
	plan, err := eng.Plan()
	if err != nil {
		t.Fatal(err)
	}
	if plan.SlotCount() != 2 || plan.DataSlots != 1 || plan.ParitySlots != 1 {
		t.Fatalf("r3 plan = %+v slots=%d, want 1 data + 1 parity", plan, plan.SlotCount())
	}
	assertBytes(t, plan.Slots[0].Image, []byte("R2D00000"), "r3 data image")
	assertBytes(t, plan.Slots[1].Image, []byte("R2D00000"), "r3 parity (other data block zero)")
}

// ---------------------------------------------------------------------------
// Cross-stripe write is accepted wholly or waits wholly; no key leaks on
// rejection.
// ---------------------------------------------------------------------------

func TestCrossStripeRequestAtomicAcceptOrWait(t *testing.T) {
	t.Run("accept fit and coalesce across stripes", func(t *testing.T) {
		cfg := stripejournal.Config{
			Layout:   stripejournal.Layout{BlockSize: 8, DataBlocks: 2},
			Stripes:  3,
			LogSlots: 6,
		}
		eng, err := stripejournal.NewEngine(cfg, stripejournal.NewMemoryLog())
		if err != nil {
			t.Fatal(err)
		}

		r0 := stripejournal.Request{ID: "r0", Writes: []stripejournal.Write{
			{Stripe: 0, Block: 0, Offset: 0, Data: []byte("R0D00000")},
		}}
		admitOK(t, eng, r0) // {d00, p0} = 2

		// X crosses stripe 0 (new block d01; parity p0 already reserved)
		// and stripe 1 (d10 + p1 new): 3 new keys, total 5 <= 6.
		x := stripejournal.Request{ID: "x-cross", Writes: []stripejournal.Write{
			{Stripe: 0, Block: 1, Offset: 0, Data: []byte("XD010000")},
			{Stripe: 1, Block: 0, Offset: 0, Data: []byte("XD100000")},
		}}
		if seq := admitOK(t, eng, x); seq != 1 {
			t.Fatalf("x seq=%d want 1", seq)
		}
		if got := eng.ReservedSlots(); got != 5 {
			t.Fatalf("reserved=%d want 5", got)
		}
		plan, err := eng.Plan()
		if err != nil {
			t.Fatal(err)
		}
		if plan.DataSlots != 3 || plan.ParitySlots != 2 || plan.SlotCount() != 5 {
			t.Fatalf("cross plan data=%d parity=%d total=%d want 3/2/5",
				plan.DataSlots, plan.ParitySlots, plan.SlotCount())
		}
		wantStripes := []int{0, 1}
		if !reflect.DeepEqual(plan.AffectedStripes, wantStripes) {
			t.Fatalf("AffectedStripes=%v want %v", plan.AffectedStripes, wantStripes)
		}

		// Y introduces d11 (stripe1), d20 + p2 (stripe2); p1 is already
		// held by X so 3 new keys. 5+3 > 6 -> whole request waits.
		y := stripejournal.Request{ID: "y-cross", Writes: []stripejournal.Write{
			{Stripe: 1, Block: 1, Offset: 0, Data: []byte("YD110000")},
			{Stripe: 2, Block: 0, Offset: 0, Data: []byte("YD200000")},
		}}
		if _, err := eng.Admit(y); !errors.Is(err, stripejournal.ErrLogFull) {
			t.Fatalf("Admit(y) = %v, want ErrLogFull", err)
		}
		if got := eng.ReservedSlots(); got != 5 {
			t.Fatalf("rejected y changed reservations: reserved=%d want 5", got)
		}
		if len(eng.Pending()) != 2 {
			t.Fatalf("pending=%d want 2 (r0,x only)", len(eng.Pending()))
		}

		// Revoke X: its four... actually its keys d01,d10,p1 are released;
		// p0 stays for r0 -> 2 reserved. Retrying Y now needs all four of
		// its keys {d11,p1,d20,p2}; 2+4 == 6 -> accepted as a whole.
		if err := eng.Revoke("x-cross"); err != nil {
			t.Fatal(err)
		}
		if got := eng.ReservedSlots(); got != 2 {
			t.Fatalf("after revoke x reserved=%d want 2", got)
		}
		if _, err := eng.Admit(y); err != nil {
			t.Fatalf("retry y after freeing space: %v", err)
		}
		if got := eng.ReservedSlots(); got != 6 {
			t.Fatalf("after y accepted reserved=%d want 6", got)
		}
		plan2, err := eng.Plan()
		if err != nil {
			t.Fatal(err)
		}
		if plan2.DataSlots != 3 || plan2.ParitySlots != 3 || plan2.SlotCount() != 6 {
			t.Fatalf("final plan data=%d parity=%d total=%d want 3/3/6",
				plan2.DataSlots, plan2.ParitySlots, plan2.SlotCount())
		}
		if !reflect.DeepEqual(plan2.AffectedStripes, []int{0, 1, 2}) {
			t.Fatalf("AffectedStripes=%v want [0 1 2]", plan2.AffectedStripes)
		}
	})

	t.Run("rejected cross request leaks no keys", func(t *testing.T) {
		cfg := stripejournal.Config{
			Layout:   stripejournal.Layout{BlockSize: 8, DataBlocks: 2},
			Stripes:  2,
			LogSlots: 4,
		}
		eng, err := stripejournal.NewEngine(cfg, stripejournal.NewMemoryLog())
		if err != nil {
			t.Fatal(err)
		}
		admitOK(t, eng, stripejournal.Request{ID: "r0", Writes: []stripejournal.Write{
			{Stripe: 0, Block: 0, Offset: 0, Data: []byte("R0D00000")},
		}})
		if got := eng.AvailableSlots(); got != 2 {
			t.Fatalf("available after r0 = %d want 2", got)
		}

		// Z needs four new keys {d01,d10,d11,p1} while only 2 slots free.
		z := stripejournal.Request{ID: "z-big-cross", Writes: []stripejournal.Write{
			{Stripe: 0, Block: 1, Offset: 0, Data: []byte("ZD010000")},
			{Stripe: 1, Block: 0, Offset: 0, Data: []byte("ZD100000")},
			{Stripe: 1, Block: 1, Offset: 0, Data: []byte("ZD110000")},
		}}
		if _, err := eng.Admit(z); !errors.Is(err, stripejournal.ErrLogFull) {
			t.Fatalf("Admit(z) = %v, want ErrLogFull", err)
		}
		if got := eng.ReservedSlots(); got != 2 || eng.AvailableSlots() != 2 {
			t.Fatalf("after rejected z reserved=%d available=%d, want 2/2 (no partial reserve)",
				eng.ReservedSlots(), eng.AvailableSlots())
		}

		// A small request that would have used one of Z's new data keys must
		// still be able to reserve it, proving Z left no reservation behind.
		w := stripejournal.Request{ID: "w-small", Writes: []stripejournal.Write{
			{Stripe: 0, Block: 1, Offset: 0, Data: []byte("WD010000")},
		}}
		if _, err := eng.Admit(w); err != nil {
			t.Fatalf("small request using z's would-be key rejected: %v", err)
		}
		if got := eng.ReservedSlots(); got != 3 {
			t.Fatalf("reserved after w = %d want 3 (d00,p0,d01)", got)
		}
	})
}

// ---------------------------------------------------------------------------
// Validation and error handling.
// ---------------------------------------------------------------------------

func TestRequestValidationAndLifecycleErrors(t *testing.T) {
	eng, err := stripejournal.NewEngine(testConfig(), stripejournal.NewMemoryLog())
	if err != nil {
		t.Fatal(err)
	}

	bad := []struct {
		name    string
		req     stripejournal.Request
		wantSub string
	}{
		{"empty request id", stripejournal.Request{Writes: []stripejournal.Write{{Stripe: 0, Block: 0, Offset: 0, Data: []byte("x")}}}, "ID"},
		{"no writes", stripejournal.Request{ID: "empty"}, "no writes"},
		{"stripe too high", stripejournal.Request{ID: "b1", Writes: []stripejournal.Write{{Stripe: 2, Block: 0, Offset: 0, Data: []byte("x")}}}, "stripe 2"},
		{"negative stripe", stripejournal.Request{ID: "b2", Writes: []stripejournal.Write{{Stripe: -1, Block: 0, Offset: 0, Data: []byte("x")}}}, "stripe -1"},
		{"block too high", stripejournal.Request{ID: "b3", Writes: []stripejournal.Write{{Stripe: 0, Block: 2, Offset: 0, Data: []byte("x")}}}, "data block 2"},
		{"negative offset", stripejournal.Request{ID: "b4", Writes: []stripejournal.Write{{Stripe: 0, Block: 0, Offset: -1, Data: []byte("x")}}}, "offset -1"},
		{"empty payload", stripejournal.Request{ID: "b5", Writes: []stripejournal.Write{{Stripe: 0, Block: 0, Offset: 0, Data: []byte{}}}}, "empty payload"},
		{"range overflow", stripejournal.Request{ID: "b6", Writes: []stripejournal.Write{{Stripe: 0, Block: 0, Offset: 7, Data: []byte("ab")}}}, "overflows"},
	}
	for _, tc := range bad {
		t.Run(tc.name, func(t *testing.T) {
			_, err := eng.Admit(tc.req)
			if err == nil {
				t.Fatalf("Admit(%s) succeeded, want validation error containing %q", tc.name, tc.wantSub)
			}
			if !strings.Contains(err.Error(), tc.wantSub) {
				t.Fatalf("error %q does not contain %q", err.Error(), tc.wantSub)
			}
		})
	}

	dup := stripejournal.Request{ID: "dup", Writes: []stripejournal.Write{
		{Stripe: 0, Block: 0, Offset: 0, Data: []byte("12345678")},
	}}
	admitOK(t, eng, dup)
	if _, err := eng.Admit(dup); !errors.Is(err, stripejournal.ErrDuplicateRequest) {
		t.Fatalf("duplicate Admit error = %v, want ErrDuplicateRequest", err)
	}
	if err := eng.Revoke("does-not-exist"); !errors.Is(err, stripejournal.ErrUnknownRequest) {
		t.Fatalf("Revoke unknown error = %v, want ErrUnknownRequest", err)
	}
	if err := eng.Revoke("dup"); err != nil {
		t.Fatalf("Revoke dup: %v", err)
	}
	if err := eng.Revoke("dup"); !errors.Is(err, stripejournal.ErrUnknownRequest) {
		t.Fatalf("double Revoke error = %v, want ErrUnknownRequest", err)
	}

	emptyEng, err := stripejournal.NewEngine(testConfig(), stripejournal.NewMemoryLog())
	if err != nil {
		t.Fatal(err)
	}
	if _, err := emptyEng.Seal(); !errors.Is(err, stripejournal.ErrEmptyBatch) {
		t.Fatalf("Seal empty error = %v, want ErrEmptyBatch", err)
	}
	plan, err := emptyEng.Plan()
	if err != nil {
		t.Fatalf("Plan empty: %v", err)
	}
	if plan.SlotCount() != 0 {
		t.Fatalf("empty plan slots = %d want 0", plan.SlotCount())
	}

	// Config validation.
	if _, err := stripejournal.NewEngine(stripejournal.Config{
		Layout: stripejournal.Layout{BlockSize: 0, DataBlocks: 1}, Stripes: 1, LogSlots: 1,
	}, stripejournal.NewMemoryLog()); !errors.Is(err, stripejournal.ErrInvalidConfig) {
		t.Fatalf("bad config error = %v, want ErrInvalidConfig", err)
	}
	if _, err := stripejournal.NewEngine(testConfig(), nil); !errors.Is(err, stripejournal.ErrInvalidConfig) {
		t.Fatalf("nil store error = %v, want ErrInvalidConfig", err)
	}
}

// ---------------------------------------------------------------------------
// Recovery from a memory log: multiple committed batches replay in order and
// batch IDs continue across reopen.
// ---------------------------------------------------------------------------

func TestRecoverReplaysCommittedBatchesAndContinuesIDs(t *testing.T) {
	log := stripejournal.NewMemoryLog()
	cfg := testConfig()

	eng1, err := stripejournal.NewEngine(cfg, log)
	if err != nil {
		t.Fatal(err)
	}
	admitOK(t, eng1, stripejournal.Request{ID: "b1", Writes: []stripejournal.Write{
		{Stripe: 0, Block: 0, Offset: 0, Data: []byte("BATCH1D0")},
	}})
	r1, err := eng1.Seal()
	if err != nil || r1.BatchID != 1 {
		t.Fatalf("seal batch1 res=%+v err=%v", r1, err)
	}
	admitOK(t, eng1, stripejournal.Request{ID: "b2", Writes: []stripejournal.Write{
		{Stripe: 0, Block: 1, Offset: 0, Data: []byte("BATCH2D1")},
		{Stripe: 1, Block: 0, Offset: 0, Data: []byte("BATCH2S1")},
	}})
	r2, err := eng1.Seal()
	if err != nil || r2.BatchID != 2 {
		t.Fatalf("seal batch2 res=%+v err=%v", r2, err)
	}
	want := eng1.Snapshot()

	eng2, err := stripejournal.NewEngine(cfg, log)
	if err != nil {
		t.Fatal(err)
	}
	rep, err := eng2.Recover()
	if err != nil {
		t.Fatalf("Recover: %v", err)
	}
	if !reflect.DeepEqual(rep.ReplayedBatches, []uint64{1, 2}) {
		t.Fatalf("ReplayedBatches=%v want [1 2]", rep.ReplayedBatches)
	}
	if len(rep.DiscardedBatches) != 0 {
		t.Fatalf("DiscardedBatches=%v want empty", rep.DiscardedBatches)
	}
	if rep.SlotsApplied != 6 { // batch1: 2 slots; batch2: 4 slots
		t.Fatalf("SlotsApplied=%d want 6", rep.SlotsApplied)
	}
	assertSnapshotEqual(t, eng2.Snapshot(), want)

	// New batch on the recovered engine gets ID 3 and durably extends the log.
	admitOK(t, eng2, stripejournal.Request{ID: "b3", Writes: []stripejournal.Write{
		{Stripe: 0, Block: 0, Offset: 0, Data: []byte("BATCH3D0")},
	}})
	r3, err := eng2.Seal()
	if err != nil {
		t.Fatalf("seal batch3 on recovered engine: %v", err)
	}
	if r3.BatchID != 3 {
		t.Fatalf("batch3 id=%d want 3", r3.BatchID)
	}

	eng3, err := stripejournal.NewEngine(cfg, log)
	if err != nil {
		t.Fatal(err)
	}
	rep3, err := eng3.Recover()
	if err != nil {
		t.Fatalf("recover second reopen: %v", err)
	}
	if !reflect.DeepEqual(rep3.ReplayedBatches, []uint64{1, 2, 3}) {
		t.Fatalf("ReplayedBatches=%v want [1 2 3]", rep3.ReplayedBatches)
	}
	snap3 := eng3.Snapshot()
	assertBytes(t, snap3.Stripes[0].Data[0], []byte("BATCH3D0"), "batch3 D0 after second recovery")
	assertBytes(t, snap3.Stripes[0].Data[1], []byte("BATCH2D1"), "batch2 D1 survives")
	assertBytes(t, snap3.Stripes[1].Data[0], []byte("BATCH2S1"), "batch2 stripe1 D0 survives")
	assertBytes(t, snap3.Stripes[0].Parity,
		xorBytes(t, []byte("BATCH3D0"), []byte("BATCH2D1")), "batch3 parity after replay")
}

// ---------------------------------------------------------------------------
// FileLog framing round trip and truncation.
// ---------------------------------------------------------------------------

func TestFileLogAppendLoadTruncate(t *testing.T) {
	path := filepath.Join(t.TempDir(), "journal.log")
	l, err := stripejournal.OpenFileLog(path)
	if err != nil {
		t.Fatal(err)
	}
	if err := l.AppendSlot(stripejournal.Slot{BatchID: 1, Kind: stripejournal.SlotData, Stripe: 0, Block: 0, Image: []byte("abcdefgh")}); err != nil {
		t.Fatal(err)
	}
	if err := l.AppendCommit(stripejournal.CommitMarker{BatchID: 1, SlotCount: 1}); err != nil {
		t.Fatal(err)
	}
	if err := l.Close(); err != nil {
		t.Fatal(err)
	}

	l2, err := stripejournal.OpenFileLog(path)
	if err != nil {
		t.Fatal(err)
	}
	defer l2.Close()
	recs, err := l2.Load()
	if err != nil {
		t.Fatal(err)
	}
	if len(recs) != 2 {
		t.Fatalf("records=%d want 2", len(recs))
	}
	if recs[0].Slot == nil || !bytes.Equal(recs[0].Slot.Image, []byte("abcdefgh")) {
		t.Fatalf("record0 = %+v", recs[0].Slot)
	}
	if recs[1].Commit == nil || recs[1].Commit.BatchID != 1 || recs[1].Commit.SlotCount != 1 {
		t.Fatalf("record1 = %+v", recs[1].Commit)
	}
	if err := l2.TruncateRecords(1); err != nil {
		t.Fatal(err)
	}
	recs2, err := l2.Load()
	if err != nil {
		t.Fatal(err)
	}
	if len(recs2) != 1 || recs2[0].Slot == nil {
		t.Fatalf("after truncate records=%+v want one slot", recs2)
	}
}

// ---------------------------------------------------------------------------
// Crash matrix: crash after each slot boundary (before the marker) and after
// the marker. The store is a real file log; the engine is discarded and a
// brand-new engine reopens the same file, exercising actual recovery.
// ---------------------------------------------------------------------------

var errSimulatedCrash = errors.New("simulated crash at durable boundary")

// faultFileLog wraps a real FileLog and injects a crash after a chosen
// slot landing of one batch or immediately after its commit marker lands.
type faultFileLog struct {
	*stripejournal.FileLog
	crashBatch  uint64
	afterSlot   int // 1-based slot count after which to crash; 0 = disabled
	afterCommit bool
	slotHits    map[uint64]int
}

func (f *faultFileLog) AppendSlot(slot stripejournal.Slot) error {
	if err := f.FileLog.AppendSlot(slot); err != nil {
		return err
	}
	if f.crashBatch != 0 && slot.BatchID == f.crashBatch && f.afterSlot > 0 {
		if f.slotHits == nil {
			f.slotHits = make(map[uint64]int)
		}
		f.slotHits[slot.BatchID]++
		if f.slotHits[slot.BatchID] == f.afterSlot {
			return errSimulatedCrash
		}
	}
	return nil
}

func (f *faultFileLog) AppendCommit(marker stripejournal.CommitMarker) error {
	if err := f.FileLog.AppendCommit(marker); err != nil {
		return err
	}
	if f.crashBatch != 0 && marker.BatchID == f.crashBatch && f.afterCommit {
		return errSimulatedCrash
	}
	return nil
}

func TestCrashWindowRecoveryAllOrNothing(t *testing.T) {
	cfg := stripejournal.Config{
		Layout:   stripejournal.Layout{BlockSize: 8, DataBlocks: 2},
		Stripes:  2,
		LogSlots: 8,
	}
	baseD0 := block8(t, "baseD0!!")
	baseD1 := block8(t, "baseD1!!")

	// Predecessor committed batch B0 establishes the "last committed state".
	b0 := stripejournal.Request{ID: "base-batch", Writes: []stripejournal.Write{
		{Stripe: 0, Block: 0, Offset: 0, Data: append([]byte(nil), baseD0...)},
		{Stripe: 0, Block: 1, Offset: 0, Data: append([]byte(nil), baseD1...)},
	}}

	// Crashing batch B1 = headline shared-block pair (A then B) plus a
	// cross-stripe write to stripe 1. Coalesced plan has exactly 4 slots:
	// data (0,0)=AAAABBBB, data (1,0)=CCCCCCCC, parity(0), parity(1).
	reqA := stripejournal.Request{ID: "A", Writes: []stripejournal.Write{
		{Stripe: 0, Block: 0, Offset: 0, Data: []byte("AAAA")},
	}}
	reqB := stripejournal.Request{ID: "B", Writes: []stripejournal.Write{
		{Stripe: 0, Block: 0, Offset: 4, Data: []byte("BBBB")},
	}}
	reqC := stripejournal.Request{ID: "C-cross", Writes: []stripejournal.Write{
		{Stripe: 1, Block: 0, Offset: 0, Data: []byte("CCCCCCCC")},
	}}

	wantNew := stripejournal.ArraySnapshot{
		Layout: cfg.Layout,
		Stripes: []stripejournal.StripeImage{
			{
				Stripe: 0,
				Data:   [][]byte{[]byte("AAAABBBB"), append([]byte(nil), baseD1...)},
				Parity: xorBytes(t, []byte("AAAABBBB"), baseD1),
			},
			{
				Stripe: 1,
				Data:   [][]byte{[]byte("CCCCCCCC"), make([]byte, 8)},
				Parity: xorBytes(t, []byte("CCCCCCCC"), make([]byte, 8)),
			},
		},
	}

	boundaries := []struct {
		name        string
		afterSlot   int // >0: crash after this many B1 slots; 0: marker case
		afterCommit bool
	}{
		{name: "crash-after-slot-1-of-4", afterSlot: 1},
		{name: "crash-after-slot-2-of-4", afterSlot: 2},
		{name: "crash-after-slot-3-of-4", afterSlot: 3},
		{name: "crash-after-slot-4-of-4-before-marker", afterSlot: 4},
		{name: "crash-after-commit-marker", afterCommit: true},
	}

	for _, bc := range boundaries {
		t.Run(bc.name, func(t *testing.T) {
			path := filepath.Join(t.TempDir(), "journal.log")

			// ---- First process lifetime: build B0 and crash during B1. ----
			fl, err := stripejournal.OpenFileLog(path)
			if err != nil {
				t.Fatal(err)
			}
			fault := &faultFileLog{FileLog: fl, crashBatch: 2, afterSlot: bc.afterSlot, afterCommit: bc.afterCommit}

			eng1, err := stripejournal.NewEngine(cfg, fault)
			if err != nil {
				t.Fatal(err)
			}
			admitOK(t, eng1, b0)
			if res, err := eng1.Seal(); err != nil || res.BatchID != 1 {
				t.Fatalf("base batch seal res=%+v err=%v", res, err)
			}
			wantPrev := eng1.Snapshot()

			admitOK(t, eng1, reqA)
			admitOK(t, eng1, reqB)
			admitOK(t, eng1, reqC)
			plan, err := eng1.Plan()
			if err != nil {
				t.Fatal(err)
			}
			if plan.SlotCount() != 4 {
				t.Fatalf("B1 plan slots=%d want 4", plan.SlotCount())
			}

			_, sealErr := eng1.Seal()
			if !errors.Is(sealErr, errSimulatedCrash) {
				t.Fatalf("Seal error = %v, want wrapped errSimulatedCrash", sealErr)
			}

			// Process death: close the durable handle.
			if err := fl.Close(); err != nil {
				t.Fatal(err)
			}

			// ---- Inspect what actually landed on disk before recovery. ----
			view, err := stripejournal.OpenFileLog(path)
			if err != nil {
				t.Fatal(err)
			}
			recsBefore, err := view.Load()
			if err != nil {
				t.Fatal(err)
			}
			var b1Slots, b1Commits int
			for _, r := range recsBefore {
				switch {
				case r.Slot != nil && r.Slot.BatchID == 2:
					b1Slots++
				case r.Commit != nil && r.Commit.BatchID == 2:
					b1Commits++
				}
			}
			if bc.afterCommit {
				if b1Slots != 4 || b1Commits != 1 {
					t.Fatalf("marker boundary on-disk B1 slots=%d commits=%d want 4/1", b1Slots, b1Commits)
				}
			} else {
				if b1Slots != bc.afterSlot || b1Commits != 0 {
					t.Fatalf("slot boundary on-disk B1 slots=%d commits=%d want %d/0",
						b1Slots, b1Commits, bc.afterSlot)
				}
			}

			// ---- Restart: fresh engine, same file, run recovery. ----
			eng2, err := stripejournal.NewEngine(cfg, view)
			if err != nil {
				t.Fatal(err)
			}
			rep, err := eng2.Recover()
			if err != nil {
				t.Fatalf("Recover after crash: %v", err)
			}

			if bc.afterCommit {
				// Marker durable: the entire new batch must be recovered.
				assertSnapshotEqual(t, eng2.Snapshot(), wantNew)
				if !reflect.DeepEqual(rep.ReplayedBatches, []uint64{1, 2}) {
					t.Fatalf("ReplayedBatches=%v want [1 2]", rep.ReplayedBatches)
				}
				if len(rep.DiscardedBatches) != 0 || rep.PrunedRecords != 0 {
					t.Fatalf("marker recovery report=%+v want no discard/prune", rep)
				}
				if rep.SlotsApplied != 7 { // B0 3 slots + B1 4 slots
					t.Fatalf("SlotsApplied=%d want 7", rep.SlotsApplied)
				}
			} else {
				// No marker: only the previous committed state may survive,
				// regardless of how many B1 slots landed.
				assertSnapshotEqual(t, eng2.Snapshot(), wantPrev)
				if !reflect.DeepEqual(rep.ReplayedBatches, []uint64{1}) {
					t.Fatalf("ReplayedBatches=%v want [1]", rep.ReplayedBatches)
				}
				if !reflect.DeepEqual(rep.DiscardedBatches, []uint64{2}) {
					t.Fatalf("DiscardedBatches=%v want [2]", rep.DiscardedBatches)
				}
				if rep.PrunedRecords != bc.afterSlot {
					t.Fatalf("PrunedRecords=%d want %d", rep.PrunedRecords, bc.afterSlot)
				}
				if eng2.AvailableSlots() != cfg.LogSlots || len(eng2.Pending()) != 0 {
					t.Fatalf("post-recovery open state: available=%d pending=%d, want full window/empty",
						eng2.AvailableSlots(), len(eng2.Pending()))
				}

				// The abandoned tail was physically pruned: only B0's four
				// records (3 slots + marker) remain.
				recsAfter, err := view.Load()
				if err != nil {
					t.Fatal(err)
				}
				if len(recsAfter) != 4 {
					t.Fatalf("log records after prune = %d, want 4 (B0 only)", len(recsAfter))
				}

				// Recovered engine is operable and reuses batch id 2 now that
				// the partial batch was removed.
				admitOK(t, eng2, stripejournal.Request{ID: "post-recovery", Writes: []stripejournal.Write{
					{Stripe: 0, Block: 0, Offset: 0, Data: []byte("ZZZZZZZZ")},
				}})
				res, err := eng2.Seal()
				if err != nil {
					t.Fatalf("seal after recovery: %v", err)
				}
				if res.BatchID != 2 {
					t.Fatalf("post-recovery BatchID=%d want 2", res.BatchID)
				}
				assertBytes(t, eng2.Snapshot().Stripes[0].Data[0], []byte("ZZZZZZZZ"),
					"write after recovery must be visible")

				// A second real restart replays B0 and the new batch.
				view3, err := stripejournal.OpenFileLog(path)
				if err != nil {
					t.Fatal(err)
				}
				eng3, err := stripejournal.NewEngine(cfg, view3)
				if err != nil {
					t.Fatal(err)
				}
				rep3, err := eng3.Recover()
				if err != nil {
					t.Fatalf("second restart Recover: %v", err)
				}
				if !reflect.DeepEqual(rep3.ReplayedBatches, []uint64{1, 2}) {
					t.Fatalf("second restart ReplayedBatches=%v want [1 2]", rep3.ReplayedBatches)
				}
				assertBytes(t, eng3.Snapshot().Stripes[0].Data[0], []byte("ZZZZZZZZ"),
					"post-recovery write must survive another restart")
				if err := view3.Close(); err != nil {
					t.Fatal(err)
				}
			}

			if err := view.Close(); err != nil {
				t.Fatal(err)
			}
		})
	}
}

// ---------------------------------------------------------------------------
// README-facing API smoke: the public surface used by the documented example.
// ---------------------------------------------------------------------------

func TestPublicAPISurface(t *testing.T) {
	var _ stripejournal.LogStore = stripejournal.NewMemoryLog()
	var _ stripejournal.LogStore = (*stripejournal.FileLog)(nil)
	var _ stripejournal.LogTailTruncator = stripejournal.NewMemoryLog()

	layout := stripejournal.Layout{BlockSize: 64, DataBlocks: 4}
	if err := layout.Validate(); err != nil {
		t.Fatal(err)
	}
	p, err := layout.Parity([][]byte{make([]byte, 64), make([]byte, 64), make([]byte, 64), make([]byte, 64)})
	if err != nil || len(p) != 64 {
		t.Fatalf("Parity: len=%d err=%v", len(p), err)
	}
	if got := stripejournal.SlotData.String(); got != "data" {
		t.Fatalf("SlotData.String()=%q want data", got)
	}
	if got := stripejournal.SlotParity.String(); got != "parity" {
		t.Fatalf("SlotParity.String()=%q want parity", got)
	}
}

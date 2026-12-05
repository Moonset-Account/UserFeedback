package blindingaudit

import (
	"encoding/json"
	"fmt"
	"reflect"
	"strings"
	"testing"
	"time"
)

func at(min int) time.Time {
	return time.Date(2026, 1, 1, 9, 0, 0, 0, time.UTC).Add(time.Duration(min) * time.Minute)
}

func base() Input {
	return Input{
		Samples: map[string]string{"s1": "Alpha", "s2": "Beta", "s3": "Gamma"},
		Groups:  []Group{{ID: "g1", Samples: []string{"s1", "s2", "s3"}}},
		Readers: []Reader{
			{ID: "r1", Lab: "lab-a"},
			{ID: "r2", Lab: "lab-b"},
		},
	}
}

func TestBaselineStaysDoubleBlind(t *testing.T) {
	in := base()
	in.Readings = []Reading{
		{ID: "a1", ReaderID: "r1", SampleID: "s1", WrittenAt: at(10), Opinion: "positive"},
		{ID: "b1", ReaderID: "r2", SampleID: "s1", WrittenAt: at(12), Opinion: "negative"},
	}
	rep, err := Audit(in)
	if err != nil {
		t.Fatalf("Audit: %v", err)
	}
	if len(rep.Pairs) != 1 {
		t.Fatalf("pairs = %d, want 1", len(rep.Pairs))
	}
	p := rep.Pairs[0]
	if !p.DoubleBlind {
		t.Fatalf("expected double blind, got %+v", p)
	}
	if !p.Left.Blind || !p.Right.Blind {
		t.Fatalf("both sides must be blind: %+v", p)
	}
	if p.FirstLoss != nil {
		t.Fatalf("unexpected first loss: %+v", p.FirstLoss)
	}
	if !rep.AllDoubleBlind || rep.DoubleBlindPairs != 1 || rep.BreachedPairs != 0 {
		t.Fatalf("report summary wrong: %+v", rep)
	}
	if len(rep.Losses) != 0 || rep.FirstLoss != nil {
		t.Fatalf("expected no losses, got %+v", rep.Losses)
	}
}

func TestUnblindingAfterOneReadingBreaksPair(t *testing.T) {
	in := base()
	in.Readings = []Reading{
		{ID: "a1", ReaderID: "r1", SampleID: "s1", WrittenAt: at(10)},
		{ID: "b1", ReaderID: "r2", SampleID: "s1", WrittenAt: at(30)},
	}
	in.Unblindings = []Unblinding{
		{ID: "u1", At: at(20), Samples: []string{"s1"}, Readers: []string{"r2"}},
	}
	rep, err := Audit(in)
	if err != nil {
		t.Fatalf("Audit: %v", err)
	}
	p := rep.Pairs[0]
	if p.DoubleBlind {
		t.Fatalf("expected breach, got %+v", p)
	}
	if !p.Left.Blind {
		t.Fatalf("r1 wrote before unblinding and must be blind: %+v", p.Left)
	}
	if p.Right.Blind {
		t.Fatalf("r2 wrote after unblinding and must be non-blind: %+v", p.Right)
	}
	if p.Right.Loss == nil || p.Right.Loss.Cause != CauseUnblinding || p.Right.Loss.SourceID != "u1" {
		t.Fatalf("unexpected right loss: %+v", p.Right.Loss)
	}
	if p.FirstLoss == nil || p.FirstLoss.ReaderID != "r2" {
		t.Fatalf("first loss = %+v, want r2's unblinding", p.FirstLoss)
	}
	if rep.BreachedPairs != 1 || rep.AllDoubleBlind {
		t.Fatalf("report summary wrong: %+v", rep)
	}
	if rep.FirstLeak != nil {
		t.Fatalf("an unblinding-only breach must not be a leak: %+v", rep.FirstLeak)
	}
	if p.FirstLeak != nil {
		t.Fatalf("pair leak = %+v, want nil for an unblinding", p.FirstLeak)
	}
}

func TestUnblindingAllRevealsEverySample(t *testing.T) {
	in := base()
	in.Readings = []Reading{
		{ID: "a1", ReaderID: "r1", SampleID: "s2", WrittenAt: at(25)},
		{ID: "b1", ReaderID: "r2", SampleID: "s2", WrittenAt: at(25)},
	}
	in.Unblindings = []Unblinding{{ID: "u1", At: at(20), All: true}}
	rep, err := Audit(in)
	if err != nil {
		t.Fatalf("Audit: %v", err)
	}
	p := rep.Pairs[0]
	if p.DoubleBlind || p.Left.Blind || p.Right.Blind {
		t.Fatalf("after a full unblinding neither side can be blind: %+v", p)
	}
	if len(rep.Losses) != len(in.Samples)*len(in.Readers) {
		t.Fatalf("losses = %d, want %d", len(rep.Losses), len(in.Samples)*len(in.Readers))
	}
}

func TestExclusionFromPreKnownKnowledge(t *testing.T) {
	in := base()
	in.Readers = []Reader{
		{ID: "r1", Lab: "lab-a"},
		{ID: "r2", Lab: "lab-b", KnownSamples: []string{"s1", "s2"}},
	}
	in.Readings = []Reading{
		{ID: "a1", ReaderID: "r1", SampleID: "s3", WrittenAt: at(10)},
		{ID: "b1", ReaderID: "r2", SampleID: "s3", WrittenAt: at(10)},
	}
	rep, err := Audit(in)
	if err != nil {
		t.Fatalf("Audit: %v", err)
	}
	p := rep.Pairs[0]
	if !p.Left.Blind {
		t.Fatalf("r1 must be blind: %+v", p.Left)
	}
	if p.Right.Blind {
		t.Fatalf("r2 knew all but one and must deduce s3: %+v", p.Right)
	}
	l := p.Right.Loss
	if l == nil || l.Cause != CauseExclusion || l.GroupID != "g1" {
		t.Fatalf("unexpected loss: %+v", l)
	}
	if l.TrueName != "Gamma" {
		t.Fatalf("true name = %q, want Gamma", l.TrueName)
	}
	if len(l.Basis) != 2 || l.Basis[0].SampleID != "s1" || l.Basis[1].SampleID != "s2" {
		t.Fatalf("basis = %+v, want s1 and s2", l.Basis)
	}
	if l.At != (time.Time{}) {
		t.Fatalf("pre-replay deduction should have zero time, got %v", l.At)
	}
}

func TestExclusionAfterUnblindingInsideGroup(t *testing.T) {
	in := base()
	in.Readers = []Reader{
		{ID: "r1", Lab: "lab-a"},
		{ID: "r2", Lab: "lab-b", KnownSamples: []string{"s1"}},
	}
	in.Readings = []Reading{
		{ID: "a1", ReaderID: "r1", SampleID: "s3", WrittenAt: at(30)},
		{ID: "b1", ReaderID: "r2", SampleID: "s3", WrittenAt: at(30)},
	}
	in.Unblindings = []Unblinding{
		{ID: "u1", At: at(20), Samples: []string{"s2"}, Readers: []string{"r2"}},
	}
	rep, err := Audit(in)
	if err != nil {
		t.Fatalf("Audit: %v", err)
	}
	p := rep.Pairs[0]
	if !p.Left.Blind || p.Right.Blind {
		t.Fatalf("r2 should deduce s3 after learning s2: %+v", p)
	}
	l := p.Right.Loss
	if l == nil || l.Cause != CauseExclusion || l.At != at(20) {
		t.Fatalf("deduction must happen at unblinding time: %+v", l)
	}
	if len(l.Basis) != 2 {
		t.Fatalf("basis = %+v, want s1 and s2", l.Basis)
	}
}

func TestDiscussionTransmitsSharedGroup(t *testing.T) {
	in := base()
	in.Groups = []Group{{ID: "g1", Samples: []string{"s1", "s2", "s3"}}}
	in.Readers = []Reader{
		{ID: "r1", Lab: "lab-a", KnownSamples: []string{"s1"}},
		{ID: "r2", Lab: "lab-b", KnownSamples: []string{"s3"}},
	}
	in.Readings = []Reading{
		{ID: "a1", ReaderID: "r1", SampleID: "s2", WrittenAt: at(40)},
		{ID: "b1", ReaderID: "r2", SampleID: "s2", WrittenAt: at(40)},
	}
	in.Discussions = []Discussion{
		{ID: "d1", FromReaderID: "r1", ToReaderID: "r2", SentAt: at(10), ReceivedAt: at(20), FromGroups: []string{"g1"}, ToGroups: []string{"g1"}},
	}
	// r1 knows s1 and r2 knows s3, so the delivered s1 completes r2's group
	// knowledge and determines s2.
	rep, err := Audit(in)
	if err != nil {
		t.Fatalf("Audit: %v", err)
	}
	p := rep.Pairs[0]
	if !p.Left.Blind {
		t.Fatalf("r1 knows only s1 of three and must stay blind to s2: %+v", p.Left)
	}
	if p.Right.Blind {
		t.Fatalf("r2 should lose blindness through the discussion: %+v", p.Right)
	}
	l := p.Right.Loss
	if l == nil || l.Cause != CauseExclusion || l.At != at(20) || l.GroupID != "g1" {
		t.Fatalf("unexpected right loss: %+v", l)
	}
	if len(l.Basis) != 2 || l.Basis[0].SampleID != "s1" || l.Basis[1].SampleID != "s3" {
		t.Fatalf("basis = %+v, want s1 and s3", l.Basis)
	}
	// The transmission itself must be in the trace before the deduction.
	var transmit *Loss
	for i := range rep.Losses {
		if rep.Losses[i].ReaderID == "r2" && rep.Losses[i].Cause == CauseTransmission {
			transmit = &rep.Losses[i]
		}
	}
	if transmit == nil || transmit.SourceID != "d1" || transmit.FromReaderID != "r1" || transmit.At != at(20) || transmit.SampleID != "s1" {
		t.Fatalf("transmission loss = %+v", transmit)
	}
	if transmit.Order >= l.Order {
		t.Fatalf("transmission order %d must precede deduction order %d", transmit.Order, l.Order)
	}
}

func TestDiscussionDoesNotTransmitUnsharedGroup(t *testing.T) {
	in := base()
	in.Groups = []Group{
		{ID: "g1", Samples: []string{"s1"}},
		{ID: "g2", Samples: []string{"s2"}},
	}
	in.Readers = []Reader{
		{ID: "r1", Lab: "lab-a", KnownSamples: []string{"s1"}},
		{ID: "r2", Lab: "lab-b"},
	}
	in.Readings = []Reading{
		{ID: "a1", ReaderID: "r1", SampleID: "s1", WrittenAt: at(40)},
		{ID: "b1", ReaderID: "r2", SampleID: "s1", WrittenAt: at(40)},
	}
	in.Discussions = []Discussion{
		{ID: "d1", FromReaderID: "r1", ToReaderID: "r2", SentAt: at(10), ReceivedAt: at(20), FromGroups: []string{"g1"}, ToGroups: []string{"g2"}},
	}
	rep, err := Audit(in)
	if err != nil {
		t.Fatalf("Audit: %v", err)
	}
	p := rep.Pairs[0]
	if p.Left.Blind {
		t.Fatalf("r1 pre-knew s1 and must be non-blind: %+v", p.Left)
	}
	if !p.Right.Blind {
		t.Fatalf("nothing shared means r2 stays blind: %+v", p.Right)
	}
	if p.DoubleBlind {
		t.Fatalf("r1 pre-knew s1, so the pair is not double blind: %+v", p)
	}
	if len(rep.Losses) != 1 {
		t.Fatalf("losses = %+v, want only r1's pre-known loss", rep.Losses)
	}
}

func TestTransmissionUsesSendTimeSnapshot(t *testing.T) {
	in := base()
	in.Groups = []Group{{ID: "g1", Samples: []string{"s1", "s2"}}}
	in.Readers = []Reader{
		{ID: "r1", Lab: "lab-a"},
		{ID: "r2", Lab: "lab-b"},
	}
	in.Unblindings = []Unblinding{
		{ID: "u1", At: at(30), Samples: []string{"s2"}, Readers: []string{"r1"}},
	}
	in.Discussions = []Discussion{
		{ID: "d1", FromReaderID: "r1", ToReaderID: "r2", SentAt: at(20), ReceivedAt: at(40), FromGroups: []string{"g1"}, ToGroups: []string{"g1"}},
	}
	// r1 learns s2 only after sending, so the delivered message may carry none.
	in.Readings = []Reading{
		{ID: "b1", ReaderID: "r2", SampleID: "s2", WrittenAt: at(50)},
		{ID: "a1", ReaderID: "r1", SampleID: "s2", WrittenAt: at(50)},
	}
	rep, err := Audit(in)
	if err != nil {
		t.Fatalf("Audit: %v", err)
	}
	for _, l := range rep.Losses {
		if l.ReaderID == "r2" {
			t.Fatalf("r2 must receive nothing because r1 knew nothing at send time: %+v", l)
		}
	}
	p := rep.Pairs[0]
	if !p.Right.Blind {
		t.Fatalf("r2 must remain blind: %+v", p.Right)
	}
}

func TestLossAtExactWritingTimeIsBreach(t *testing.T) {
	in := base()
	in.Readings = []Reading{
		{ID: "a1", ReaderID: "r1", SampleID: "s1", WrittenAt: at(20)},
		{ID: "b1", ReaderID: "r2", SampleID: "s1", WrittenAt: at(19)},
	}
	in.Unblindings = []Unblinding{{ID: "u1", At: at(20), Samples: []string{"s1"}, Readers: []string{"r1"}}}
	rep, err := Audit(in)
	if err != nil {
		t.Fatalf("Audit: %v", err)
	}
	p := rep.Pairs[0]
	if p.Left.Blind {
		t.Fatalf("loss at the exact writing instant is treated as a breach: %+v", p.Left)
	}
	if !p.Right.Blind {
		t.Fatalf("r2 wrote one minute earlier and stays blind: %+v", p.Right)
	}
}

func TestReportFirstLossIsChronological(t *testing.T) {
	in := base()
	in.Groups = []Group{{ID: "g1", Samples: []string{"s1", "s2"}}}
	in.Readings = []Reading{
		{ID: "a1", ReaderID: "r1", SampleID: "s1", WrittenAt: at(60)},
		{ID: "b1", ReaderID: "r2", SampleID: "s1", WrittenAt: at(60)},
	}
	in.Unblindings = []Unblinding{
		{ID: "late", At: at(40), Samples: []string{"s1"}, Readers: []string{"r2"}},
		{ID: "early", At: at(10), Samples: []string{"s2"}, Readers: []string{"r1"}},
	}
	rep, err := Audit(in)
	if err != nil {
		t.Fatalf("Audit: %v", err)
	}
	if rep.FirstLoss == nil || rep.FirstLoss.SourceID != "early" || rep.FirstLoss.ReaderID != "r1" {
		t.Fatalf("first loss = %+v, want early unblinding to r1", rep.FirstLoss)
	}
	for i, l := range rep.Losses {
		if l.Order != i {
			t.Fatalf("loss[%d].Order = %d", i, l.Order)
		}
	}
	// The early unblinding told r1 about s2, and g1 has two members, so r1
	// deduces s1 at the same instant.
	var deduced int
	for _, l := range rep.Losses {
		if l.ReaderID == "r1" && l.Cause == CauseExclusion {
			deduced++
			if l.At != at(10) || l.GroupID != "g1" {
				t.Fatalf("unexpected deduction: %+v", l)
			}
		}
	}
	if deduced != 1 {
		t.Fatalf("r1 should deduce exactly s1, deduced %d", deduced)
	}
	// The late unblinding to r2 cascades the same way, so the trace has four
	// entries: early, r1's deduction, late, r2's deduction.
	if len(rep.Losses) != 4 {
		t.Fatalf("losses = %+v, want four entries", rep.Losses)
	}
	for _, l := range rep.Losses {
		if l.ReaderID == "r2" && l.Cause == CauseExclusion && l.At != at(40) {
			t.Fatalf("r2's deduction must happen at the late unblinding: %+v", l)
		}
	}
	p := rep.Pairs[0]
	if p.DoubleBlind || p.Left.Blind || p.Right.Blind {
		t.Fatalf("pair must be breached on both sides: %+v", p)
	}
	if len(p.Breaches) != 2 {
		t.Fatalf("breaches = %+v, want both sides", p.Breaches)
	}
	if p.FirstLoss == nil || p.FirstLoss.At != at(10) || p.FirstLoss.ReaderID != "r1" || p.FirstLoss.Cause != CauseExclusion {
		t.Fatalf("pair first loss = %+v, want r1's deduction at the early unblinding", p.FirstLoss)
	}
}

func TestAutoPairingSkipsAmbiguousReadings(t *testing.T) {
	in := base()
	in.Readings = []Reading{
		{ID: "a1", ReaderID: "r1", SampleID: "s1", WrittenAt: at(10)},
		{ID: "a2", ReaderID: "r1", SampleID: "s1", WrittenAt: at(11)},
		{ID: "b1", ReaderID: "r2", SampleID: "s1", WrittenAt: at(12)},
		{ID: "b2", ReaderID: "r2", SampleID: "s2", WrittenAt: at(12)},
		{ID: "c1", ReaderID: "r1", SampleID: "s2", WrittenAt: at(13)},
	}
	rep, err := Audit(in)
	if err != nil {
		t.Fatalf("Audit: %v", err)
	}
	// s1 has two readings from lab-a, so it is ambiguous and skipped. s2 has
	// one per lab and must be paired.
	if len(rep.Pairs) != 1 {
		t.Fatalf("pairs = %+v, want only s2", rep.Pairs)
	}
	if rep.Pairs[0].SampleID != "s2" {
		t.Fatalf("paired %q, want s2", rep.Pairs[0].SampleID)
	}
	if rep.Pairs[0].ID != "c1::b2" {
		t.Fatalf("auto id = %q", rep.Pairs[0].ID)
	}
}

func TestExplicitComparison(t *testing.T) {
	in := base()
	in.Readings = []Reading{
		{ID: "a1", ReaderID: "r1", SampleID: "s2", WrittenAt: at(10)},
		{ID: "b1", ReaderID: "r2", SampleID: "s2", WrittenAt: at(10)},
	}
	in.Comparisons = []Comparison{{ID: "cmp", LeftReadingID: "b1", RightReadingID: "a1"}}
	rep, err := Audit(in)
	if err != nil {
		t.Fatalf("Audit: %v", err)
	}
	if len(rep.Pairs) != 1 || rep.Pairs[0].ID != "cmp" {
		t.Fatalf("pairs = %+v", rep.Pairs)
	}
	if rep.Pairs[0].Left.ReaderID != "r2" || rep.Pairs[0].Right.ReaderID != "r1" {
		t.Fatalf("explicit left/right order not respected: %+v", rep.Pairs[0])
	}
}

func TestValidationRejectsBadInput(t *testing.T) {
	cases := []struct {
		name string
		in   Input
		msg  string
	}{
		{
			name: "different samples",
			in: func() Input {
				in := base()
				in.Readings = []Reading{
					{ID: "a1", ReaderID: "r1", SampleID: "s1", WrittenAt: at(10)},
					{ID: "b1", ReaderID: "r2", SampleID: "s2", WrittenAt: at(10)},
				}
				in.Comparisons = []Comparison{{LeftReadingID: "a1", RightReadingID: "b1"}}
				return in
			}(),
			msg: "different samples",
		},
		{
			name: "same reader",
			in: func() Input {
				in := base()
				in.Readings = []Reading{
					{ID: "a1", ReaderID: "r1", SampleID: "s1", WrittenAt: at(10)},
					{ID: "a2", ReaderID: "r1", SampleID: "s1", WrittenAt: at(11)},
				}
				in.Comparisons = []Comparison{{LeftReadingID: "a1", RightReadingID: "a2"}}
				return in
			}(),
			msg: "share reader",
		},
		{
			name: "received before sent",
			in: func() Input {
				in := base()
				in.Discussions = []Discussion{{ID: "d1", FromReaderID: "r1", ToReaderID: "r2", SentAt: at(20), ReceivedAt: at(10), FromGroups: []string{"g1"}, ToGroups: []string{"g1"}}}
				return in
			}(),
			msg: "received before it is sent",
		},
		{
			name: "duplicate true name in group",
			in: func() Input {
				in := base()
				in.Samples["s2"] = "Alpha"
				return in
			}(),
			msg: "distinct true names",
		},
		{
			name: "unknown group",
			in: func() Input {
				in := base()
				in.Comparisons = []Comparison{{LeftReadingID: "a1", RightReadingID: "b1"}}
				in.Readings = []Reading{
					{ID: "a1", ReaderID: "r1", SampleID: "s1", WrittenAt: at(10)},
					{ID: "b1", ReaderID: "r2", SampleID: "s1", WrittenAt: at(10)},
				}
				in.Groups = append(in.Groups, Group{ID: "g9", Samples: []string{"s1"}})
				in.Unblindings = []Unblinding{{ID: "u1", At: at(5), Groups: []string{"nope"}}}
				return in
			}(),
			msg: "unknown group",
		},
		{
			name: "zero written time",
			in: func() Input {
				in := base()
				in.Readings = []Reading{{ID: "a1", ReaderID: "r1", SampleID: "s1"}}
				return in
			}(),
			msg: "zero written_at",
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			_, err := Audit(tc.in)
			if err == nil {
				t.Fatalf("expected error containing %q", tc.msg)
			}
			if !strings.Contains(err.Error(), tc.msg) {
				t.Fatalf("error %q does not contain %q", err, tc.msg)
			}
			if strings.Contains(err.Error(), "unknown group") {
				// Case exercises multiple problems; the joined error must list
				// each one rather than stop at the first.
				if !strings.Contains(err.Error(), "unblinding") {
					t.Fatalf("joined error missing unblinding problem: %q", err)
				}
			}
		})
	}
}

func TestEmptyInputReturnsEmptyReport(t *testing.T) {
	rep, err := Audit(Input{})
	if err != nil {
		t.Fatalf("Audit: %v", err)
	}
	if len(rep.Pairs) != 0 || len(rep.Losses) != 0 || rep.FirstLoss != nil {
		t.Fatalf("empty input produced %+v", rep)
	}
	if !rep.AllDoubleBlind {
		t.Fatalf("vacuously true should hold")
	}
	if rep.FirstLoss != nil || rep.FirstLeak != nil {
		t.Fatalf("empty input must not report a leak: %+v", rep)
	}
}

func TestFirstLeakPrefersTransmissionOrExclusion(t *testing.T) {
	in := base()
	in.Groups = []Group{{ID: "g1", Samples: []string{"s1", "s2"}}}
	in.Readers = []Reader{
		{ID: "r1", Lab: "lab-a"},
		{ID: "r2", Lab: "lab-b"},
	}
	in.Readings = []Reading{
		{ID: "a1", ReaderID: "r1", SampleID: "s2", WrittenAt: at(60)},
		{ID: "b1", ReaderID: "r2", SampleID: "s2", WrittenAt: at(60)},
	}
	// A deliberate unblinding of r1 to s1 happens first; r1 then excludes s2
	// through the group. The unblinding is the earliest loss, but the earliest
	// transmission-or-exclusion leak is r1's deduction.
	in.Unblindings = []Unblinding{{ID: "u1", At: at(10), Samples: []string{"s1"}, Readers: []string{"r1"}}}
	rep, err := Audit(in)
	if err != nil {
		t.Fatalf("Audit: %v", err)
	}
	if rep.FirstLoss == nil || rep.FirstLoss.Cause != CauseUnblinding || rep.FirstLoss.At != at(10) {
		t.Fatalf("first loss = %+v, want the u1 unblinding", rep.FirstLoss)
	}
	if rep.FirstLeak == nil || rep.FirstLeak.Cause != CauseExclusion || rep.FirstLeak.ReaderID != "r1" || rep.FirstLeak.At != at(10) || rep.FirstLeak.GroupID != "g1" {
		t.Fatalf("first leak = %+v, want r1's exclusion through g1", rep.FirstLeak)
	}
}

func TestUnblindingToSelectedReadersOnly(t *testing.T) {
	in := base()
	in.Readers = []Reader{
		{ID: "r1", Lab: "lab-a"},
		{ID: "r2", Lab: "lab-b"},
	}
	in.Readings = []Reading{
		{ID: "a1", ReaderID: "r1", SampleID: "s1", WrittenAt: at(30)},
		{ID: "b1", ReaderID: "r2", SampleID: "s1", WrittenAt: at(30)},
	}
	in.Unblindings = []Unblinding{{ID: "u1", At: at(20), Samples: []string{"s1"}, Readers: []string{"r1"}}}
	rep, err := Audit(in)
	if err != nil {
		t.Fatalf("Audit: %v", err)
	}
	p := rep.Pairs[0]
	if p.Left.Blind {
		t.Fatalf("r1 received the unblinding: %+v", p.Left)
	}
	if !p.Right.Blind {
		t.Fatalf("r2 was not a target and must stay blind: %+v", p.Right)
	}
}

func TestUnblindingByGroupExpandsMembers(t *testing.T) {
	in := base()
	in.Groups = []Group{{ID: "g1", Samples: []string{"s1", "s2"}}}
	in.Readings = []Reading{
		{ID: "a1", ReaderID: "r1", SampleID: "s2", WrittenAt: at(30)},
		{ID: "b1", ReaderID: "r2", SampleID: "s2", WrittenAt: at(30)},
	}
	in.Unblindings = []Unblinding{{ID: "u1", At: at(20), Groups: []string{"g1"}, Readers: []string{"r1"}}}
	rep, err := Audit(in)
	if err != nil {
		t.Fatalf("Audit: %v", err)
	}
	// Unblinding the whole group reveals s1 and s2 to r1 directly.
	for _, l := range rep.Losses {
		if l.ReaderID == "r1" && l.SampleID == "s2" && l.Cause != CauseUnblinding {
			t.Fatalf("r1 must learn s2 by unblinding, got %+v", l)
		}
	}
	p := rep.Pairs[0]
	if p.Left.Blind || !p.Right.Blind {
		t.Fatalf("only r1 was unblinded: %+v", p)
	}
}

func TestPreKnownCanCascadeBeforeReplay(t *testing.T) {
	in := base()
	in.Groups = []Group{{ID: "g1", Samples: []string{"s1", "s2"}}}
	in.Readers = []Reader{
		{ID: "r1", Lab: "lab-a", KnownSamples: []string{"s1"}},
		{ID: "r2", Lab: "lab-b"},
	}
	in.Readings = []Reading{
		{ID: "a1", ReaderID: "r1", SampleID: "s2", WrittenAt: at(10)},
		{ID: "b1", ReaderID: "r2", SampleID: "s2", WrittenAt: at(10)},
	}
	rep, err := Audit(in)
	if err != nil {
		t.Fatalf("Audit: %v", err)
	}
	var sawPre, sawExclusion bool
	for _, l := range rep.Losses {
		if l.ReaderID != "r1" {
			continue
		}
		switch l.Cause {
		case CausePreKnown:
			if l.SampleID != "s1" || l.At != (time.Time{}) {
				t.Fatalf("pre-known loss = %+v", l)
			}
			sawPre = true
		case CauseExclusion:
			if l.SampleID != "s2" || l.At != (time.Time{}) {
				t.Fatalf("exclusion loss = %+v", l)
			}
			sawExclusion = true
		}
	}
	if !sawPre || !sawExclusion {
		t.Fatalf("expected pre-known and zero-time exclusion, got %+v", rep.Losses)
	}
	if rep.FirstLoss == nil || rep.FirstLoss.Cause != CausePreKnown {
		t.Fatalf("first loss = %+v", rep.FirstLoss)
	}
	if rep.FirstLeak == nil || rep.FirstLeak.Cause != CauseExclusion {
		t.Fatalf("first leak = %+v", rep.FirstLeak)
	}
}

func TestDiscussionOnlyCarriesSamplesTheReceiverMentions(t *testing.T) {
	in := base()
	in.Samples["s4"] = "Delta"
	in.Groups = []Group{
		{ID: "g1", Samples: []string{"s1", "s2", "s3"}},
		{ID: "g2", Samples: []string{"s4"}},
	}
	in.Readers = []Reader{
		{ID: "r1", Lab: "lab-a", KnownSamples: []string{"s1"}},
		{ID: "r2", Lab: "lab-b"},
	}
	in.Readings = []Reading{
		{ID: "a1", ReaderID: "r1", SampleID: "s1", WrittenAt: at(40)},
		{ID: "b1", ReaderID: "r2", SampleID: "s1", WrittenAt: at(40)},
	}
	in.Discussions = []Discussion{
		{ID: "d1", FromReaderID: "r1", ToReaderID: "r2", SentAt: at(10), ReceivedAt: at(20),
			FromGroups: []string{"g1", "g2"}, ToGroups: []string{"g1"}},
	}
	rep, err := Audit(in)
	if err != nil {
		t.Fatalf("Audit: %v", err)
	}
	// r2 receives s1 through the shared g1. g2 is not shared, so r2 learns
	// nothing about s4, and g1 still has two unknown members, so no exclusion.
	if rep.Pairs[0].Right.Blind {
		t.Fatalf("r2 received s1 and must be non-blind: %+v", rep.Pairs[0].Right)
	}
	var got []string
	for _, l := range rep.Losses {
		if l.ReaderID == "r2" {
			got = append(got, l.SampleID+":"+string(l.Cause))
		}
	}
	want := []string{"s1:transmission"}
	if fmt.Sprint(got) != fmt.Sprint(want) {
		t.Fatalf("r2 losses = %v, want %v", got, want)
	}
	if len(rep.Losses) != 2 {
		t.Fatalf("losses = %+v, want r1's pre-known plus r2's transmission", rep.Losses)
	}
}

func TestSameTimestampOrderIsDeterministic(t *testing.T) {
	// An unblinding to the sender and a message sent at the same instant: the
	// unblinding is applied first, so the sender's snapshot already contains
	// the newly learned sample.
	in := base()
	in.Groups = []Group{{ID: "g1", Samples: []string{"s1", "s2"}}}
	in.Readers = []Reader{
		{ID: "r1", Lab: "lab-a"},
		{ID: "r2", Lab: "lab-b"},
	}
	in.Unblindings = []Unblinding{{ID: "u1", At: at(20), Samples: []string{"s1"}, Readers: []string{"r1"}}}
	in.Discussions = []Discussion{
		{ID: "d1", FromReaderID: "r1", ToReaderID: "r2", SentAt: at(20), ReceivedAt: at(30), FromGroups: []string{"g1"}, ToGroups: []string{"g1"}},
	}
	in.Readings = []Reading{
		{ID: "a1", ReaderID: "r1", SampleID: "s2", WrittenAt: at(40)},
		{ID: "b1", ReaderID: "r2", SampleID: "s2", WrittenAt: at(40)},
	}
	rep, err := Audit(in)
	if err != nil {
		t.Fatalf("Audit: %v", err)
	}
	var transmitted *Loss
	for i := range rep.Losses {
		if rep.Losses[i].ReaderID == "r2" && rep.Losses[i].SampleID == "s1" {
			transmitted = &rep.Losses[i]
		}
	}
	if transmitted == nil || transmitted.Cause != CauseTransmission || transmitted.At != at(30) {
		t.Fatalf("r2 transmission = %+v, want s1 delivered at 30", transmitted)
	}
	if rep.Pairs[0].Right.Blind {
		// r2 receives s1 at 30; g1 then determines s2, so r2 is not blind.
		t.Fatalf("r2 should deduce s2: %+v", rep.Pairs[0].Right)
	}
	if len(rep.Losses) > 0 && rep.Losses[len(rep.Losses)-1].Cause == CauseUnblinding {
		t.Fatalf("unexpected trailing unblinding: %+v", rep.Losses)
	}
}

func TestExclusionRequiresAllButOne(t *testing.T) {
	in := base()
	in.Groups = []Group{{ID: "g1", Samples: []string{"s1", "s2", "s3"}}}
	in.Readers = []Reader{
		{ID: "r1", Lab: "lab-a"},
		{ID: "r2", Lab: "lab-b", KnownSamples: []string{"s1"}},
	}
	in.Readings = []Reading{
		{ID: "a1", ReaderID: "r1", SampleID: "s3", WrittenAt: at(10)},
		{ID: "b1", ReaderID: "r2", SampleID: "s3", WrittenAt: at(10)},
	}
	rep, err := Audit(in)
	if err != nil {
		t.Fatalf("Audit: %v", err)
	}
	// r2 knows 1 of 3, so s3 is still ambiguous between s2 and s3.
	if !rep.Pairs[0].Right.Blind {
		t.Fatalf("two unknowns remain, so r2 must stay blind: %+v", rep.Pairs[0].Right)
	}
	if len(rep.Losses) != 1 {
		t.Fatalf("losses = %+v, want only the pre-known one", rep.Losses)
	}
}

func TestSingleMemberGroupNeverDeduces(t *testing.T) {
	in := base()
	in.Groups = []Group{{ID: "g1", Samples: []string{"s1"}}}
	in.Readers = []Reader{
		{ID: "r1", Lab: "lab-a"},
		{ID: "r2", Lab: "lab-b"},
	}
	in.Readings = []Reading{
		{ID: "a1", ReaderID: "r1", SampleID: "s1", WrittenAt: at(10)},
		{ID: "b1", ReaderID: "r2", SampleID: "s1", WrittenAt: at(10)},
	}
	in.Discussions = []Discussion{
		{ID: "d1", FromReaderID: "r1", ToReaderID: "r2", SentAt: at(1), ReceivedAt: at(2), FromGroups: []string{"g1"}, ToGroups: []string{"g1"}},
	}
	rep, err := Audit(in)
	if err != nil {
		t.Fatalf("Audit: %v", err)
	}
	if len(rep.Losses) != 0 {
		t.Fatalf("a one-member group transmits no knowledge: %+v", rep.Losses)
	}
	if !rep.Pairs[0].DoubleBlind {
		t.Fatalf("pair should stay double blind: %+v", rep.Pairs[0])
	}
}

func TestDuplicateIdentifiersRejected(t *testing.T) {
	in := base()
	in.Unblindings = []Unblinding{
		{ID: "u1", At: at(1), Samples: []string{"s1"}, Readers: []string{"r1"}},
		{ID: "u1", At: at(2), Samples: []string{"s2"}, Readers: []string{"r1"}},
	}
	if _, err := Audit(in); err == nil || !strings.Contains(err.Error(), "duplicate unblinding id") {
		t.Fatalf("duplicate unblinding id not rejected: %v", err)
	}

	in = base()
	in.Discussions = []Discussion{
		{ID: "d1", FromReaderID: "r1", ToReaderID: "r2", SentAt: at(1), ReceivedAt: at(2)},
		{ID: "d1", FromReaderID: "r1", ToReaderID: "r2", SentAt: at(3), ReceivedAt: at(4)},
	}
	if _, err := Audit(in); err == nil || !strings.Contains(err.Error(), "duplicate discussion id") {
		t.Fatalf("duplicate discussion id not rejected: %v", err)
	}
}

func TestPairFirstLeakIsTransmissionOrExclusion(t *testing.T) {
	in := base()
	in.Groups = []Group{{ID: "g1", Samples: []string{"s1", "s2"}}}
	in.Readers = []Reader{
		{ID: "r1", Lab: "lab-a"},
		{ID: "r2", Lab: "lab-b"},
	}
	in.Readings = []Reading{
		{ID: "a1", ReaderID: "r1", SampleID: "s2", WrittenAt: at(60)},
		{ID: "b1", ReaderID: "r2", SampleID: "s2", WrittenAt: at(60)},
	}
	in.Unblindings = []Unblinding{{ID: "u1", At: at(10), Samples: []string{"s1"}, Readers: []string{"r1"}}}
	rep, err := Audit(in)
	if err != nil {
		t.Fatalf("Audit: %v", err)
	}
	p := rep.Pairs[0]
	if p.FirstLoss == nil || p.FirstLoss.Cause != CauseExclusion || p.FirstLoss.At != at(10) {
		t.Fatalf("pair first loss = %+v, want r1's exclusion", p.FirstLoss)
	}
	if p.FirstLeak == nil || p.FirstLeak.Cause != CauseExclusion || p.FirstLeak.GroupID != "g1" {
		t.Fatalf("pair first leak = %+v, want the exclusion through g1", p.FirstLeak)
	}
	if len(p.Breaches) != 1 {
		// r2 was never unblinded, so only r1's side of the pair is breached.
		t.Fatalf("breaches = %+v, want only r1", p.Breaches)
	}
}

func TestTransmissionChain(t *testing.T) {
	in := Input{
		Samples: map[string]string{"s1": "Alpha", "s2": "Beta", "s3": "Gamma"},
		Groups:  []Group{{ID: "g1", Samples: []string{"s1", "s2", "s3"}}},
		Readers: []Reader{
			{ID: "a", Lab: "lab-a", KnownSamples: []string{"s1", "s2"}},
			{ID: "b", Lab: "lab-b"},
			{ID: "c", Lab: "lab-b"},
		},
		Readings: []Reading{
			{ID: "a1", ReaderID: "a", SampleID: "s3", WrittenAt: at(60)},
			{ID: "b1", ReaderID: "b", SampleID: "s3", WrittenAt: at(60)},
			{ID: "c1", ReaderID: "c", SampleID: "s3", WrittenAt: at(60)},
		},
		Discussions: []Discussion{
			{ID: "ab", FromReaderID: "a", ToReaderID: "b", SentAt: at(10), ReceivedAt: at(20), FromGroups: []string{"g1"}, ToGroups: []string{"g1"}},
			{ID: "bc", FromReaderID: "b", ToReaderID: "c", SentAt: at(30), ReceivedAt: at(40), FromGroups: []string{"g1"}, ToGroups: []string{"g1"}},
		},
	}
	rep, err := Audit(in)
	if err != nil {
		t.Fatalf("Audit: %v", err)
	}
	// a pre-knows two of three and deduces s3 at review start.
	var aLoss *Loss
	for i := range rep.Losses {
		if rep.Losses[i].ReaderID == "a" && rep.Losses[i].SampleID == "s3" {
			aLoss = &rep.Losses[i]
		}
	}
	if aLoss == nil || aLoss.Cause != CauseExclusion || aLoss.At != (time.Time{}) {
		t.Fatalf("a's deduction = %+v", aLoss)
	}
	// b receives all three from a, and c receives them from b. No further
	// deduction is needed at either hop.
	bTrans, cTrans := map[string]bool{}, false
	for _, l := range rep.Losses {
		if l.Cause != CauseTransmission {
			continue
		}
		if l.ReaderID == "b" && l.SourceID == "ab" {
			bTrans[l.SampleID] = true
		}
		if l.ReaderID == "c" && l.SourceID == "bc" {
			cTrans = true
			if l.FromReaderID != "b" || l.At != at(40) {
				t.Fatalf("c's transmission = %+v", l)
			}
		}
	}
	if len(bTrans) != 3 {
		t.Fatalf("b transmissions = %v, want s1, s2, s3", bTrans)
	}
	if !cTrans {
		t.Fatalf("c received nothing")
	}
	if len(rep.Losses) != 2+1+3+3 {
		t.Fatalf("losses = %d, want a's two pre-known plus one deduction and two three-sample hops", len(rep.Losses))
	}
	// The comparison between b and c must be breached on both sides.
	for _, p := range rep.Pairs {
		if p.Left.ReaderID == "b" && p.Right.ReaderID == "c" {
			if p.DoubleBlind || p.Left.Blind || p.Right.Blind {
				t.Fatalf("pair b/c = %+v, want both sides non-blind", p)
			}
		}
	}
}

func TestJSONRoundTrip(t *testing.T) {
	in := base()
	in.Readings = []Reading{
		{ID: "a1", ReaderID: "r1", SampleID: "s1", WrittenAt: at(10), Opinion: "positive"},
		{ID: "b1", ReaderID: "r2", SampleID: "s1", WrittenAt: at(30), Opinion: "negative"},
	}
	in.Unblindings = []Unblinding{{ID: "u1", At: at(20), Samples: []string{"s1"}, Readers: []string{"r2"}}}
	rep, err := Audit(in)
	if err != nil {
		t.Fatalf("Audit: %v", err)
	}
	blob, err := json.Marshal(rep)
	if err != nil {
		t.Fatalf("marshal: %v", err)
	}
	var back Report
	if err := json.Unmarshal(blob, &back); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}
	if !reflect.DeepEqual(rep, back) {
		t.Fatalf("round trip changed the report")
	}
	if !strings.Contains(string(blob), `"double_blind":false`) {
		t.Fatalf("expected a false double_blind field in %s", blob)
	}
}

func TestDeterministicAcrossRuns(t *testing.T) {
	in := base()
	in.Groups = []Group{{ID: "g1", Samples: []string{"s1", "s2", "s3"}}}
	in.Readers = []Reader{
		{ID: "r1", Lab: "lab-a", KnownSamples: []string{"s2"}},
		{ID: "r2", Lab: "lab-b"},
	}
	in.Readings = []Reading{
		{ID: "a1", ReaderID: "r1", SampleID: "s1", WrittenAt: at(10)},
		{ID: "b1", ReaderID: "r2", SampleID: "s1", WrittenAt: at(10)},
	}
	in.Unblindings = []Unblinding{{ID: "u1", At: at(5), Samples: []string{"s3"}, Readers: []string{"r2"}}}
	var first string
	for i := 0; i < 20; i++ {
		rep, err := Audit(in)
		if err != nil {
			t.Fatalf("Audit: %v", err)
		}
		got := fmt.Sprintf("%+v|%+v|%+v", rep.Pairs, rep.Losses, rep.FirstLeak)
		if i == 0 {
			first = got
			continue
		}
		if got != first {
			t.Fatalf("run %d differs:\n%s\n%s", i, first, got)
		}
	}
}

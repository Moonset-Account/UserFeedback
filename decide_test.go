package certassoc_test

import (
	"bytes"
	"reflect"
	"sync"
	"testing"

	"certassoc"
)

const serviceMX = "mx.example.com"

// TestDecide_PublicTrust_AllEncodingCombinations exercises every selector /
// match-mode / target combination for the public-trust usage against a chain
// that fully passed public validation.
func TestDecide_PublicTrust_AllEncodingCombinations(t *testing.T) {
	w := buildWorld(t)

	cases := []struct {
		name      string
		target    certassoc.TargetKind
		cert      *certassoc.Certificate
		certIndex int
		selector  certassoc.Selector
		match     certassoc.MatchMode
	}{
		{"leaf-whole-cert-raw", certassoc.TargetLeaf, w.pubLeaf.wrapped, 0, certassoc.SelectorWholeCert, certassoc.MatchRaw},
		{"leaf-whole-cert-sha256", certassoc.TargetLeaf, w.pubLeaf.wrapped, 0, certassoc.SelectorWholeCert, certassoc.MatchSHA256},
		{"leaf-public-key-raw", certassoc.TargetLeaf, w.pubLeaf.wrapped, 0, certassoc.SelectorPublicKey, certassoc.MatchRaw},
		{"leaf-public-key-sha256", certassoc.TargetLeaf, w.pubLeaf.wrapped, 0, certassoc.SelectorPublicKey, certassoc.MatchSHA256},
		{"ca-anchor-whole-cert-raw", certassoc.TargetAnchor, w.pubCA.wrapped, 1, certassoc.SelectorWholeCert, certassoc.MatchRaw},
		{"root-anchor-public-key-sha256", certassoc.TargetAnchor, w.pubRoot.wrapped, 2, certassoc.SelectorPublicKey, certassoc.MatchSHA256},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			rec := mustRecord(t, certassoc.UsagePublicPKIX, tc.target, tc.selector, tc.match, tc.cert)
			in := certassoc.DecideInput{
				DNS:         certassoc.DNSResult{Status: certassoc.DNSStatusSecure, Records: []certassoc.AssociationRecord{rec}},
				ServiceName: serviceMX,
				Chains:      []certassoc.Chain{w.pubChain},
			}
			d := certassoc.Decide(in)
			if d.Outcome != certassoc.OutcomeUsable || d.Reason != certassoc.ReasonMatched {
				t.Fatalf("want usable/matched, got outcome=%q reason=%q evaluations=%+v", d.Outcome, d.Reason, d.Evaluations)
			}
			if d.Selected == nil {
				t.Fatal("Selected must be retained on a usable decision")
			}
			sel := d.Selected
			if sel.RecordIndex != 0 || sel.ChainIndex != 0 || sel.CertIndex != tc.certIndex {
				t.Fatalf("unexpected indexes record=%d chain=%d cert=%d; want 0/0/%d",
					sel.RecordIndex, sel.ChainIndex, sel.CertIndex, tc.certIndex)
			}
			if sel.Record.Target != tc.target || sel.Record.Selector != tc.selector || sel.Record.Match != tc.match {
				t.Fatalf("selected record attributes not retained: %+v", sel.Record)
			}
			if !reflect.DeepEqual(sel.Record, rec) {
				t.Fatal("selected record must be retained verbatim")
			}
			if sel.MatchedFingerprint != tc.cert.Fingerprint() {
				t.Fatalf("fingerprint=%q want %q", sel.MatchedFingerprint, tc.cert.Fingerprint())
			}
			if sel.ChainID != w.pubChain.ID || !reflect.DeepEqual(sel.Chain, w.pubChain) {
				t.Fatalf("selected chain not retained: id=%q want %q", sel.ChainID, w.pubChain.ID)
			}
		})
	}
}

// TestDecide_SelfAnchor_MatchAndVerifiedName covers the self-anchored usage:
// the matching anchor must be on the same chain and the delivery name must be
// among the names verified under that anchor.
func TestDecide_SelfAnchor_MatchAndVerifiedName(t *testing.T) {
	w := buildWorld(t)

	t.Run("whole-cert-sha256-exact-name", func(t *testing.T) {
		rec := mustRecord(t, certassoc.UsageSelfAnchor, certassoc.TargetAnchor,
			certassoc.SelectorWholeCert, certassoc.MatchSHA256, w.privAnchor.wrapped)
		d := certassoc.Decide(certassoc.DecideInput{
			DNS:         certassoc.DNSResult{Status: certassoc.DNSStatusSecure, Records: []certassoc.AssociationRecord{rec}},
			ServiceName: serviceMX,
			Chains:      []certassoc.Chain{w.privChain},
		})
		if d.Outcome != certassoc.OutcomeUsable || d.Selected == nil {
			t.Fatalf("want usable, got %q/%q evals=%+v", d.Outcome, d.Reason, d.Evaluations)
		}
		sel := d.Selected
		if sel.ChainIndex != 0 || sel.CertIndex != 1 {
			t.Fatalf("want anchor at chain 0 cert index 1, got chain=%d cert=%d", sel.ChainIndex, sel.CertIndex)
		}
		if sel.MatchedFingerprint != w.privAnchor.wrapped.Fingerprint() {
			t.Fatal("matched fingerprint must be the private anchor")
		}
		if sel.VerifiedName != serviceMX {
			t.Fatalf("VerifiedName=%q want %q", sel.VerifiedName, serviceMX)
		}
	})

	t.Run("public-key-raw", func(t *testing.T) {
		rec := mustRecord(t, certassoc.UsageSelfAnchor, certassoc.TargetAnchor,
			certassoc.SelectorPublicKey, certassoc.MatchRaw, w.privAnchor.wrapped)
		d := certassoc.Decide(certassoc.DecideInput{
			DNS:         certassoc.DNSResult{Status: certassoc.DNSStatusSecure, Records: []certassoc.AssociationRecord{rec}},
			ServiceName: serviceMX,
			Chains:      []certassoc.Chain{w.privChain},
		})
		if d.Outcome != certassoc.OutcomeUsable {
			t.Fatalf("want usable for SPKI raw match, got %q/%q", d.Outcome, d.Reason)
		}
	})

	wildcardChain := certassoc.Chain{
		ID:    "wildcard-anchor-chain",
		Certs: w.privChain.Certs,
		AnchorChecks: []certassoc.AnchorVerification{
			{Anchor: w.privAnchor.wrapped, VerifiedNames: []string{"*.example.com"}},
		},
	}
	rec := mustRecord(t, certassoc.UsageSelfAnchor, certassoc.TargetAnchor,
		certassoc.SelectorWholeCert, certassoc.MatchRaw, w.privAnchor.wrapped)

	for _, name := range []string{"mx.example.com", "MX.EXAMPLE.COM", "mx.example.com."} {
		t.Run("wildcard-covers-"+name, func(t *testing.T) {
			d := certassoc.Decide(certassoc.DecideInput{
				DNS:         certassoc.DNSResult{Status: certassoc.DNSStatusSecure, Records: []certassoc.AssociationRecord{rec}},
				ServiceName: name,
				Chains:      []certassoc.Chain{wildcardChain},
			})
			if d.Outcome != certassoc.OutcomeUsable {
				t.Fatalf("name %q should be covered by *.example.com: got %q/%q evals=%+v", name, d.Outcome, d.Reason, d.Evaluations)
			}
		})
	}

	for _, name := range []string{"example.com", "a.b.example.com", "evil.com", ""} {
		t.Run("wildcard-rejects-"+name, func(t *testing.T) {
			d := certassoc.Decide(certassoc.DecideInput{
				DNS:         certassoc.DNSResult{Status: certassoc.DNSStatusSecure, Records: []certassoc.AssociationRecord{rec}},
				ServiceName: name,
				Chains:      []certassoc.Chain{wildcardChain},
			})
			if d.Outcome != certassoc.OutcomeDefer || d.Reason != certassoc.ReasonAuthenticatedMismatch {
				t.Fatalf("name %q must not be covered: got %q/%q", name, d.Outcome, d.Reason)
			}
			ev := findRecordStatus(d, 0)
			if ev.Status != certassoc.RecordStatusIneligible {
				t.Fatalf("want ineligible (bytes matched, name failed), got %q detail=%s", ev.Status, ev.Detail)
			}
		})
	}
}

// TestDecide_DNSStatusGates pins the mapping of the four DNS verification
// states (plus an unknown defensive value) to conclusions.
func TestDecide_DNSStatusGates(t *testing.T) {
	w := buildWorld(t)
	wouldMatch := mustRecord(t, certassoc.UsagePublicPKIX, certassoc.TargetLeaf,
		certassoc.SelectorWholeCert, certassoc.MatchRaw, w.pubLeaf.wrapped)

	cases := []struct {
		name        string
		status      certassoc.DNSStatus
		records     []certassoc.AssociationRecord
		wantOutcome certassoc.Outcome
		wantReason  certassoc.Reason
	}{
		{"proven-no-records", certassoc.DNSStatusProvenNoRecords, nil,
			certassoc.OutcomeOrdinary, certassoc.ReasonAuthenticatedNoRecords},
		{"proven-no-records-even-if-records-carried", certassoc.DNSStatusProvenNoRecords,
			[]certassoc.AssociationRecord{wouldMatch},
			certassoc.OutcomeOrdinary, certassoc.ReasonAuthenticatedNoRecords},
		{"indeterminate-defers", certassoc.DNSStatusIndeterminate,
			[]certassoc.AssociationRecord{wouldMatch},
			certassoc.OutcomeDefer, certassoc.ReasonDNSIndeterminate},
		{"invalid-defers", certassoc.DNSStatusInvalid,
			[]certassoc.AssociationRecord{wouldMatch},
			certassoc.OutcomeDefer, certassoc.ReasonDNSInvalid},
		{"secure-empty-rrset-ordinary", certassoc.DNSStatusSecure, nil,
			certassoc.OutcomeOrdinary, certassoc.ReasonSecureEmptyRRSet},
		{"unknown-status-defers", certassoc.DNSStatus("mystery-state"),
			[]certassoc.AssociationRecord{wouldMatch},
			certassoc.OutcomeDefer, certassoc.ReasonUnknownDNSStatus},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			d := certassoc.Decide(certassoc.DecideInput{
				DNS:         certassoc.DNSResult{Status: tc.status, Records: tc.records},
				ServiceName: serviceMX,
				Chains:      []certassoc.Chain{w.pubChain},
			})
			if d.Outcome != tc.wantOutcome || d.Reason != tc.wantReason {
				t.Fatalf("want %s/%s, got %s/%s", tc.wantOutcome, tc.wantReason, d.Outcome, d.Reason)
			}
			if d.Selected != nil {
				t.Fatalf("no selection expected for gate/absence case, got %+v", d.Selected)
			}
			if d.AuthenticatedRecordsPresent {
				t.Fatal("AuthenticatedRecordsPresent must be false on gate/absence paths")
			}
		})
	}
}

// TestDecide_AuthenticatedMismatch_IsNotNoRecords is the headline invariant:
// authenticated records that all fail to match must produce a distinct
// defer/mismatch decision and must never collapse into the ordinary
// authenticated-no-records conclusion.
func TestDecide_AuthenticatedMismatch_IsNotNoRecords(t *testing.T) {
	w := buildWorld(t)

	// Record 1: SHA-256 of an unrelated leaf that is not present in either
	// supplied chain.
	badUnrelated := certassoc.NewSHA256Record(certassoc.UsagePublicPKIX, certassoc.TargetLeaf,
		certassoc.SelectorWholeCert, w.otherLeaf.der)

	// Record 2: raw SPKI-shaped garbage that cannot equal any real encoding.
	badGarbageKey := certassoc.NewRawRecord(certassoc.UsageSelfAnchor, certassoc.TargetAnchor,
		certassoc.SelectorPublicKey, []byte("not-a-subject-public-key-info"))

	// Record 3: a correctly shaped SHA-256 value with one flipped digest byte.
	flippedDigest := sha256Digest(w.pubLeaf.der)
	flippedDigest[0] ^= 0xFF
	badFlipped := certassoc.AssociationRecord{
		Usage:    certassoc.UsagePublicPKIX,
		Target:   certassoc.TargetLeaf,
		Selector: certassoc.SelectorWholeCert,
		Match:    certassoc.MatchSHA256,
		Value:    flippedDigest,
		Tag:      "flipped-digest",
	}

	in := certassoc.DecideInput{
		DNS: certassoc.DNSResult{
			Status:  certassoc.DNSStatusSecure,
			Records: []certassoc.AssociationRecord{badUnrelated, badGarbageKey, badFlipped},
		},
		ServiceName: serviceMX,
		Chains:      []certassoc.Chain{w.pubChain, w.privChain},
	}
	d := certassoc.Decide(in)

	if d.Outcome != certassoc.OutcomeDefer {
		t.Fatalf("authenticated mismatch must defer, got outcome=%q reason=%q", d.Outcome, d.Reason)
	}
	if d.Reason != certassoc.ReasonAuthenticatedMismatch {
		t.Fatalf("reason=%q want %q", d.Reason, certassoc.ReasonAuthenticatedMismatch)
	}
	if !d.AuthenticatedRecordsPresent {
		t.Fatal("decision must record that authenticated records were present")
	}
	if d.Selected != nil {
		t.Fatalf("no chain/record may be selected on full mismatch, got %+v", d.Selected)
	}
	if len(d.Evaluations) != 3 {
		t.Fatalf("want 3 record evaluations, got %d", len(d.Evaluations))
	}
	for i, ev := range d.Evaluations {
		if ev.Status != certassoc.RecordStatusNoMatch {
			t.Errorf("record %d status=%q want no-match (detail: %s)", i, ev.Status, ev.Detail)
		}
		for _, ce := range ev.Chains {
			if ce.ByteMatched || ce.Eligible {
				t.Errorf("record %d chain %d unexpectedly matched: %+v", i, ce.ChainIndex, ce)
			}
		}
	}

	// Contrast with the genuine authenticated-absence verdict.
	absent := certassoc.Decide(certassoc.DecideInput{
		DNS:         certassoc.DNSResult{Status: certassoc.DNSStatusProvenNoRecords},
		ServiceName: serviceMX,
		Chains:      []certassoc.Chain{w.pubChain},
	})
	if absent.Outcome != certassoc.OutcomeOrdinary || absent.Reason != certassoc.ReasonAuthenticatedNoRecords {
		t.Fatalf("authenticated absence must be ordinary/no-records, got %s/%s", absent.Outcome, absent.Reason)
	}
	if d.Outcome == absent.Outcome && d.Reason == absent.Reason {
		t.Fatal("mismatch decision must be distinguishable from authenticated no-records")
	}
}

// TestDecide_PublicUsageRequiresFullPublicValidation verifies that a byte
// match against a chain whose PublicTrusted flag is false is not selectable
// for a public-trust usage.
func TestDecide_PublicUsageRequiresFullPublicValidation(t *testing.T) {
	w := buildWorld(t)
	rec := mustRecord(t, certassoc.UsagePublicPKIX, certassoc.TargetLeaf,
		certassoc.SelectorWholeCert, certassoc.MatchRaw, w.pubLeaf.wrapped)

	d := certassoc.Decide(certassoc.DecideInput{
		DNS:         certassoc.DNSResult{Status: certassoc.DNSStatusSecure, Records: []certassoc.AssociationRecord{rec}},
		ServiceName: serviceMX,
		Chains:      []certassoc.Chain{w.pubChainUntrusted},
	})
	if d.Outcome != certassoc.OutcomeDefer || d.Reason != certassoc.ReasonAuthenticatedMismatch {
		t.Fatalf("want defer/mismatch for unvalidated chain, got %s/%s", d.Outcome, d.Reason)
	}
	ev := findRecordStatus(d, 0)
	if ev.Status != certassoc.RecordStatusIneligible {
		t.Fatalf("want ineligible, got %q (%s)", ev.Status, ev.Detail)
	}
	if len(ev.Chains) != 1 {
		t.Fatalf("want 1 chain evaluation, got %d", len(ev.Chains))
	}
	ce := ev.Chains[0]
	if !ce.ByteMatched || ce.CertIndex != 0 || ce.Eligible {
		t.Fatalf("expected byte match at leaf but ineligible: %+v", ce)
	}
	foundReason := false
	for _, r := range ce.Reasons {
		if bytes.Contains([]byte(r), []byte("PublicTrusted")) {
			foundReason = true
		}
	}
	if !foundReason {
		t.Fatalf("evaluation reasons must explain public validation requirement: %v", ce.Reasons)
	}
}

// TestDecide_PublicUsage_SelectsEligibleChainAmongMixed is the interleaving
// case where the same record bytes-match two chains but only one fully passed
// public validation. The ineligible first chain must be skipped and the
// eligible second chain retained.
func TestDecide_PublicUsage_SelectsEligibleChainAmongMixed(t *testing.T) {
	w := buildWorld(t)
	rec := mustRecord(t, certassoc.UsagePublicPKIX, certassoc.TargetLeaf,
		certassoc.SelectorWholeCert, certassoc.MatchSHA256, w.pubLeaf.wrapped)

	in := certassoc.DecideInput{
		DNS:         certassoc.DNSResult{Status: certassoc.DNSStatusSecure, Records: []certassoc.AssociationRecord{rec}},
		ServiceName: serviceMX,
		Chains:      []certassoc.Chain{w.pubChainUntrusted, w.pubChain},
	}
	d := certassoc.Decide(in)
	if d.Outcome != certassoc.OutcomeUsable || d.Selected == nil {
		t.Fatalf("want usable via eligible second chain, got %s/%s evals=%+v", d.Outcome, d.Reason, d.Evaluations)
	}
	sel := d.Selected
	if sel.ChainIndex != 1 || sel.ChainID != w.pubChain.ID || sel.CertIndex != 0 {
		t.Fatalf("want chain index 1 (%s) cert 0, got chain=%d id=%q cert=%d",
			w.pubChain.ID, sel.ChainIndex, sel.ChainID, sel.CertIndex)
	}
	if in.Chains[sel.ChainIndex].ID != sel.ChainID {
		t.Fatal("selected chain index must map back to the input slice")
	}
	ev := findRecordStatus(d, 0)
	if len(ev.Chains) != 2 {
		t.Fatalf("want evaluations for both chains, got %d", len(ev.Chains))
	}
	if !ev.Chains[0].ByteMatched || ev.Chains[0].Eligible {
		t.Errorf("chain 0 should byte-match but be ineligible: %+v", ev.Chains[0])
	}
	if !ev.Chains[1].ByteMatched || !ev.Chains[1].Eligible {
		t.Errorf("chain 1 should match and be eligible: %+v", ev.Chains[1])
	}
}

// TestDecide_SelfAnchor_SameChainAndNameRules pins the three failure modes of
// the self-anchor rule and the success path.
func TestDecide_SelfAnchor_SameChainAndNameRules(t *testing.T) {
	w := buildWorld(t)
	rec := mustRecord(t, certassoc.UsageSelfAnchor, certassoc.TargetAnchor,
		certassoc.SelectorWholeCert, certassoc.MatchRaw, w.privAnchor.wrapped)

	t.Run("anchor-matches-but-no-verification-result", func(t *testing.T) {
		d := certassoc.Decide(certassoc.DecideInput{
			DNS:         certassoc.DNSResult{Status: certassoc.DNSStatusSecure, Records: []certassoc.AssociationRecord{rec}},
			ServiceName: serviceMX,
			Chains:      []certassoc.Chain{w.privChainNoNames},
		})
		if d.Outcome != certassoc.OutcomeDefer {
			t.Fatalf("want defer, got %s", d.Outcome)
		}
		ev := findRecordStatus(d, 0)
		if ev.Status != certassoc.RecordStatusIneligible {
			t.Fatalf("want ineligible, got %q", ev.Status)
		}
		if len(ev.Chains[0].Reasons) == 0 || !bytes.Contains([]byte(ev.Chains[0].Reasons[0]), []byte("same chain")) {
			t.Fatalf("want same-chain anchor reason, got %v", ev.Chains[0].Reasons)
		}
	})

	t.Run("anchor-check-references-different-anchor", func(t *testing.T) {
		foreignCheck := certassoc.Chain{
			ID:    "foreign-anchor-check",
			Certs: w.privChain.Certs, // chain contains privAnchor, but...
			AnchorChecks: []certassoc.AnchorVerification{
				{Anchor: w.pubRoot.wrapped, VerifiedNames: []string{serviceMX}}, // ...the check names a different anchor
			},
		}
		d := certassoc.Decide(certassoc.DecideInput{
			DNS:         certassoc.DNSResult{Status: certassoc.DNSStatusSecure, Records: []certassoc.AssociationRecord{rec}},
			ServiceName: serviceMX,
			Chains:      []certassoc.Chain{foreignCheck},
		})
		if d.Outcome != certassoc.OutcomeDefer {
			t.Fatalf("want defer when anchor identity differs, got %s/%s", d.Outcome, d.Reason)
		}
		ev := findRecordStatus(d, 0)
		if ev.Status != certassoc.RecordStatusIneligible {
			t.Fatalf("want ineligible, got %q (%s)", ev.Status, ev.Detail)
		}
	})

	t.Run("anchor-verified-but-name-not-covered", func(t *testing.T) {
		wrongNameChain := certassoc.Chain{
			ID:    "wrong-verified-name",
			Certs: w.privChain.Certs,
			AnchorChecks: []certassoc.AnchorVerification{
				{Anchor: w.privAnchor.wrapped, VerifiedNames: []string{"other.example.com"}},
			},
		}
		d := certassoc.Decide(certassoc.DecideInput{
			DNS:         certassoc.DNSResult{Status: certassoc.DNSStatusSecure, Records: []certassoc.AssociationRecord{rec}},
			ServiceName: serviceMX,
			Chains:      []certassoc.Chain{wrongNameChain},
		})
		if d.Outcome != certassoc.OutcomeDefer {
			t.Fatalf("want defer when name not verified under anchor, got %s/%s", d.Outcome, d.Reason)
		}
		ev := findRecordStatus(d, 0)
		if ev.Status != certassoc.RecordStatusIneligible {
			t.Fatalf("want ineligible, got %q", ev.Status)
		}
		joined := ""
		for _, r := range ev.Chains[0].Reasons {
			joined += r
		}
		if !bytes.Contains([]byte(joined), []byte("do not cover")) {
			t.Fatalf("reason must mention name coverage failure: %v", ev.Chains[0].Reasons)
		}
	})
}

// TestDecide_InterleavedRecordsAndChains checks deterministic selection when
// multiple records and chains are mixed, including record-order and
// chain-order precedence.
func TestDecide_InterleavedRecordsAndChains(t *testing.T) {
	w := buildWorld(t)
	pubRec := mustRecord(t, certassoc.UsagePublicPKIX, certassoc.TargetLeaf,
		certassoc.SelectorWholeCert, certassoc.MatchRaw, w.pubLeaf.wrapped)
	selfRec := mustRecord(t, certassoc.UsageSelfAnchor, certassoc.TargetAnchor,
		certassoc.SelectorPublicKey, certassoc.MatchSHA256, w.privAnchor.wrapped)
	badRec := certassoc.NewRawRecord(certassoc.UsagePublicPKIX, certassoc.TargetLeaf,
		certassoc.SelectorWholeCert, []byte("definitely-not-a-certificate"))

	chains := []certassoc.Chain{w.pubChain, w.privChain}

	t.Run("records-bad-self-pub-selects-self-on-private-chain", func(t *testing.T) {
		d := certassoc.Decide(certassoc.DecideInput{
			DNS:         certassoc.DNSResult{Status: certassoc.DNSStatusSecure, Records: []certassoc.AssociationRecord{badRec, selfRec, pubRec}},
			ServiceName: serviceMX,
			Chains:      chains,
		})
		if d.Outcome != certassoc.OutcomeUsable || d.Selected == nil {
			t.Fatalf("want usable, got %s/%s evals=%+v", d.Outcome, d.Reason, d.Evaluations)
		}
		sel := d.Selected
		if sel.RecordIndex != 1 || sel.ChainIndex != 1 {
			t.Fatalf("want record 1 / chain 1, got record %d / chain %d", sel.RecordIndex, sel.ChainIndex)
		}
		if sel.Record.Match != certassoc.MatchSHA256 || sel.Record.Selector != certassoc.SelectorPublicKey {
			t.Fatalf("selected record must be the SPKI/SHA-256 self-anchor record: %+v", sel.Record)
		}
		if findRecordStatus(d, 0).Status != certassoc.RecordStatusNoMatch {
			t.Error("bad record must be evaluated as no-match")
		}
		if findRecordStatus(d, 2).Status != certassoc.RecordStatusMatched {
			t.Error("later public record is also valid but loses precedence to earlier eligible record")
		}
	})

	t.Run("records-pub-self-bad-selects-first-record", func(t *testing.T) {
		d := certassoc.Decide(certassoc.DecideInput{
			DNS:         certassoc.DNSResult{Status: certassoc.DNSStatusSecure, Records: []certassoc.AssociationRecord{pubRec, selfRec, badRec}},
			ServiceName: serviceMX,
			Chains:      chains,
		})
		if d.Outcome != certassoc.OutcomeUsable || d.Selected == nil {
			t.Fatalf("want usable, got %s/%s", d.Outcome, d.Reason)
		}
		if d.Selected.RecordIndex != 0 || d.Selected.ChainIndex != 0 || d.Selected.CertIndex != 0 {
			t.Fatalf("want first eligible pair record 0/chain 0/cert 0, got %+v", d.Selected)
		}
	})

	t.Run("same-record-matching-two-eligible-chains-picks-first-chain", func(t *testing.T) {
		chainA := certassoc.Chain{ID: "anchor-chain-A", Certs: w.privChain.Certs, AnchorChecks: w.privChain.AnchorChecks}
		chainB := certassoc.Chain{ID: "anchor-chain-B", Certs: w.privChain.Certs, AnchorChecks: w.privChain.AnchorChecks}
		d := certassoc.Decide(certassoc.DecideInput{
			DNS:         certassoc.DNSResult{Status: certassoc.DNSStatusSecure, Records: []certassoc.AssociationRecord{selfRec}},
			ServiceName: serviceMX,
			Chains:      []certassoc.Chain{chainA, chainB},
		})
		if d.Outcome != certassoc.OutcomeUsable || d.Selected == nil {
			t.Fatalf("want usable, got %s/%s", d.Outcome, d.Reason)
		}
		if d.Selected.ChainIndex != 0 || d.Selected.ChainID != "anchor-chain-A" {
			t.Fatalf("want first chain retained, got index=%d id=%q", d.Selected.ChainIndex, d.Selected.ChainID)
		}
	})
}

// TestMatchAssociation_Boundaries verifies the primitive matching rules and
// the failure modes of malformed values.
func TestMatchAssociation_Boundaries(t *testing.T) {
	w := buildWorld(t)
	c := w.pubLeaf.wrapped

	ok, err := certassoc.MatchAssociation(certassoc.NewRawRecord(certassoc.UsagePublicPKIX, certassoc.TargetLeaf,
		certassoc.SelectorWholeCert, c.DER), c)
	if err != nil || !ok {
		t.Fatalf("whole-cert raw must match: ok=%v err=%v", ok, err)
	}
	ok, err = certassoc.MatchAssociation(certassoc.NewRawRecord(certassoc.UsagePublicPKIX, certassoc.TargetLeaf,
		certassoc.SelectorPublicKey, c.SPKI), c)
	if err != nil || !ok {
		t.Fatalf("SPKI raw must match: ok=%v err=%v", ok, err)
	}
	ok, err = certassoc.MatchAssociation(certassoc.NewSHA256Record(certassoc.UsagePublicPKIX, certassoc.TargetLeaf,
		certassoc.SelectorWholeCert, c.DER), c)
	if err != nil || !ok {
		t.Fatalf("whole-cert SHA-256 must match: ok=%v err=%v", ok, err)
	}
	ok, err = certassoc.MatchAssociation(certassoc.NewSHA256Record(certassoc.UsagePublicPKIX, certassoc.TargetLeaf,
		certassoc.SelectorPublicKey, c.SPKI), c)
	if err != nil || !ok {
		t.Fatalf("SPKI SHA-256 must match: ok=%v err=%v", ok, err)
	}

	// Selector/value encoding disagreement must not match.
	ok, err = certassoc.MatchAssociation(certassoc.NewRawRecord(certassoc.UsagePublicPKIX, certassoc.TargetLeaf,
		certassoc.SelectorWholeCert, c.SPKI), c)
	if err != nil || ok {
		t.Fatalf("SPKI bytes under whole-cert selector must not match: ok=%v err=%v", ok, err)
	}
	ok, err = certassoc.MatchAssociation(certassoc.NewSHA256Record(certassoc.UsagePublicPKIX, certassoc.TargetLeaf,
		certassoc.SelectorPublicKey, c.DER), c) // digest of DER published, selector digests SPKI
	if err != nil || ok {
		t.Fatalf("digest of DER must not match SPKI selection: ok=%v err=%v", ok, err)
	}

	// Corrupted digest fails.
	corrupt := certassoc.NewSHA256Record(certassoc.UsagePublicPKIX, certassoc.TargetLeaf,
		certassoc.SelectorWholeCert, c.DER)
	corrupt.Value[len(corrupt.Value)-1] ^= 0xFF
	ok, err = certassoc.MatchAssociation(corrupt, c)
	if err != nil || ok {
		t.Fatalf("corrupted digest must not match: ok=%v err=%v", ok, err)
	}

	// Wrong digest length is a record error, not a silent mismatch.
	badLen := certassoc.AssociationRecord{
		Usage: certassoc.UsagePublicPKIX, Target: certassoc.TargetLeaf,
		Selector: certassoc.SelectorWholeCert, Match: certassoc.MatchSHA256,
		Value: []byte("too-short"),
	}
	if _, err := certassoc.MatchAssociation(badLen, c); err == nil {
		t.Fatal("SHA-256 value with wrong length must return an error")
	}

	// Unknown enumerations are errors.
	unknown := certassoc.AssociationRecord{
		Usage: certassoc.Usage(99), Target: certassoc.TargetLeaf,
		Selector: certassoc.SelectorWholeCert, Match: certassoc.MatchRaw, Value: c.DER,
	}
	if _, err := certassoc.MatchAssociation(unknown, c); err == nil {
		t.Fatal("unknown usage must return an error")
	}
	if _, err := certassoc.MatchAssociation(certassoc.NewRawRecord(
		certassoc.UsagePublicPKIX, certassoc.TargetLeaf, certassoc.SelectorWholeCert, c.DER), nil); err == nil {
		t.Fatal("nil certificate must return an error")
	}
}

// TestNameVerified_Table covers exact, case, trailing-dot and wildcard
// semantics.
func TestNameVerified_Table(t *testing.T) {
	names := []string{"mx.example.com", "*.mail.example.org", "EXAMPLE.NET"}
	cases := []struct {
		name string
		want bool
	}{
		{"mx.example.com", true},
		{"MX.EXAMPLE.COM", true},
		{"mx.example.com.", true},
		{"smtp.mail.example.org", true},
		{"SMTP.MAIL.EXAMPLE.ORG", true},
		{"smtp.mail.example.org.", true},
		{"example.net", true},
		{"mail.example.org", false},     // wildcard does not match its base domain
		{"a.b.mail.example.org", false}, // wildcard covers exactly one label
		{"example.com", false},
		{"mx.other.com", false},
		{"", false},
	}
	for _, tc := range cases {
		if got := certassoc.NameVerified(names, tc.name); got != tc.want {
			t.Errorf("NameVerified(%v, %q) = %v want %v", names, tc.name, got, tc.want)
		}
	}
}

// TestDecide_MalformedRecords ensures malformed records are diagnosed per
// record and do not prevent a later valid record from winning.
func TestDecide_MalformedRecords(t *testing.T) {
	w := buildWorld(t)
	good := mustRecord(t, certassoc.UsagePublicPKIX, certassoc.TargetLeaf,
		certassoc.SelectorWholeCert, certassoc.MatchRaw, w.pubLeaf.wrapped)

	malformedEmpty := certassoc.AssociationRecord{
		Usage: certassoc.UsagePublicPKIX, Target: certassoc.TargetLeaf,
		Selector: certassoc.SelectorWholeCert, Match: certassoc.MatchRaw,
	}
	malformedDigestLen := certassoc.AssociationRecord{
		Usage: certassoc.UsagePublicPKIX, Target: certassoc.TargetLeaf,
		Selector: certassoc.SelectorWholeCert, Match: certassoc.MatchSHA256,
		Value: []byte{1, 2, 3},
	}
	unknownUsage := certassoc.AssociationRecord{
		Usage: certassoc.Usage(42), Target: certassoc.TargetLeaf,
		Selector: certassoc.SelectorWholeCert, Match: certassoc.MatchRaw, Value: []byte("x"),
	}

	t.Run("all-malformed-defers-with-malformed-evals", func(t *testing.T) {
		d := certassoc.Decide(certassoc.DecideInput{
			DNS: certassoc.DNSResult{Status: certassoc.DNSStatusSecure,
				Records: []certassoc.AssociationRecord{malformedEmpty, malformedDigestLen, unknownUsage}},
			ServiceName: serviceMX,
			Chains:      []certassoc.Chain{w.pubChain},
		})
		if d.Outcome != certassoc.OutcomeDefer || d.Reason != certassoc.ReasonAuthenticatedMismatch {
			t.Fatalf("want defer/mismatch, got %s/%s", d.Outcome, d.Reason)
		}
		if len(d.Evaluations) != 3 {
			t.Fatalf("want 3 evaluations, got %d", len(d.Evaluations))
		}
		for i, ev := range d.Evaluations {
			if ev.Status != certassoc.RecordStatusMalformed {
				t.Errorf("record %d status=%q want malformed", i, ev.Status)
			}
		}
	})

	t.Run("malformed-first-then-valid-wins", func(t *testing.T) {
		d := certassoc.Decide(certassoc.DecideInput{
			DNS: certassoc.DNSResult{Status: certassoc.DNSStatusSecure,
				Records: []certassoc.AssociationRecord{malformedEmpty, good}},
			ServiceName: serviceMX,
			Chains:      []certassoc.Chain{w.pubChain},
		})
		if d.Outcome != certassoc.OutcomeUsable || d.Selected == nil {
			t.Fatalf("valid later record should win, got %s/%s evals=%+v", d.Outcome, d.Reason, d.Evaluations)
		}
		if d.Selected.RecordIndex != 1 {
			t.Fatalf("want selected record index 1, got %d", d.Selected.RecordIndex)
		}
		if ev := findRecordStatus(d, 0); ev.Status != certassoc.RecordStatusMalformed {
			t.Fatalf("first record must remain malformed, got %q", ev.Status)
		}
		if ev := findRecordStatus(d, 1); ev.Status != certassoc.RecordStatusMatched {
			t.Fatalf("second record must be matched, got %q", ev.Status)
		}
	})
}

// TestDecide_EmptyAndNilInputs covers secure records with no chains and the
// zero-value input.
func TestDecide_EmptyAndNilInputs(t *testing.T) {
	rec := certassoc.NewRawRecord(certassoc.UsagePublicPKIX, certassoc.TargetLeaf,
		certassoc.SelectorWholeCert, []byte("not-a-real-cert"))

	d := certassoc.Decide(certassoc.DecideInput{
		DNS:         certassoc.DNSResult{Status: certassoc.DNSStatusSecure, Records: []certassoc.AssociationRecord{rec}},
		ServiceName: serviceMX,
	})
	if d.Outcome != certassoc.OutcomeDefer || d.Reason != certassoc.ReasonAuthenticatedMismatch {
		t.Fatalf("secure records without chains must be mismatch-defer, got %s/%s", d.Outcome, d.Reason)
	}
	if d.Selected != nil {
		t.Fatal("no selection without chains")
	}
	if ev := findRecordStatus(d, 0); ev.Status != certassoc.RecordStatusNoMatch || len(ev.Chains) != 0 {
		t.Fatalf("want no-match with no chain evaluations, got %+v", ev)
	}

	zero := certassoc.Decide(certassoc.DecideInput{})
	if zero.Outcome != certassoc.OutcomeDefer || zero.Reason != certassoc.ReasonUnknownDNSStatus {
		t.Fatalf("zero-value input must defer with unknown status, got %s/%s", zero.Outcome, zero.Reason)
	}
}

// TestSelection_RetainsInputIdentity verifies the retained selection references
// the exact input record bytes and chain certificate pointers, and that
// indexes resolve back into the caller's slices.
func TestSelection_RetainsInputIdentity(t *testing.T) {
	w := buildWorld(t)
	rec := mustRecord(t, certassoc.UsageSelfAnchor, certassoc.TargetAnchor,
		certassoc.SelectorPublicKey, certassoc.MatchSHA256, w.privAnchor.wrapped)
	rec.Tag = "tlsa-record-7"

	in := certassoc.DecideInput{
		DNS:         certassoc.DNSResult{Status: certassoc.DNSStatusSecure, Records: []certassoc.AssociationRecord{rec}},
		ServiceName: serviceMX,
		Chains:      []certassoc.Chain{w.pubChain, w.privChain},
	}
	d := certassoc.Decide(in)
	if d.Selected == nil {
		t.Fatal("expected selection")
	}
	sel := d.Selected
	if in.DNS.Records[sel.RecordIndex].Tag != "tlsa-record-7" {
		t.Fatal("RecordIndex must resolve to the input record")
	}
	if in.Chains[sel.ChainIndex].ID != sel.ChainID {
		t.Fatal("ChainIndex must resolve to the input chain")
	}
	if !bytes.Equal(sel.Record.Value, rec.Value) {
		t.Fatal("selected record value bytes must be retained")
	}
	if sel.Chain.Certs[sel.CertIndex] != w.privAnchor.wrapped {
		t.Fatal("selected matched certificate pointer must be the same input anchor")
	}
	if sel.ChainIndex != 1 || sel.CertIndex != 1 {
		t.Fatalf("want private chain index 1 / anchor cert index 1, got %d/%d", sel.ChainIndex, sel.CertIndex)
	}
}

// TestDecide_Concurrent confirms the pure decision function is safe to call
// concurrently against shared immutable inputs.
func TestDecide_Concurrent(t *testing.T) {
	w := buildWorld(t)
	rec := mustRecord(t, certassoc.UsagePublicPKIX, certassoc.TargetLeaf,
		certassoc.SelectorWholeCert, certassoc.MatchSHA256, w.pubLeaf.wrapped)
	in := certassoc.DecideInput{
		DNS:         certassoc.DNSResult{Status: certassoc.DNSStatusSecure, Records: []certassoc.AssociationRecord{rec}},
		ServiceName: serviceMX,
		Chains:      []certassoc.Chain{w.pubChain},
	}
	var wg sync.WaitGroup
	for i := 0; i < 32; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			d := certassoc.Decide(in)
			if d.Outcome != certassoc.OutcomeUsable || d.Selected == nil {
				t.Errorf("concurrent Decide returned %s/%s", d.Outcome, d.Reason)
			}
		}()
	}
	wg.Wait()
}

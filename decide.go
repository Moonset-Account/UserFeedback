package certassoc

import "fmt"

// Decide evaluates in against the decision policy and returns the delivery
// conclusion. The function is pure: it does not mutate its inputs and performs
// no I/O.
//
// Decision policy (see README.md for the full table):
//
//   - DNSStatusProvenNoRecords -> OutcomeOrdinary
//     (authenticated proof that no association records are published).
//   - DNSStatusIndeterminate    -> OutcomeDefer (ReasonDNSIndeterminate).
//   - DNSStatusInvalid          -> OutcomeDefer (ReasonDNSInvalid).
//   - Any unrecognised status   -> OutcomeDefer (ReasonUnknownDNSStatus).
//   - DNSStatusSecure with no records -> OutcomeOrdinary
//     (ReasonSecureEmptyRRSet).
//   - DNSStatusSecure with records: every (record, chain) pair is checked for
//     encoding match and usage eligibility. The first eligible pair in
//     record order then chain order wins -> OutcomeUsable with Selected.
//     If no pair is eligible -> OutcomeDefer with
//     ReasonAuthenticatedMismatch. Crucially this case is never reported as
//     an authenticated no-records result.
func Decide(in DecideInput) Decision {
	switch in.DNS.Status {
	case DNSStatusProvenNoRecords:
		return Decision{Outcome: OutcomeOrdinary, Reason: ReasonAuthenticatedNoRecords}
	case DNSStatusIndeterminate:
		return Decision{Outcome: OutcomeDefer, Reason: ReasonDNSIndeterminate}
	case DNSStatusInvalid:
		return Decision{Outcome: OutcomeDefer, Reason: ReasonDNSInvalid}
	case DNSStatusSecure:
		// Evaluated below.
	default:
		return Decision{Outcome: OutcomeDefer, Reason: ReasonUnknownDNSStatus}
	}

	records := in.DNS.Records
	if len(records) == 0 {
		return Decision{Outcome: OutcomeOrdinary, Reason: ReasonSecureEmptyRRSet}
	}

	dec := Decision{
		Outcome:                     OutcomeDefer,
		Reason:                      ReasonAuthenticatedMismatch,
		AuthenticatedRecordsPresent: true,
		Evaluations:                 make([]RecordEvaluation, 0, len(records)),
	}

	var selected *Selection
	for ri := range records {
		rec := records[ri]
		recordEval := RecordEvaluation{RecordIndex: ri}

		if err := ValidateRecord(rec); err != nil {
			recordEval.Status = RecordStatusMalformed
			recordEval.Detail = err.Error()
			dec.Evaluations = append(dec.Evaluations, recordEval)
			continue
		}

		anyByteMatch := false
		anyEligible := false
		chainEvals := make([]ChainEvaluation, 0, len(in.Chains))
		for ci := range in.Chains {
			chain := in.Chains[ci]
			ce := evaluateChain(ci, rec, chain, in.ServiceName)
			chainEvals = append(chainEvals, ce)

			if ce.ByteMatched {
				anyByteMatch = true
				if ce.Eligible && selected == nil {
					sel := buildSelection(ri, rec, ci, chain, ce)
					selected = &sel
				}
				if ce.Eligible {
					anyEligible = true
				}
			}
		}
		recordEval.Chains = chainEvals

		switch {
		case anyEligible:
			recordEval.Status = RecordStatusMatched
			recordEval.Detail = "record matched an eligible verified chain"
		case anyByteMatch:
			recordEval.Status = RecordStatusIneligible
			recordEval.Detail = "encoding matched a chain certificate but the usage trust condition was not satisfied"
		default:
			recordEval.Status = RecordStatusNoMatch
			recordEval.Detail = "no certificate in any supplied chain produced the record's expected encoding"
		}
		dec.Evaluations = append(dec.Evaluations, recordEval)
	}

	if selected != nil {
		dec.Outcome = OutcomeUsable
		dec.Reason = ReasonMatched
		dec.Selected = selected
	}
	return dec
}

// evaluateChain checks one record against one chain: first the encoding match
// against the certificates selected by rec.Target, then the usage-specific
// trust eligibility rule.
func evaluateChain(chainIndex int, rec AssociationRecord, chain Chain, serviceName string) ChainEvaluation {
	ce := ChainEvaluation{
		ChainIndex: chainIndex,
		ChainID:    chain.ID,
		CertIndex:  -1,
	}

	candidateIndexes := targetCandidateIndexes(rec.Target, chain)
	if len(candidateIndexes) == 0 {
		ce.Reasons = append(ce.Reasons, "chain has no certificate candidates for the record target")
		return ce
	}

	matchedCertIndex := -1
	var lastMatchErr error
	for _, certIndex := range candidateIndexes {
		cert := chain.Certs[certIndex]
		ok, err := MatchAssociation(rec, cert)
		if err != nil {
			lastMatchErr = err
			continue
		}
		if ok {
			matchedCertIndex = certIndex
			break
		}
	}
	if matchedCertIndex == -1 {
		if lastMatchErr != nil {
			ce.Reasons = append(ce.Reasons, "matching failed: "+lastMatchErr.Error())
		}
		return ce
	}

	ce.ByteMatched = true
	ce.CertIndex = matchedCertIndex
	matchedCert := chain.Certs[matchedCertIndex]

	switch rec.Usage {
	case UsagePublicPKIX:
		if chain.PublicTrusted {
			ce.Eligible = true
			return ce
		}
		ce.Reasons = append(ce.Reasons,
			"public-trust usage can only select a chain that fully passed public validation; Chain.PublicTrusted is false")
		return ce

	case UsageSelfAnchor:
		check := findAnchorVerification(chain, matchedCert)
		if check == nil {
			ce.Reasons = append(ce.Reasons,
				"self-anchor usage requires the matching anchor to appear on the same chain with a handshake verified-name result")
			return ce
		}
		if matchedName := MatchingVerifiedName(check.VerifiedNames, serviceName); matchedName != "" {
			ce.Eligible = true
			ce.VerifiedName = serviceName
			return ce
		}
		ce.Reasons = append(ce.Reasons, fmt.Sprintf(
			"anchor %s has verified names %v which do not cover service name %q",
			matchedCert.Fingerprint(), check.VerifiedNames, serviceName))
		return ce

	default:
		// ValidateRecord prevents this; defensive branch keeps the decision
		// conservative.
		ce.Reasons = append(ce.Reasons, fmt.Sprintf("unsupported record usage %d", int(rec.Usage)))
		return ce
	}
}

// targetCandidateIndexes returns the chain certificate indexes that a record
// target compares against. Leaf records compare only the presented leaf
// (Certs[0]); anchor records compare every chain certificate so that the
// matching anchor can be found anywhere on the same chain.
func targetCandidateIndexes(target TargetKind, chain Chain) []int {
	switch target {
	case TargetLeaf:
		if len(chain.Certs) == 0 || chain.Certs[0] == nil {
			return nil
		}
		return []int{0}
	case TargetAnchor:
		indexes := make([]int, 0, len(chain.Certs))
		for i, cert := range chain.Certs {
			if cert != nil {
				indexes = append(indexes, i)
			}
		}
		return indexes
	default:
		return nil
	}
}

// findAnchorVerification returns the AnchorVerification whose anchor
// certificate has the same DER SHA-256 fingerprint as cert. Fingerprint
// identity keeps the association local to the same chain.
func findAnchorVerification(chain Chain, cert *Certificate) *AnchorVerification {
	if cert == nil {
		return nil
	}
	fp := cert.Fingerprint()
	if fp == "" {
		return nil
	}
	for i := range chain.AnchorChecks {
		check := &chain.AnchorChecks[i]
		if check.Anchor != nil && check.Anchor.Fingerprint() == fp {
			return check
		}
	}
	return nil
}

func buildSelection(recordIndex int, rec AssociationRecord, chainIndex int, chain Chain, ce ChainEvaluation) Selection {
	sel := Selection{
		RecordIndex:  recordIndex,
		Record:       rec,
		ChainIndex:   chainIndex,
		ChainID:      chain.ID,
		Chain:        chain,
		CertIndex:    ce.CertIndex,
		VerifiedName: ce.VerifiedName,
	}
	if ce.CertIndex >= 0 && ce.CertIndex < len(chain.Certs) && chain.Certs[ce.CertIndex] != nil {
		sel.MatchedFingerprint = chain.Certs[ce.CertIndex].Fingerprint()
	}
	return sel
}

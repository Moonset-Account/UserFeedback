package localauth

import (
	"bytes"
	"fmt"
)

// Select asserts one credential from a verified round. It calls the injected
// Signer exactly once for each distinct receipt, and only when the credential
// is currently live, part of the round's frozen snapshot, bound to the round's
// site, and allows the requested method.
//
// The (round, receipt) pair is the idempotency key: a repeated receipt with
// identical parameters returns the first result without calling the Signer
// again, whether that first result was success or failure. Reusing a receipt
// with different parameters returns ErrReceiptConflict.
func (a *Authenticator) Select(req SelectRequest) (SelectionResult, error) {
	if req.Receipt == "" {
		return SelectionResult{}, ErrReceiptRequired
	}
	if len(req.Challenge) == 0 {
		return SelectionResult{}, ErrChallengeRequired
	}
	if !req.Method.Valid() {
		return SelectionResult{}, fmtWrap(ErrMethodNotAllowed, req.Method)
	}

	a.mu.Lock()
	defer a.mu.Unlock()

	d, err := a.round(req.DiscoveryID)
	if err != nil {
		return SelectionResult{}, err
	}
	if !d.verified {
		return SelectionResult{}, ErrDiscoveryNotVerified
	}

	fp := fingerprint(req)
	if prior, ok := d.receipts[req.Receipt]; ok {
		if prior.fingerprint != fp {
			return SelectionResult{}, ErrReceiptConflict
		}
		if prior.err != nil {
			return SelectionResult{}, prior.err
		}
		return cloneResult(prior.result), nil
	}

	res, err := a.perform(d, req)
	entry := receiptEntry{fingerprint: fp, result: res, err: err}
	d.receipts[req.Receipt] = entry
	if err != nil {
		return SelectionResult{}, err
	}
	return cloneResult(res), nil
}

func (a *Authenticator) perform(d *discovery, req SelectRequest) (SelectionResult, error) {
	// The frozen snapshot decides whether the selection may proceed, and its
	// recorded method list decides which method is allowed.
	var entry snapshotEntry
	found := false
	for _, e := range d.snapshot {
		if e.id == req.CredentialID {
			entry, found = e, true
			break
		}
	}
	if !found {
		return SelectionResult{}, ErrCredentialNotCandidate
	}

	// A removed credential is rejected even while an old snapshot page still
	// lists it: revocations must win over stale pagination.
	live, ok := a.creds[req.CredentialID]
	if !ok {
		return SelectionResult{}, ErrCredentialRemoved
	}
	if live.site != d.site || entry.site != d.site {
		return SelectionResult{}, ErrCredentialNotCandidate
	}
	if live.account != entry.account {
		return SelectionResult{}, ErrCredentialNotCandidate
	}

	allowed := false
	for _, m := range entry.methods {
		if m == req.Method {
			allowed = true
			break
		}
	}
	if !allowed {
		return SelectionResult{}, fmtWrap(ErrMethodNotAllowed, req.Method)
	}

	if a.signer == nil {
		return SelectionResult{}, ErrSignerUnavailable
	}
	sig, err := a.signer.Sign(SignRequest{
		CredentialID: req.CredentialID,
		Site:         entry.site,
		Account:      entry.account,
		Method:       req.Method,
		Challenge:    append([]byte(nil), req.Challenge...),
	})
	if err != nil {
		return SelectionResult{}, fmtWrap(ErrSignFailed, err)
	}

	return SelectionResult{
		Receipt:      req.Receipt,
		CredentialID: entry.id,
		Site:         entry.site,
		Account:      entry.account,
		Method:       req.Method,
		Signature:    sig,
	}, nil
}

func fingerprint(req SelectRequest) string {
	var b bytes.Buffer
	b.WriteString(string(req.DiscoveryID))
	b.WriteByte(0)
	b.WriteString(string(req.CredentialID))
	b.WriteByte(0)
	b.WriteString(string(req.Method))
	b.WriteByte(0)
	b.Write(req.Challenge)
	return b.String()
}

func cloneResult(r SelectionResult) SelectionResult {
	r.Signature = append(Signature(nil), r.Signature...)
	return r
}

func fmtWrap(base error, v interface{}) error {
	return fmt.Errorf("%w: %v", base, v)
}

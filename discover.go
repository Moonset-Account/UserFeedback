package localauth

import "crypto/subtle"

// DefaultPageSize is used by NextPage when the caller does not pass a size.
const DefaultPageSize = 4

// Discover returns a page for a round. Before VerifyDevice it always answers
// DiscoveryWaiting with no candidates and no cursor, including for a site that
// has no credentials at all. After verification the round returns pages drawn
// from the frozen snapshot, in a fixed order.
//
// pageSize <= 0 selects DefaultPageSize.
func (a *Authenticator) Discover(id DiscoveryID, cursor Cursor, pageSize int) (DiscoveryPage, error) {
	a.mu.Lock()
	defer a.mu.Unlock()

	d, err := a.round(id)
	if err != nil {
		return DiscoveryPage{}, err
	}
	if !d.verified {
		// Pre-verification every caller sees exactly one status, whatever site
		// or cursor was supplied. No candidate and no cursor is ever returned.
		return DiscoveryPage{Status: DiscoveryWaiting}, nil
	}

	offset := 0
	if cursor != "" {
		token, off, ok := decodeCursor(cursor)
		if !ok || subtle.ConstantTimeCompare([]byte(token), []byte(d.token)) != 1 {
			return DiscoveryPage{}, ErrInvalidCursor
		}
		offset = off
	}
	if offset > len(d.snapshot) {
		return DiscoveryPage{}, ErrInvalidCursor
	}
	remaining := len(d.snapshot) - offset
	if pageSize <= 0 {
		pageSize = DefaultPageSize
	}
	if pageSize > remaining {
		pageSize = remaining
	}

	end := offset + pageSize

	page := DiscoveryPage{
		Status:     DiscoveryReady,
		Candidates: make([]Candidate, 0, end-offset),
	}
	for _, e := range d.snapshot[offset:end] {
		methods := make([]Method, len(e.methods))
		copy(methods, e.methods)
		page.Candidates = append(page.Candidates, Candidate{
			CredentialID: e.id,
			Site:         e.site,
			Account:      e.account,
			Methods:      methods,
		})
	}
	if end < len(d.snapshot) {
		page.NextCursor = encodeCursor(d, end)
	}
	return page, nil
}

// NextPage is Discover with DefaultPageSize.
func (a *Authenticator) NextPage(id DiscoveryID, cursor Cursor) (DiscoveryPage, error) {
	return a.Discover(id, cursor, DefaultPageSize)
}

package localauth

import (
	"crypto/rand"
	"encoding/base64"
	"fmt"
	"sort"
	"strconv"
	"strings"
	"sync"
)

type credential struct {
	id      CredentialID
	site    SiteID
	account AccountID
	methods map[Method]bool
	seq     uint64
}

// snapshotEntry is one frozen discovery candidate. It is intentionally
// immutable after VerifyDevice so pagination cannot drift.
type snapshotEntry struct {
	id      CredentialID
	site    SiteID
	account AccountID
	methods []Method
	seq     uint64
}

type receiptEntry struct {
	fingerprint string
	result      SelectionResult
	err         error
}

type discovery struct {
	id       DiscoveryID
	site     SiteID
	token    string
	verified bool
	snapshot []snapshotEntry
	receipts map[Receipt]receiptEntry
}

// Authenticator is a local, in-process authenticator shared by several
// accounts on one device. It performs no I/O of its own: the caller injects a
// Signer and drives device verification. All methods are safe for concurrent
// use; a selection holds the internal lock while it calls the Signer so that a
// receipt can never trigger two signatures.
type Authenticator struct {
	mu sync.Mutex

	// signer may be nil, in which case selection fails closed.
	signer Signer

	nextCred uint64
	creds    map[CredentialID]*credential

	nextDiscovery uint64
	active        *discovery
}

// New returns an authenticator that delegates assertions to signer. A nil
// signer is allowed and makes Select fail with ErrSignerUnavailable.
func New(signer Signer) *Authenticator {
	return &Authenticator{
		signer: signer,
		creds:  make(map[CredentialID]*credential),
	}
}

// Register stores one resident credential bound to site, account and the
// allowed verification methods. It returns the generated credential ID. The
// returned ID is usable in the next discovery round that completes device
// verification after this call; it never joins an already-verified round.
func (a *Authenticator) Register(site SiteID, account AccountID, methods ...Method) (CredentialID, error) {
	if site == "" {
		return "", ErrInvalidSite
	}
	if account == "" {
		return "", ErrInvalidRegistration
	}
	if len(methods) == 0 {
		return "", ErrInvalidRegistration
	}
	allowed := make(map[Method]bool, len(methods))
	for _, m := range methods {
		if !m.Valid() {
			return "", fmt.Errorf("%w: %q", ErrInvalidMethod, m)
		}
		allowed[m] = true
	}

	a.mu.Lock()
	defer a.mu.Unlock()

	a.nextCred++
	var id CredentialID
	for {
		id = newCredentialID()
		if _, exists := a.creds[id]; !exists {
			break
		}
	}
	a.creds[id] = &credential{
		id:      id,
		site:    site,
		account: account,
		methods: allowed,
		seq:     a.nextCred,
	}
	return id, nil
}

// Remove revokes a credential. Revocation is immediate: it applies to the
// live registry and to every verified snapshot that still lists the credential.
// Remove reports false when the ID was never registered.
func (a *Authenticator) Remove(id CredentialID) bool {
	a.mu.Lock()
	defer a.mu.Unlock()
	if _, ok := a.creds[id]; !ok {
		return false
	}
	delete(a.creds, id)
	return true
}

// StartDiscovery begins a discovery round for site. Until VerifyDevice
// succeeds, the round reports only DiscoveryWaiting, whether or not the site
// has any credentials. Starting a new round supersedes the previous one; its
// cursors stop working.
func (a *Authenticator) StartDiscovery(site SiteID) (DiscoveryID, DiscoveryPage, error) {
	if site == "" {
		return "", DiscoveryPage{}, ErrInvalidSite
	}
	a.mu.Lock()
	defer a.mu.Unlock()

	a.nextDiscovery++
	var id DiscoveryID
	for {
		id = DiscoveryID("d-" + strconv.FormatUint(a.nextDiscovery, 10) + "-" + randomToken())
		if a.active == nil || a.active.id != id {
			break
		}
	}
	a.active = &discovery{
		id:       id,
		site:     site,
		token:    randomToken(),
		receipts: make(map[Receipt]receiptEntry),
	}
	return id, DiscoveryPage{Status: DiscoveryWaiting}, nil
}

// VerifyDevice marks the round's device verification as complete and freezes
// the candidate set and its order at this instant. Credentials registered
// afterwards belong to a later round; credentials removed later stay in the
// snapshot but can no longer be selected.
func (a *Authenticator) VerifyDevice(id DiscoveryID) error {
	a.mu.Lock()
	defer a.mu.Unlock()
	d, err := a.round(id)
	if err != nil {
		return err
	}
	if d.verified {
		return nil
	}
	d.verified = true
	d.snapshot = make([]snapshotEntry, 0)
	for _, c := range a.creds {
		if c.site != d.site {
			continue
		}
		methods := make([]Method, 0, len(c.methods))
		for _, m := range []Method{MethodPresence, MethodPIN, MethodBiometric} {
			if c.methods[m] {
				methods = append(methods, m)
			}
		}
		d.snapshot = append(d.snapshot, snapshotEntry{
			id:      c.id,
			site:    c.site,
			account: c.account,
			methods: methods,
			seq:     c.seq,
		})
	}
	sortSnapshot(d.snapshot)
	return nil
}

// round returns the active round only. A superseded round is treated as
// missing so that stale cursors cannot be replayed.
func (a *Authenticator) round(id DiscoveryID) (*discovery, error) {
	if a.active == nil || a.active.id != id {
		return nil, ErrDiscoveryNotFound
	}
	return a.active, nil
}

func sortSnapshot(entries []snapshotEntry) {
	sort.Slice(entries, func(i, j int) bool {
		return entries[i].seq < entries[j].seq
	})
}

func newCredentialID() CredentialID {
	return CredentialID("c-" + randomToken())
}

func randomToken() string {
	var b [16]byte
	if _, err := rand.Read(b[:]); err != nil {
		panic("localauth: entropy source failed: " + err.Error())
	}
	return base64.RawURLEncoding.EncodeToString(b[:])
}

func encodeCursor(d *discovery, offset int) Cursor {
	raw := strings.Join([]string{"v1", d.token, strconv.Itoa(offset)}, ".")
	return Cursor(base64.RawURLEncoding.EncodeToString([]byte(raw)))
}

func decodeCursor(c Cursor) (token string, offset int, ok bool) {
	b, err := base64.RawURLEncoding.DecodeString(string(c))
	if err != nil {
		return "", 0, false
	}
	parts := strings.Split(string(b), ".")
	if len(parts) != 3 || parts[0] != "v1" {
		return "", 0, false
	}
	n, err := strconv.Atoi(parts[2])
	if err != nil || n < 0 {
		return "", 0, false
	}
	return parts[1], n, true
}

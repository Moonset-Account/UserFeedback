package encryptedindex

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"sync"
	"time"
)

// Request is one association mutation submitted by the archive client.
type Request struct {
	// RequestID is the client-generated idempotency key. Repeating the same
	// RequestID with the same payload returns the original token and never
	// appends a second link.
	RequestID string
	Keyword   Keyword
	Doc       DocCode
	Op        Op
}

func (r Request) validate() error {
	if r.RequestID == "" {
		return errors.New("encryptedindex: Request.RequestID is required for idempotent submission")
	}
	if r.Keyword == "" {
		return errors.New("encryptedindex: Request.Keyword must not be empty")
	}
	if r.Doc == "" {
		return errors.New("encryptedindex: Request.Doc must not be empty")
	}
	if !r.Op.Valid() {
		return fmt.Errorf("encryptedindex: unsupported operation %d", r.Op)
	}
	return nil
}

// fingerprint canonicalizes the mutation payload bound to a RequestID.
func (r Request) fingerprint() string {
	h := sha256.New()
	fmt.Fprintf(h, "v1\n%s\n%s\n%s\n", r.Keyword, r.Doc, r.Op.String())
	return hex.EncodeToString(h.Sum(nil))
}

// PendingLink is the fully prepared but possibly not yet persisted link. It is
// passed to fault-injection hooks so simulations can inspect the derived
// location/secret and decide where the simulated power loss occurs.
type PendingLink struct {
	Request Request
	// Seq is the sequence the new link will carry.
	Seq uint64
	// Secret is the freshly allocated independent link secret.
	Secret LinkSecret
	// Prev is the committed predecessor head used when building the link
	// (zero value when this is the keyword's first link).
	Prev HeadState
	// Location is the store key derived from Secret.
	Location [32]byte
	// Blob is the complete authenticated storage value.
	Blob []byte
}

// Hooks are fault-injection points used by the synthetic power-loss
// simulations. A hook returning an error aborts Submit; returning
// ErrSimulatedPowerLoss models the machine losing power at that exact point
// (the test then discards the Client and constructs a new one over the same
// Store to model restart). Hooks are nil in production use.
type Hooks struct {
	// BeforeRecordPersist runs after sealing and before Store.PutRecord.
	// A crash here means nothing reached disk for the new record.
	BeforeRecordPersist func(p PendingLink) error
	// AfterRecordPersist runs after PutRecord returned successfully and before
	// the atomic head+intent commit. A crash here leaves a durable but
	// unreachable orphan record and the old committed head.
	AfterRecordPersist func(p PendingLink) error
	// BeforeCommit runs immediately before CommitMutation.
	BeforeCommit func(p PendingLink) error
}

// Client is the writer-side orchestrator implementing the stateful encrypted
// index update protocol.
//
// Update protocol per request:
//  1. Deduplicate on RequestID via the durable intent log.
//  2. Read the committed head (or genesis) for the keyword.
//  3. Allocate a fresh independent link secret; derive location/key; seal the
//     record containing the previous secret, keyword, seq, doc and op.
//  4. Persist the record (durability boundary 1).
//  5. Atomically commit the new head and the request intent (commit point /
//     durability boundary 2). The new token is only returned after this.
type Client struct {
	ix    *Index
	store Store
	hooks Hooks

	// tokenKeyOverride carries the optional key from WithClientTokenKey until
	// the Index is constructed.
	tokenKeyOverride []byte

	mu       sync.Mutex
	keyLocks map[Keyword]*sync.Mutex
}

// ClientOption configures a Client.
type ClientOption func(*Client)

// WithClientHooks installs fault-injection hooks.
func WithClientHooks(h Hooks) ClientOption {
	return func(c *Client) { c.hooks = h }
}

// WithTokenKey reuses the given token HMAC key (e.g. across simulated
// restarts). If unset the Index generates a random key.
func WithClientTokenKey(key []byte) ClientOption {
	return func(c *Client) {
		// The Index is constructed lazily in NewClient; stash via a dedicated
		// field through the index option path instead.
		c.tokenKeyOverride = append([]byte(nil), key...)
	}
}

// NewClient creates a writer client over store.
func NewClient(store Store, opts ...ClientOption) (*Client, error) {
	c := &Client{store: store, keyLocks: map[Keyword]*sync.Mutex{}}
	for _, opt := range opts {
		opt(c)
	}
	ixOpts := []Option{}
	if len(c.tokenKeyOverride) >= 16 {
		ixOpts = append(ixOpts, WithTokenKey(c.tokenKeyOverride))
	}
	ix, err := NewIndex(store, ixOpts...)
	if err != nil {
		return nil, err
	}
	c.ix = ix
	return c, nil
}

// Index exposes the query engine wired to the same store and token key.
func (c *Client) Index() *Index { return c.ix }

// TokenKey returns the token integrity key in use.
func (c *Client) TokenKey() []byte { return c.ix.TokenKey() }

// lockFor returns the per-keyword serialization lock, creating it on demand.
func (c *Client) lockFor(kw Keyword) *sync.Mutex {
	c.mu.Lock()
	defer c.mu.Unlock()
	l, ok := c.keyLocks[kw]
	if !ok {
		l = &sync.Mutex{}
		c.keyLocks[kw] = l
	}
	return l
}

// Add is a convenience wrapper for Submit with OpAdd.
func (c *Client) Add(ctx context.Context, requestID string, keyword Keyword, doc DocCode) (*Token, error) {
	return c.Submit(ctx, Request{RequestID: requestID, Keyword: keyword, Doc: doc, Op: OpAdd})
}

// Revoke is a convenience wrapper for Submit with OpRevoke.
func (c *Client) Revoke(ctx context.Context, requestID string, keyword Keyword, doc DocCode) (*Token, error) {
	return c.Submit(ctx, Request{RequestID: requestID, Keyword: keyword, Doc: doc, Op: OpRevoke})
}

// Submit applies one association mutation with idempotent request semantics and
// returns the token for the committed head. Duplicate submissions with the
// same RequestID return the original token without appending a link.
func (c *Client) Submit(ctx context.Context, req Request) (*Token, error) {
	if err := req.validate(); err != nil {
		return nil, err
	}
	fp := req.fingerprint()
	lock := c.lockFor(req.Keyword)
	lock.Lock()
	defer lock.Unlock()

	const maxCASAttempts = 32
	for attempt := 0; attempt < maxCASAttempts; attempt++ {
		// Fast idempotency path: a previous attempt (possibly by another client
		// process) already committed this exact request.
		if ir, err := c.store.GetIntent(ctx, req.RequestID); err == nil {
			if ir.Fingerprint != fp {
				return nil, fmt.Errorf("%w: request %q", ErrRequestConflict, req.RequestID)
			}
			return ParseToken(ir.TokenWire, c.ix.tokenKey)
		} else if !errors.Is(err, ErrNotFound) {
			return nil, fmt.Errorf("encryptedindex: read intent: %w", err)
		}

		prev, err := c.store.GetHead(ctx, req.Keyword)
		var expected *HeadState
		var prevSecret LinkSecret
		var seq uint64 = 1
		switch {
		case err == nil:
			expected = &prev
			prevSecret = prev.Secret
			seq = prev.Seq + 1
		case errors.Is(err, ErrNotFound):
			// Genesis: no previous secret; the first record carries zeros.
		default:
			return nil, fmt.Errorf("encryptedindex: read head: %w", err)
		}

		secret, err := newLinkSecret()
		if err != nil {
			return nil, err
		}
		loc := Location(secret)
		record := &recordData{
			Version:   protocolVersion,
			Keyword:   string(req.Keyword),
			Seq:       seq,
			Prev:      prevSecret,
			Doc:       string(req.Doc),
			Op:        req.Op,
			Timestamp: time.Now().UnixNano(),
		}
		blob, err := sealRecord(secret, loc, encodeRecordData(record))
		if err != nil {
			return nil, err
		}
		pending := PendingLink{
			Request:  req,
			Seq:      seq,
			Secret:   secret,
			Prev:     headOrZero(prev, expected),
			Location: loc,
			Blob:     blob,
		}

		if c.hooks.BeforeRecordPersist != nil {
			if err := c.hooks.BeforeRecordPersist(pending); err != nil {
				return nil, err
			}
		}

		// Durability boundary 1: the encrypted record is on disk.
		if err := c.store.PutRecord(ctx, loc, blob); err != nil {
			return nil, fmt.Errorf("encryptedindex: persist record: %w", err)
		}

		if c.hooks.AfterRecordPersist != nil {
			if err := c.hooks.AfterRecordPersist(pending); err != nil {
				return nil, err
			}
		}

		tok, err := NewToken(req.Keyword, seq, secret, time.Time{})
		if err != nil {
			return nil, err
		}
		wire, err := tok.Encode(c.ix.tokenKey)
		if err != nil {
			return nil, err
		}

		if c.hooks.BeforeCommit != nil {
			if err := c.hooks.BeforeCommit(pending); err != nil {
				return nil, err
			}
		}

		commit := MutationCommit{
			RequestID:   req.RequestID,
			Fingerprint: fp,
			TokenWire:   wire,
			Expected:    expected,
			NewHead:     HeadState{Keyword: req.Keyword, Seq: seq, Secret: secret},
		}
		ir, duplicate, err := c.store.CommitMutation(ctx, commit)
		if err != nil {
			if errors.Is(err, ErrRequestConflict) {
				return nil, err
			}
			if errors.Is(err, ErrHeadConflict) {
				// A concurrent committer advanced the head. Our persisted record
				// is an unreachable orphan; retry from the new head with a fresh
				// independent secret, exactly as a new attempt would.
				continue
			}
			return nil, fmt.Errorf("encryptedindex: commit head: %w", err)
		}
		if duplicate {
			if ir.Fingerprint != fp {
				return nil, fmt.Errorf("%w: request %q", ErrRequestConflict, req.RequestID)
			}
			return ParseToken(ir.TokenWire, c.ix.tokenKey)
		}
		return tok, nil
	}
	return nil, fmt.Errorf("encryptedindex: gave up after %d head-conflict retries for request %q", maxCASAttempts, req.RequestID)
}

// headOrZero returns prev when a head exists, otherwise the zero HeadState.
func headOrZero(prev HeadState, expected *HeadState) HeadState {
	if expected == nil {
		return HeadState{}
	}
	return prev
}

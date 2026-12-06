package encryptedindex

import (
	"context"
	"errors"
	"fmt"
	"sort"
	"time"
)

// DocState is the recovered state of one document at the link where its most
// recent operation occurred (traversal is newest-first, so the first
// encounter wins).
type DocState struct {
	Doc DocCode
	Op  Op
	Seq uint64
}

// QueryResult is the point-in-time view reconstructed from a token head.
type QueryResult struct {
	// Token is the parsed capability used for the query.
	Token *Token
	// Keyword is the token's keyword.
	Keyword Keyword
	// Complete is false when traversal stopped at an authentication or chain
	// fault. When false, Fault describes the first problem and the slices below
	// contain only the links recovered before it.
	Complete bool
	// History lists every successfully decoded link in newest-to-oldest
	// traversal order (including superseded operations).
	History []DocState
	// States maps each document seen in the recovered prefix to its most recent
	// operation.
	States map[DocCode]Op
	// Listed is the sorted list of documents whose most recent operation is
	// OpAdd. It is the answer to "list the documents for this keyword at the
	// token's point in time".
	Listed []DocCode
	// Fault is non-nil when Complete is false.
	Fault *QueryFault
}

// IncompleteError returns the fault as an error when the result is incomplete,
// or nil when the traversal completed.
func (r *QueryResult) IncompleteError() error {
	if r == nil || r.Complete || r.Fault == nil {
		return nil
	}
	return fmt.Errorf("%w: %w", ErrIncompleteQuery, r.Fault)
}

// Index is the storage-layer query engine. It is safe for concurrent use.
type Index struct {
	store    Store
	tokenKey []byte
}

// Option configures an Index.
type Option func(*Index)

// WithTokenKey supplies the HMAC key used to sign and verify query tokens. A
// random key is generated when unset; tests and multi-process simulations must
// reuse the same key across restarts via TokenKey.
func WithTokenKey(key []byte) Option {
	return func(ix *Index) {
		if len(key) >= 16 {
			ix.tokenKey = append([]byte(nil), key...)
		}
	}
}

// NewIndex builds the query engine over the given durable Store.
func NewIndex(store Store, opts ...Option) (*Index, error) {
	ix := &Index{store: store}
	for _, opt := range opts {
		opt(ix)
	}
	if len(ix.tokenKey) < 16 {
		key, err := newTokenKey()
		if err != nil {
			return nil, err
		}
		ix.tokenKey = key
	}
	return ix, nil
}

// TokenKey returns a copy of the token integrity key.
func (ix *Index) TokenKey() []byte {
	return append([]byte(nil), ix.tokenKey...)
}

// Store returns the underlying store (mainly for wiring and tests).
func (ix *Index) Store() Store { return ix.store }

// IssueToken reads the committed head for keyword from the store and mints a
// fresh query token. This is the storage-layer entry point for issuing a
// one-time query capability to the archive outsourcing party.
func (ix *Index) IssueToken(ctx context.Context, keyword Keyword) (*Token, string, error) {
	head, err := ix.store.GetHead(ctx, keyword)
	if err != nil {
		return nil, "", err
	}
	tok, err := NewToken(keyword, head.Seq, head.Secret, time.Time{})
	if err != nil {
		return nil, "", err
	}
	wire, err := tok.Encode(ix.tokenKey)
	if err != nil {
		return nil, "", err
	}
	return tok, wire, nil
}

// Query parses a token wire string and performs the backward traversal.
//
// It never consults the mutable current head: the token itself is the
// authorized head, so an older token always reconstructs the older prefix. The
// returned result is always non-nil; when the chain is damaged the error
// satisfies errors.Is(err, ErrIncompleteQuery) and the result carries
// Complete=false with partial state.
func (ix *Index) Query(ctx context.Context, tokenWire string) (*QueryResult, error) {
	tok, err := ParseToken(tokenWire, ix.tokenKey)
	if err != nil {
		return nil, err
	}
	return ix.QueryToken(ctx, tok)
}

// QueryToken performs traversal for an already parsed token.
func (ix *Index) QueryToken(ctx context.Context, tok *Token) (*QueryResult, error) {
	res := &QueryResult{
		Token:    tok,
		Keyword:  tok.Keyword,
		Complete: true,
		History:  []DocState{},
		States:   map[DocCode]Op{},
		Listed:   []DocCode{},
	}

	secret := tok.Head
	expectedSeq := tok.Seq
	visited := 0

	for {
		// Defensive bound: a valid chain for seq n has at most n links.
		if expectedSeq == 0 || visited > int(tok.Seq)+1 {
			res.Complete = false
			res.Fault = &QueryFault{Kind: FaultChainGap, Seq: expectedSeq, Location: Location(secret),
				Err: fmt.Errorf("%w: traversal exceeded token sequence %d", ErrChainBroken, tok.Seq)}
			break
		}

		loc := Location(secret)
		blob, err := ix.store.GetRecord(ctx, loc)
		if err != nil {
			kind := FaultMissingRecord
			if !errors.Is(err, ErrNotFound) {
				// Backend failure is reported as a broken/unreadable link.
				kind = FaultMissingRecord
			}
			res.Complete = false
			res.Fault = &QueryFault{Kind: kind, Seq: expectedSeq, Location: loc, Err: err}
			break
		}

		plaintext, err := openRecord(secret, loc, blob)
		if err != nil {
			kind := FaultAuthentication
			if errors.Is(err, ErrMalformedRecord) {
				kind = FaultMalformedRecord
			}
			res.Complete = false
			res.Fault = &QueryFault{Kind: kind, Seq: expectedSeq, Location: loc, Err: err}
			break
		}

		d, err := decodeRecordData(plaintext)
		if err != nil {
			res.Complete = false
			res.Fault = &QueryFault{Kind: FaultMalformedRecord, Seq: expectedSeq, Location: loc, Err: err}
			break
		}

		// Authenticated metadata checks bind the link into the expected chain
		// position and keyword scope.
		if d.Seq != expectedSeq {
			res.Complete = false
			res.Fault = &QueryFault{Kind: FaultChainGap, Seq: expectedSeq, Location: loc,
				Err: fmt.Errorf("%w: expected seq %d but record carries %d", ErrChainBroken, expectedSeq, d.Seq)}
			break
		}
		if d.Keyword != string(tok.Keyword) {
			res.Complete = false
			res.Fault = &QueryFault{Kind: FaultKeywordMismatch, Seq: expectedSeq, Location: loc,
				Err: fmt.Errorf("%w: record keyword %q does not match token keyword %q",
					ErrChainBroken, d.Keyword, tok.Keyword)}
			break
		}

		ds := DocState{Doc: DocCode(d.Doc), Op: d.Op, Seq: d.Seq}
		res.History = append(res.History, ds)
		// Newest-first traversal: only the first occurrence of a document is
		// its most recent operation.
		if _, seen := res.States[ds.Doc]; !seen {
			res.States[ds.Doc] = ds.Op
		}
		visited++

		if d.Prev.IsZero() {
			if d.Seq != 1 {
				res.Complete = false
				res.Fault = &QueryFault{Kind: FaultChainGap, Seq: d.Seq, Location: loc,
					Err: fmt.Errorf("%w: genesis marker at seq %d instead of 1", ErrChainBroken, d.Seq)}
				break
			}
			break // reached the genesis link: full prefix reconstructed
		}

		secret = d.Prev
		expectedSeq = d.Seq - 1
	}

	res.Listed = make([]DocCode, 0, len(res.States))
	for doc, op := range res.States {
		if op == OpAdd {
			res.Listed = append(res.Listed, doc)
		}
	}
	sort.Slice(res.Listed, func(i, j int) bool { return res.Listed[i] < res.Listed[j] })

	if !res.Complete {
		return res, res.IncompleteError()
	}
	return res, nil
}

// QueryOnce enforces single-use token semantics: the token id is durably
// consumed before traversal. A second presentation returns ErrTokenConsumed.
// The underlying Query snapshot logic is unchanged.
func (ix *Index) QueryOnce(ctx context.Context, tokenWire string) (*QueryResult, error) {
	tok, err := ParseToken(tokenWire, ix.tokenKey)
	if err != nil {
		return nil, err
	}
	consumed, err := ix.store.ConsumeToken(ctx, tok.ID)
	if err != nil {
		return nil, fmt.Errorf("encryptedindex: consume token: %w", err)
	}
	if !consumed {
		return nil, fmt.Errorf("%w: token %x for keyword %q", ErrTokenConsumed, tok.ID[:8], tok.Keyword)
	}
	return ix.QueryToken(ctx, tok)
}

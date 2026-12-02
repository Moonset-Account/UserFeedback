package minres

import (
	"fmt"
	"sync"
)

// Resolver runs local, minimised delegation resolution against a synthetic
// Authority. It owns the delegation cache and the query observer.
type Resolver struct {
	auth     *Authority
	tree     *ZoneTree
	cache    *CutCache
	observer *Observer
	clock    Clock

	// resolveMu serialises the descent critical section. This is a purely
	// local, deterministic simulator with no network I/O, so serialising
	// resolution gives a strong, race-free guarantee: each delegation cut is
	// learned at most once, even when many resolutions interleave. Repeated
	// resolutions still benefit from the cache and only issue the terminal
	// query for their own leaf name.
	resolveMu sync.Mutex
}

// NewResolver wires an authority, its tree, a clock and a fresh cache and
// observer together.
func NewResolver(auth *Authority, tree *ZoneTree, clock Clock) *Resolver {
	return &Resolver{
		auth:     auth,
		tree:     tree,
		cache:    NewCutCache(clock),
		observer: NewObserver(clock),
		clock:    clock,
	}
}

// Observer exposes every query the resolver has sent.
func (r *Resolver) Observer() *Observer { return r.observer }

// Cache exposes the delegation cut cache.
func (r *Resolver) Cache() *CutCache { return r.cache }

// Resolve answers qname/qtype while revealing as little of the name as
// possible to each intermediate zone. Aliases restart minimised resolution
// from the available (still-trusted) delegations for the new name.
func (r *Resolver) Resolve(qname Name, qtype RType) (Result, error) {
	// Hold the descent lock for the whole resolution (including any alias
	// restarts) so interleaved callers cannot race on the shared cache.
	r.resolveMu.Lock()
	defer r.resolveMu.Unlock()

	result := Result{}
	visited := make(map[string]bool)
	current := qname

	for {
		if visited[current.String()] {
			return Result{}, fmt.Errorf("%w at %s", ErrCNAMELoop, current.String())
		}
		visited[current.String()] = true
		if len(visited) > maxCNAME+1 {
			return Result{}, ErrTooManyCNAME
		}

		resp, err := r.resolveMinimised(current, qtype)
		if err != nil {
			return Result{}, err
		}
		switch resp.Kind {
		case KindAnswer:
			result.Records = resp.Records
			if len(resp.Records) == 0 {
				result.NoData = true
				return result, ErrNoData
			}
			return result, nil
		case KindNXDomain:
			return result, ErrNXDomain
		case KindAlias:
			result.AliasChain = append(result.AliasChain, resp.Alias)
			// Re-enter the whole flow for the new name. Any still-valid
			// cached cuts for that tree are reused; otherwise resolution
			// starts again from the root delegation.
			current = resp.Alias
			continue
		default:
			return Result{}, fmt.Errorf("minres: unexpected terminal response kind %d", resp.Kind)
		}
	}
}

// resolveMinimised walks the delegation tree toward qname. At every step the
// current parent zone is asked only for the next single label (an NS query
// on "<label>.<zone>"). The full qname and the caller's qtype are sent only
// once the authoritative zone for qname has been reached.
func (r *Resolver) resolveMinimised(qname Name, qtype RType) (Response, error) {
	// Begin at the deepest still-trusted cached cut for qname. If every
	// relevant cut has expired this yields the root, so resolution
	// transparently falls back to the nearest trusted ancestor.
	zone, servers, ok := r.cache.TrustedStart(qname)
	if !ok {
		zone = r.tree.Root().Name
		servers = []string{r.tree.Root().ServerID}
	}

	relative, err := zone.RelativeLabels(qname)
	if err != nil {
		return Response{}, err
	}

	// Descend one label at a time while the current zone can still hand us
	// a deeper delegation. Labels above the zone are stored leftmost-first,
	// so the label immediately above the current zone is the LAST element of
	// relative. When no child delegation exists for that label the current
	// zone is already authoritative: stop probing and ask the real question.
	for len(relative) > 0 {
		label := relative[len(relative)-1]
		probe := JoinName([]string{label}, zone)
		serverID := pickServer(servers)

		// Only send an NS probe when this label is a known delegation point.
		// Otherwise (empty non-terminal) the same zone stays authoritative
		// and we keep walking its labels without an extra round trip.
		if curZone, exists := r.tree.ByName(zone); exists && curZone.Child(label) != nil {
			resp, err := r.learnCut(probe, serverID)
			if err != nil {
				return Response{}, err
			}
			switch resp.Kind {
			case KindReferral:
				zone = probe
				servers = resp.DelegNS
			case KindAlias:
				// A CNAME seen while minimising ends this descent; the outer
				// Resolve restarts at the alias target.
				return resp, nil
			default:
				return Response{}, fmt.Errorf("minres: unexpected NS response kind %d", resp.Kind)
			}
		}

		// Consume the label closest to the zone.
		relative = relative[:len(relative)-1]
	}

	// zone is now the apex authoritative for qname. Only here do we reveal
	// the complete name together with the caller's real record type.
	serverID := pickServer(servers)
	return r.auth.Ask(r.observer, serverID, qname, qtype)
}

// pickServer chooses one server from a delegation. The synthetic model gives
// every cut a single server, but the list is honoured for completeness.
func pickServer(servers []string) string {
	if len(servers) == 0 {
		// This should never happen for a well-formed tree; fail loudly rather
		// than silently querying an empty server ID.
		panic("minres: delegation cut has no servers")
	}
	return servers[0]
}

// learnCut returns the referral for the delegation cut at probe, serving a
// still-valid cached entry when present and otherwise querying the parent
// zone once and recording the cut. Resolve holds resolveMu across the whole
// descent, so no two callers can learn the same cut concurrently.
func (r *Resolver) learnCut(probe Name, serverID string) (Response, error) {
	if entry, ok := r.cache.lookupExact(probe); ok {
		return Response{
			Kind:    KindReferral,
			DelegNS: entry.servers,
		}, nil
	}

	resp, err := r.auth.Ask(r.observer, serverID, probe, TypeNS)
	if err != nil {
		return Response{}, err
	}
	if resp.Kind == KindReferral {
		r.cache.Put(probe, resp.DelegNS, resp.DelegTTL)
	}
	return resp, nil
}

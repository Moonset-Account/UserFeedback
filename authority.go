package minres

import "fmt"

// Authority is the local stand-in for the whole DNS server fleet. Given the
// delegation tree it synthesises referral answers for NS questions at cut
// points, and consults the AnswerBook for every other (terminal) question.
type Authority struct {
	tree *ZoneTree
	book *AnswerBook
}

// NewAuthority wires the tree and its preset answers together.
func NewAuthority(tree *ZoneTree, book *AnswerBook) *Authority {
	return &Authority{tree: tree, book: book}
}

// Ask delivers one query to a zone server and returns its preset or
// synthesised response. Every call is also handed to the observer so tests
// can inspect exactly which server saw which QNAME/QTYPE.
func (a *Authority) Ask(observer *Observer, serverID string, qname Name, qtype RType) (Response, error) {
	observer.record(serverID, qname, qtype)

	zone, ok := a.zoneForServer(serverID)
	if !ok {
		return Response{}, fmt.Errorf("%w: server %q", ErrMisconfiguredAuthority, serverID)
	}

	// NS questions during minimised descent are answered with a referral
	// when the asked single label names a child delegation.
	if qtype == TypeNS {
		if child, _, ok := a.referralTarget(zone, qname); ok {
			return Response{
				Kind:     KindReferral,
				DelegNS:  []string{child.ServerID},
				DelegTTL: zone.CutTTL(a.tree.DefaultTTL()),
			}, nil
		}
	}

	// Everything else must be a configured preset of this zone.
	answers, ok := a.book.forServer(serverID)
	if !ok {
		return Response{}, fmt.Errorf("%w: server %q has no answer table", ErrMisconfiguredAuthority, serverID)
	}
	preset, ok := answers.lookup(qname, qtype)
	if !ok {
		return Response{}, fmt.Errorf("%w: %s %s on %q", ErrMisconfiguredAuthority, qname.String(), qtype.String(), serverID)
	}
	return preset.toResponse(), nil
}

// referralTarget reports whether qname asks this zone about exactly one child
// label that is a real delegation point.
func (a *Authority) referralTarget(zone *Zone, qname Name) (child *Zone, label string, ok bool) {
	rel, err := zone.Name.RelativeLabels(qname)
	if err != nil || len(rel) != 1 {
		return nil, "", false
	}
	child = zone.Child(rel[0])
	if child == nil {
		return nil, "", false
	}
	return child, rel[0], true
}

// zoneForServer resolves a server ID to the zone it serves.
func (a *Authority) zoneForServer(serverID string) (*Zone, bool) {
	for _, z := range a.tree.All() {
		if z.ServerID == serverID {
			return z, true
		}
	}
	return nil, false
}

func (p Preset) toResponse() Response {
	switch {
	case !p.Alias.IsRoot():
		return Response{Kind: KindAlias, Alias: p.Alias, ZoneTTL: p.TTL}
	case p.RCode == NXDomain:
		return Response{Kind: KindNXDomain, ZoneTTL: p.TTL}
	default:
		return Response{Kind: KindAnswer, Records: p.Records, ZoneTTL: p.TTL}
	}
}

package minres

// Zone describes one node of the synthetic delegation tree.
type Zone struct {
	// Name is the zone apex ("." for the root).
	Name Name
	// ServerID identifies the authoritative server that answers for the
	// zone. Observed queries are attributed to this ID.
	ServerID string
	// Children maps a single label to a child zone. A label present in the
	// tree is a delegation point; an absent label is an empty non-terminal
	// from the point of view of the parent.
	Children map[string]*Zone
	// DelegTTL is the lifetime granted to cuts delegated *from* this zone
	// to each child. Zero means the resolver's default TTL applies.
	DelegTTL int64
}

// ZoneTree is the full delegation graph rooted at the root zone.
type ZoneTree struct {
	root       *Zone
	byName     map[string]*Zone
	defaultTTL int64
}

// NewZoneTree builds a tree around root and indexes every zone by name.
// defaultTTL is used for delegation cuts whose parent sets no explicit TTL.
func NewZoneTree(root *Zone, defaultTTL int64) *ZoneTree {
	t := &ZoneTree{
		root:       root,
		byName:     make(map[string]*Zone),
		defaultTTL: defaultTTL,
	}
	t.index(root)
	return t
}

func (t *ZoneTree) index(z *Zone) {
	t.byName[z.Name.String()] = z
	for _, c := range z.Children {
		t.index(c)
	}
}

// Root returns the root zone.
func (t *ZoneTree) Root() *Zone { return t.root }

// ByName looks up a zone by its apex name, returning nil when absent.
func (t *ZoneTree) ByName(n Name) (*Zone, bool) {
	z, ok := t.byName[n.String()]
	return z, ok
}

// All returns every indexed zone. The order is unspecified.
func (t *ZoneTree) All() []*Zone {
	out := make([]*Zone, 0, len(t.byName))
	for _, z := range t.byName {
		out = append(out, z)
	}
	return out
}

// Child returns the child zone of parent reached via label, or nil.
func (z *Zone) Child(label string) *Zone {
	if z.Children == nil {
		return nil
	}
	return z.Children[lower(label)]
}

// CutTTL resolves the TTL to attach to a cut delegated from this zone.
func (z *Zone) CutTTL(fallback int64) int64 {
	if z.DelegTTL > 0 {
		return z.DelegTTL
	}
	return fallback
}

// AddChild registers child under z (builder helper) and returns child so
// calls can be chained.
func (z *Zone) AddChild(child *Zone) *Zone {
	if z.Children == nil {
		z.Children = make(map[string]*Zone)
	}
	if len(child.Name.labels) == 0 {
		panic("minres: cannot attach root as a child")
	}
	label := child.Name.labels[0]
	z.Children[label] = child
	return child
}

// DefaultTTL reports the tree-wide fallback cut TTL.
func (t *ZoneTree) DefaultTTL() int64 { return t.defaultTTL }

func lower(s string) string {
	b := []byte(s)
	for i := range b {
		if b[i] >= 'A' && b[i] <= 'Z' {
			b[i] += 'a' - 'A'
		}
	}
	return string(b)
}

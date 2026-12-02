package minres

import "fmt"

// Preset is one preconfigured authoritative answer, keyed by the exact
// question that reaches a zone's server.
type Preset struct {
	// Name is the QNAME exactly as asked.
	Name Name
	// Type is the QTYPE exactly as asked.
	Type RType
	// RCode selects an ordinary answer (NoError) or NXDOMAIN.
	RCode RCode
	// Records carries the answer payload for NoError. An empty slice means
	// NoData (the name exists but not with this type).
	Records []Record
	// Alias, when set (non-root), makes this preset a CNAME answer whose
	// canonical target is this name.
	Alias Name
	// TTL is the record TTL reported with the answer/alias.
	TTL int64
}

// ZoneAnswers holds the presets of one authoritative zone server.
type ZoneAnswers struct {
	// ServerID must match Zone.ServerID.
	ServerID string
	presets  map[string]Preset
}

// NewZoneAnswers creates an empty preset table for a server.
func NewZoneAnswers(serverID string) *ZoneAnswers {
	return &ZoneAnswers{ServerID: serverID, presets: make(map[string]Preset)}
}

// Add registers p, keyed on its question. It panics on duplicate questions so
// fixture mistakes surface immediately.
func (a *ZoneAnswers) Add(p Preset) *ZoneAnswers {
	key := questionKey(p.Name, p.Type)
	if _, dup := a.presets[key]; dup {
		panic("minres: duplicate preset for " + key)
	}
	a.presets[key] = p
	return a
}

func questionKey(n Name, t RType) string {
	return fmt.Sprintf("%s|%d", n.String(), uint16(t))
}

// lookup returns the preset for a question.
func (a *ZoneAnswers) lookup(n Name, t RType) (Preset, bool) {
	p, ok := a.presets[questionKey(n, t)]
	return p, ok
}

// AnswerBook is the union of every zone's preset tables.
type AnswerBook struct {
	byServer map[string]*ZoneAnswers
}

// NewAnswerBook creates an empty answer book.
func NewAnswerBook() *AnswerBook {
	return &AnswerBook{byServer: make(map[string]*ZoneAnswers)}
}

// Add registers a zone's preset table.
func (b *AnswerBook) Add(a *ZoneAnswers) *AnswerBook {
	b.byServer[a.ServerID] = a
	return b
}

func (b *AnswerBook) forServer(id string) (*ZoneAnswers, bool) {
	a, ok := b.byServer[id]
	return a, ok
}

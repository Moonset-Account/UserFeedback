package channelbinding

import (
	"bytes"
	"fmt"
	"sort"
)

// Direction is the observation direction of a record relative to the
// transcript's recorder.
type Direction uint8

const (
	// DirSent means the recorder itself sent the wire event.
	DirSent Direction = 1
	// DirRecv means the recorder received the wire event from the peer.
	DirRecv Direction = 2
)

// String returns the stable direction name.
func (d Direction) String() string {
	switch d {
	case DirSent:
		return "sent"
	case DirRecv:
		return "recv"
	default:
		return fmt.Sprintf("direction(%d)", uint8(d))
	}
}

// EventKind classifies a protocol item carried in a transcript.
type EventKind uint8

const (
	// KindEpoch marks the generation that the transcript establishes.
	KindEpoch EventKind = 1
	// KindNonce carries one party's random quantity.
	KindNonce EventKind = 2
	// KindChoice carries one confirmed protocol selection entry.
	KindChoice EventKind = 3
	// KindFragment carries one transport fragment of a logical extension.
	KindFragment EventKind = 4
	// KindAck records one role's sequential acknowledgment of an extension.
	KindAck EventKind = 5
)

// String returns the stable event kind name.
func (k EventKind) String() string {
	switch k {
	case KindEpoch:
		return "epoch"
	case KindNonce:
		return "nonce"
	case KindChoice:
		return "choice"
	case KindFragment:
		return "fragment"
	case KindAck:
		return "ack"
	default:
		return fmt.Sprintf("event-kind(%d)", uint8(k))
	}
}

// Event is one canonical wire item. The same Event sequence is observed by both
// endpoints; each endpoint's Transcript annotates it with the observation
// Direction relative to its own role.
type Event struct {
	// ID is the stable wire sequence identifier, matched across the two logs.
	ID uint64
	// Sender is the role that originated the wire item.
	Sender Role
	// Kind selects which payload fields are meaningful.
	Kind EventKind

	// Generation is used by KindEpoch.
	Generation uint64
	// Nonce is used by KindNonce.
	Nonce []byte
	// Choice is used by KindChoice.
	Choice Choice
	// Fragment is used by KindFragment.
	Fragment Fragment
	// ExtID is used by KindAck (the acknowledged logical extension).
	ExtID string
	// AckRole is used by KindAck: the role giving the acknowledgment.
	AckRole Role
}

// Record is an Event as observed by one recorder, plus the derived direction.
type Record struct {
	Event
	Dir Direction
}

// Transcript is one endpoint's ordered record of the binding exchange.
type Transcript struct {
	// Recorder is the role of the endpoint that produced this log.
	Recorder Role
	Records  []Record
}

// NewTranscript builds a transcript from canonical wire events and derives each
// record's direction from the event sender and the recorder role. It validates
// recorder/sender roles and unique, non-zero event IDs and copies payload
// bytes so later caller mutation cannot alias the transcript.
func NewTranscript(recorder Role, events []Event) (*Transcript, error) {
	if !recorder.Valid() {
		return nil, fmt.Errorf("%w: %w", ErrTranscript, ErrInvalidRole)
	}
	t := &Transcript{Recorder: recorder, Records: make([]Record, 0, len(events))}
	seenIDs := make(map[uint64]bool, len(events))
	for i, e := range events {
		if e.ID == 0 {
			return nil, fmt.Errorf("%w: event at position %d has zero ID", ErrTranscript, i)
		}
		if seenIDs[e.ID] {
			return nil, fmt.Errorf("%w: duplicate event ID %d", ErrTranscript, e.ID)
		}
		seenIDs[e.ID] = true
		if !e.Sender.Valid() {
			return nil, fmt.Errorf("%w: event %d has invalid sender role %d",
				ErrTranscript, e.ID, uint8(e.Sender))
		}
		if !e.Kind.valid() {
			return nil, fmt.Errorf("%w: event %d has unknown kind %d",
				ErrTranscript, e.ID, uint8(e.Kind))
		}

		ev := e
		ev.Nonce = cloneBytes(e.Nonce)
		ev.Fragment.Data = cloneBytes(e.Fragment.Data)

		dir := DirRecv
		if e.Sender == recorder {
			dir = DirSent
		}
		t.Records = append(t.Records, Record{Event: ev, Dir: dir})
	}
	return t, nil
}

func (k EventKind) valid() bool {
	return k == KindEpoch || k == KindNonce || k == KindChoice ||
		k == KindFragment || k == KindAck
}

// directionFor returns the direction a record with sender should have in the
// transcript produced by recorder.
func directionFor(recorder, sender Role) Direction {
	if sender == recorder {
		return DirSent
	}
	return DirRecv
}

// eventCanonical encodes the wire-identifying fields of an event for
// cross-transcript payload comparison. Direction is intentionally excluded:
// it is a viewpoint annotation checked separately as a mirror property.
func eventCanonical(e Event) []byte {
	w := &tlvBuf{}
	w.u64(tagEventID, e.ID)
	w.u8(tagSender, byte(e.Sender))
	w.u8(tagKind, byte(e.Kind))
	w.u64(tagGeneration, e.Generation)
	w.raw(tagNonce, e.Nonce)

	cw := &tlvBuf{}
	cw.text(tagKey, e.Choice.Key)
	cw.text(tagValue, e.Choice.Value)
	w.appendTLV(tagChoice, cw.b)

	fw := &tlvBuf{}
	fw.text(tagExtID, e.Fragment.ExtensionID)
	fw.u64(tagExtVersion, uint64(e.Fragment.Version))
	fw.u64(tagFragIndex, uint64(e.Fragment.Index))
	fw.u64(tagFragTotal, uint64(e.Fragment.Total))
	fw.raw(tagExtData, e.Fragment.Data)
	w.appendTLV(tagFragment, fw.b)

	w.text(tagExtID, e.ExtID)
	w.u8(tagAckRole, byte(e.AckRole))
	return w.b
}

// InconsistencyCode classifies the first divergence between two directional
// transcripts.
type InconsistencyCode string

const (
	// IncSameRecorder means both logs claim the same recorder role; they are
	// not opposite directions.
	IncSameRecorder InconsistencyCode = "same-recorder-role"
	// IncMissingEvent means an event present in the left log is absent right.
	IncMissingEvent InconsistencyCode = "missing-event"
	// IncExtraEvent means an event present in the right log is absent left.
	IncExtraEvent InconsistencyCode = "extra-event"
	// IncOrderMismatch means matched events occur in different log order.
	IncOrderMismatch InconsistencyCode = "order-mismatch"
	// IncDirectionMismatch means a record's direction annotation does not
	// mirror across the two endpoints.
	IncDirectionMismatch InconsistencyCode = "direction-mismatch"
	// IncPayloadMismatch means matched events carry different canonical fields.
	IncPayloadMismatch InconsistencyCode = "payload-mismatch"
	// IncMalformedTranscript means a nil or structurally invalid log.
	IncMalformedTranscript InconsistencyCode = "malformed-transcript"
)

// Inconsistency identifies the first (or one) divergent item between two
// transcripts. Position is the zero-based index in the left transcript where
// the divergence is observed; EventID is the wire identifier involved.
type Inconsistency struct {
	Position int
	EventID  uint64
	Code     InconsistencyCode
	Message  string
	Left     *Record
	Right    *Record
}

func (inc *Inconsistency) Error() string {
	if inc == nil {
		return "<nil inconsistency>"
	}
	return fmt.Sprintf("transcript inconsistency at position %d event %d: %s: %s",
		inc.Position, inc.EventID, inc.Code, inc.Message)
}

// FindFirstInconsistency compares two opposite-direction transcripts and
// returns the first divergence in left-log traversal order, or nil when the
// logs reconcile.
func FindFirstInconsistency(left, right *Transcript) *Inconsistency {
	all := FindAllInconsistencies(left, right)
	if len(all) == 0 {
		return nil
	}
	return &all[0]
}

// FindAllInconsistencies returns every divergence detectable by aligning the
// logs on stable event IDs and checking order, direction mirroring, and
// canonical payload equality.
func FindAllInconsistencies(left, right *Transcript) []Inconsistency {
	var out []Inconsistency

	if left == nil || right == nil {
		return []Inconsistency{{
			Position: 0, Code: IncMalformedTranscript,
			Message: "one of the transcripts is nil",
		}}
	}
	if !left.Recorder.Valid() || !right.Recorder.Valid() {
		return []Inconsistency{{
			Position: 0, Code: IncMalformedTranscript,
			Message: fmt.Sprintf("invalid recorder roles: left=%d right=%d",
				uint8(left.Recorder), uint8(right.Recorder)),
		}}
	}
	if left.Recorder == right.Recorder {
		return []Inconsistency{{
			Position: 0, Code: IncSameRecorder,
			Message: fmt.Sprintf("both transcripts are recorded by %s; expected the two opposite endpoint directions",
				left.Recorder),
		}}
	}

	rightPosByID := make(map[uint64]int, len(right.Records))
	for i := range right.Records {
		id := right.Records[i].ID
		if _, exists := rightPosByID[id]; !exists {
			rightPosByID[id] = i
		}
	}
	leftIDs := make(map[uint64]bool, len(left.Records))

	lastRightPos := -1
	for i := range left.Records {
		lr := &left.Records[i]
		leftIDs[lr.ID] = true

		rp, matched := rightPosByID[lr.ID]
		if !matched {
			out = append(out, Inconsistency{
				Position: i, EventID: lr.ID, Code: IncMissingEvent,
				Message: fmt.Sprintf("event %d (%s from %s) is recorded by %s but missing in %s",
					lr.ID, lr.Kind, lr.Sender, left.Recorder, right.Recorder),
				Left: lr,
			})
			continue
		}
		rr := &right.Records[rp]

		if rp < lastRightPos {
			out = append(out, Inconsistency{
				Position: i, EventID: lr.ID, Code: IncOrderMismatch,
				Message: fmt.Sprintf("event %d appears at left position %d but right position %d is out of aligned order",
					lr.ID, i, rp),
				Left: lr, Right: rr,
			})
		}
		if rp > lastRightPos {
			lastRightPos = rp
		}

		leftWant := directionFor(left.Recorder, lr.Sender)
		rightWant := directionFor(right.Recorder, rr.Sender)
		if lr.Dir != leftWant || rr.Dir != rightWant || lr.Dir == rr.Dir {
			out = append(out, Inconsistency{
				Position: i, EventID: lr.ID, Code: IncDirectionMismatch,
				Message: fmt.Sprintf("direction mirror broken for event %d: %s log dir=%s (want %s), %s log dir=%s (want %s)",
					lr.ID, left.Recorder, lr.Dir, leftWant, right.Recorder, rr.Dir, rightWant),
				Left: lr, Right: rr,
			})
		}

		if !bytes.Equal(eventCanonical(lr.Event), eventCanonical(rr.Event)) {
			out = append(out, Inconsistency{
				Position: i, EventID: lr.ID, Code: IncPayloadMismatch,
				Message: fmt.Sprintf("canonical payload of event %d (%s) differs between the two transcripts",
					lr.ID, lr.Kind),
				Left: lr, Right: rr,
			})
		}
	}

	for j := range right.Records {
		rr := &right.Records[j]
		if !leftIDs[rr.ID] {
			out = append(out, Inconsistency{
				Position: len(left.Records) + j, EventID: rr.ID, Code: IncExtraEvent,
				Message: fmt.Sprintf("event %d (%s) is present in %s transcript but absent in %s",
					rr.ID, rr.Kind, right.Recorder, left.Recorder),
				Right: rr,
			})
		}
	}

	return out
}

// RecomputeContext replays one transcript and reconstructs the bound Context.
//
// Replay rules:
//   - KindEpoch sets the generation (repeated epoch markers must agree);
//   - KindNonce fills the named party's nonce (conflicting repeats are errors);
//   - KindChoice appends confirmed selection entries (canonical sorting and
//     duplicate-key rejection happen in NewContext);
//   - KindFragment collects fragments and AssembleFragments reassembles them;
//   - KindAck records per-role acknowledgments; an extension enters the bound
//     context only after BOTH roles have acknowledged it, ordered by the
//     moment the second acknowledgment completes the pair.
//
// Acknowledgments must reference reassembled extensions; fragments for
// extensions that never receive both acks are simply not part of the bound
// context (they remain pending evidence).
func RecomputeContext(t *Transcript) (*Context, error) {
	if t == nil {
		return nil, fmt.Errorf("%w: nil transcript", ErrTranscript)
	}

	generation := uint64(0)
	nonces := make(map[Role][]byte, 2)
	var choices []Choice
	var fragments []Fragment
	acks := make(map[string]map[Role]bool)
	approvedOrder := make([]string, 0)
	finalized := make(map[string]bool)

	for i, r := range t.Records {
		switch r.Kind {
		case KindEpoch:
			if r.Generation == 0 {
				return nil, fmt.Errorf("%w: record position %d has zero generation", ErrTranscript, i)
			}
			if generation != 0 && generation != r.Generation {
				return nil, fmt.Errorf("%w: position %d conflicts with epoch generation %d (got %d)",
					ErrTranscript, i, generation, r.Generation)
			}
			generation = r.Generation

		case KindNonce:
			if !r.Sender.Valid() {
				return nil, fmt.Errorf("%w: position %d has invalid nonce sender", ErrTranscript, i)
			}
			if len(r.Nonce) == 0 {
				return nil, fmt.Errorf("%w: position %d has empty nonce", ErrTranscript, i)
			}
			if prev, ok := nonces[r.Sender]; ok && !bytes.Equal(prev, r.Nonce) {
				return nil, fmt.Errorf("%w: position %d has conflicting nonce for %s",
					ErrTranscript, i, r.Sender)
			}
			nonces[r.Sender] = cloneBytes(r.Nonce)

		case KindChoice:
			if r.Choice.Key == "" {
				return nil, fmt.Errorf("%w: position %d has empty choice key", ErrTranscript, i)
			}
			choices = append(choices, r.Choice)

		case KindFragment:
			fragments = append(fragments, r.Fragment)

		case KindAck:
			if r.ExtID == "" {
				return nil, fmt.Errorf("%w: position %d ack has empty extension id", ErrTranscript, i)
			}
			if !r.AckRole.Valid() {
				return nil, fmt.Errorf("%w: position %d ack has invalid role", ErrTranscript, i)
			}
			if r.AckRole != r.Sender {
				return nil, fmt.Errorf("%w: position %d ack sender %s does not match ack role %s",
					ErrTranscript, i, r.Sender, r.AckRole)
			}
			if acks[r.ExtID] == nil {
				acks[r.ExtID] = make(map[Role]bool)
			}
			if !acks[r.ExtID][r.AckRole] {
				acks[r.ExtID][r.AckRole] = true
				if acks[r.ExtID][RoleInitiator] && acks[r.ExtID][RoleResponder] && !finalized[r.ExtID] {
					finalized[r.ExtID] = true
					approvedOrder = append(approvedOrder, r.ExtID)
				}
			}

		default:
			return nil, fmt.Errorf("%w: position %d has unknown event kind %d",
				ErrTranscript, i, uint8(r.Kind))
		}
	}

	if generation == 0 {
		return nil, fmt.Errorf("%w: transcript contains no epoch marker", ErrTranscript)
	}
	initNonce, okInit := nonces[RoleInitiator]
	respNonce, okResp := nonces[RoleResponder]
	if !okInit || !okResp {
		return nil, fmt.Errorf("%w: transcript must carry both party nonces", ErrTranscript)
	}

	assembled, err := AssembleFragments(fragments)
	if err != nil {
		return nil, fmt.Errorf("%w: %v", ErrTranscript, err)
	}
	byID := make(map[string]Extension, len(assembled))
	for _, ex := range assembled {
		byID[ex.ID] = ex
	}
	for id := range acks {
		if _, ok := byID[id]; !ok {
			return nil, fmt.Errorf("%w: ack references extension %q with no reassembled fragments",
				ErrTranscript, id)
		}
	}

	extensions := make([]Extension, 0, len(approvedOrder))
	for _, id := range approvedOrder {
		extensions = append(extensions, byID[id])
	}

	return NewContext(
		generation,
		[]Party{
			{Role: RoleInitiator, Nonce: initNonce},
			{Role: RoleResponder, Nonce: respNonce},
		},
		Selection{Choices: choices},
		extensions,
	)
}

// PairReport is the result of reconciling the two opposite-direction logs.
type PairReport struct {
	// First is the first record-level inconsistency, or nil when the logs
	// reconcile.
	First *Inconsistency
	// ContextA / ContextB are the contexts recomputed from each log (may be
	// nil when replay fails).
	ContextA *Context
	ContextB *Context
	// BindingA / BindingB are the recomputed digests.
	BindingA Digest
	BindingB Digest
	// RecomputeErrA / RecomputeErrB are replay errors per log.
	RecomputeErrA error
	RecomputeErrB error
	// BindingEqual is true when both logs replay without error to the same
	// digest.
	BindingEqual bool
}

// VerifyTranscriptPair reconciles the two directional transcripts, replays
// each into a binding context, and reports whether they recompute the same
// binding value. The returned report is never nil; inspect its fields.
func VerifyTranscriptPair(left, right *Transcript) *PairReport {
	rep := &PairReport{First: FindFirstInconsistency(left, right)}

	ca, errA := RecomputeContext(left)
	cb, errB := RecomputeContext(right)
	rep.ContextA = ca
	rep.ContextB = cb
	rep.RecomputeErrA = errA
	rep.RecomputeErrB = errB

	if errA == nil {
		rep.BindingA, _ = Bind(ca)
	}
	if errB == nil {
		rep.BindingB, _ = Bind(cb)
	}
	rep.BindingEqual = errA == nil && errB == nil && rep.BindingA == rep.BindingB
	return rep
}

// ContextDifference describes the first structural difference between two
// normalized binding contexts.
type ContextDifference struct {
	// Path is a stable field path such as "generation" or
	// "extensions[1].data".
	Path string
	// Detail describes the mismatch in human-readable form.
	Detail string
}

func (d *ContextDifference) Error() string {
	if d == nil {
		return ""
	}
	return fmt.Sprintf("context mismatch at %s: %s", d.Path, d.Detail)
}

// FirstContextDifference compares two contexts field by field in canonical
// order and returns the first difference, or nil when they are equal.
func FirstContextDifference(a, b *Context) *ContextDifference {
	if a == nil || b == nil {
		if a == b {
			return nil
		}
		return &ContextDifference{Path: "$", Detail: "one context is nil"}
	}
	if a.Generation != b.Generation {
		return &ContextDifference{Path: "generation",
			Detail: fmt.Sprintf("left=%d right=%d", a.Generation, b.Generation)}
	}

	ap := sortedParties(a.Parties)
	bp := sortedParties(b.Parties)
	for i := 0; i < 2; i++ {
		pa, pb := ap[i], bp[i]
		if pa.Role != pb.Role {
			return &ContextDifference{Path: fmt.Sprintf("parties[%d].role", i),
				Detail: fmt.Sprintf("left=%s right=%s", pa.Role, pb.Role)}
		}
		if !bytes.Equal(pa.Nonce, pb.Nonce) {
			return &ContextDifference{Path: fmt.Sprintf("parties[%s].nonce", pa.Role),
				Detail: "nonce bytes differ"}
		}
	}

	ac := sortedChoices(a.Selection.Choices)
	bc := sortedChoices(b.Selection.Choices)
	if len(ac) != len(bc) {
		return &ContextDifference{Path: "selection.choices",
			Detail: fmt.Sprintf("count left=%d right=%d", len(ac), len(bc))}
	}
	for i := range ac {
		if ac[i].Key != bc[i].Key {
			return &ContextDifference{Path: fmt.Sprintf("selection.choices[%d].key", i),
				Detail: fmt.Sprintf("left=%q right=%q", ac[i].Key, bc[i].Key)}
		}
		if ac[i].Value != bc[i].Value {
			return &ContextDifference{Path: fmt.Sprintf("selection.choices[%d].value", i),
				Detail: fmt.Sprintf("key=%q left=%q right=%q", ac[i].Key, ac[i].Value, bc[i].Value)}
		}
	}

	if len(a.Extensions) != len(b.Extensions) {
		return &ContextDifference{Path: "extensions",
			Detail: fmt.Sprintf("count left=%d right=%d", len(a.Extensions), len(b.Extensions))}
	}
	for i := range a.Extensions {
		ea, eb := a.Extensions[i], b.Extensions[i]
		if ea.ID != eb.ID {
			return &ContextDifference{Path: fmt.Sprintf("extensions[%d].id", i),
				Detail: fmt.Sprintf("left=%q right=%q", ea.ID, eb.ID)}
		}
		if ea.Version != eb.Version {
			return &ContextDifference{
				Path:   fmt.Sprintf("extensions[%d].version", i),
				Detail: fmt.Sprintf("extension %q left=%d right=%d", ea.ID, ea.Version, eb.Version),
			}
		}
		if !bytes.Equal(ea.Data, eb.Data) {
			return &ContextDifference{Path: fmt.Sprintf("extensions[%d].data", i),
				Detail: fmt.Sprintf("extension %q payload bytes differ (len %d vs %d)",
					ea.ID, len(ea.Data), len(eb.Data))}
		}
	}
	return nil
}

func sortedParties(ps []Party) []Party {
	out := make([]Party, len(ps))
	copy(out, ps)
	sort.Slice(out, func(i, j int) bool { return out[i].Role < out[j].Role })
	return out
}

func sortedChoices(cs []Choice) []Choice {
	out := make([]Choice, len(cs))
	copy(out, cs)
	sort.Slice(out, func(i, j int) bool { return out[i].Key < out[j].Key })
	return out
}

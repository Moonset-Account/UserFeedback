package auditexport

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"sort"
	"time"
)

// Object is an ordered JSON object. The ordinary Go representation of a nested
// JSON object is map[string]any; maps are accepted too and their keys are
// emitted in lexicographic order for deterministic output. Use Object when the
// original field order must be preserved in the public payload.
type Object struct {
	Fields []ObjectField
}

// ObjectField is one ordered object member.
type ObjectField struct {
	Name  string
	Value any
}

// Get returns the first field with the given name.
func (o Object) Get(name string) (any, bool) {
	for _, f := range o.Fields {
		if f.Name == name {
			return f.Value, true
		}
	}
	return nil, false
}

// SourceMap is the internal field provenance record produced by every export.
// It must be kept separate from the public JSON payload: it contains original
// indices that would reveal the pre-projection array shape.
type SourceMap struct {
	CaseID   string         `json:"caseId"`
	EventID  string         `json:"eventId,omitempty"`
	Mappings []FieldMapping `json:"mappings"`
}

// FieldMapping links one public (renumbered) field path to its original source
// path and to the grant that made it visible.
type FieldMapping struct {
	PublicPath string `json:"publicPath"`
	SourcePath string `json:"sourcePath"`
	RuleID     string `json:"ruleId,omitempty"`
	ReceiptID  string `json:"receiptId,omitempty"`
}

// SourceOf returns the original source path for a public path.
func (m *SourceMap) SourceOf(publicPath string) (string, bool) {
	if m == nil {
		return "", false
	}
	for i := range m.Mappings {
		if m.Mappings[i].PublicPath == publicPath {
			return m.Mappings[i].SourcePath, true
		}
	}
	return "", false
}

// MappingsForReceipt returns all fields authorized by the given receipt. It is
// the lookup used to inspect what a revocation would remove.
func (m *SourceMap) MappingsForReceipt(receiptID string) []FieldMapping {
	if m == nil {
		return nil
	}
	var out []FieldMapping
	for _, mp := range m.Mappings {
		if mp.ReceiptID == receiptID {
			out = append(out, mp)
		}
	}
	return out
}

// MappingsForRule returns all fields authorized by the given rule id.
func (m *SourceMap) MappingsForRule(ruleID string) []FieldMapping {
	if m == nil {
		return nil
	}
	var out []FieldMapping
	for _, mp := range m.Mappings {
		if mp.RuleID == ruleID {
			out = append(out, mp)
		}
	}
	return out
}

// JSON serializes the source map as indented JSON (for internal audit storage).
func (m *SourceMap) JSON() ([]byte, error) {
	return json.MarshalIndent(m, "", "  ")
}

// Request is the self-contained input to Export: one nested event object, the
// path-rule catalog, the ranged receipts for the case, optional revocations,
// and the event occurrence time used for window checks.
type Request struct {
	CaseID      string
	EventID     string
	Data        any
	Rules       []Rule
	Receipts    []Receipt
	Revocations []Revocation
	OccurredAt  time.Time
}

// Result is one export's public payload plus its internal source map.
type Result struct {
	CaseID     string
	EventID    string
	PublicJSON []byte
	SourceMap  *SourceMap
}

// WritePublic streams the compact public JSON to w.
func (r *Result) WritePublic(w io.Writer) error {
	if r == nil {
		return errors.New("auditexport: nil result")
	}
	_, err := w.Write(r.PublicJSON)
	return err
}

// Export validates the policy, evaluates the receipts against CaseID and
// OccurredAt, projects Data into the minimal authorized public JSON and builds
// the field source map. It is the stateless one-shot entry point matching the
// library's input contract.
func Export(ctx context.Context, req Request) (*Result, error) {
	if req.CaseID == "" {
		return nil, ErrEmptyCaseID
	}
	policy, err := NewPolicy(req.Rules, req.Receipts, req.Revocations)
	if err != nil {
		return nil, err
	}
	var buf bytes.Buffer
	sm, err := Project(ctx, &buf, ProjectInput{
		CaseID:  req.CaseID,
		EventID: req.EventID,
		Data:    req.Data,
		At:      req.OccurredAt,
		Policy:  policy,
	})
	if err != nil {
		return nil, err
	}
	return &Result{
		CaseID:     req.CaseID,
		EventID:    req.EventID,
		PublicJSON: buf.Bytes(),
		SourceMap:  sm,
	}, nil
}

// ProjectInput is the lower-level streaming projection input.
type ProjectInput struct {
	CaseID  string
	EventID string
	Data    any
	At      time.Time
	Policy  *Policy
}

// Project runs the streaming projection and writes compact public JSON to w.
// Authorization is evaluated once against original paths; array indices in the
// output are renumbered while writing and are never matched again. The
// returned SourceMap is generated during the same walk.
func Project(ctx context.Context, w io.Writer, in ProjectInput) (*SourceMap, error) {
	if w == nil {
		return nil, ErrNilWriter
	}
	if in.Policy == nil {
		return nil, ErrNilPolicy
	}
	if in.CaseID == "" {
		return nil, ErrEmptyCaseID
	}
	if ctx == nil {
		ctx = context.Background()
	}

	grants := in.Policy.ActiveGrants(in.CaseID, in.At)
	sm := &SourceMap{CaseID: in.CaseID, EventID: in.EventID, Mappings: []FieldMapping{}}
	p := &projector{ctx: ctx, w: w, grants: grants, sm: sm}

	root := Path{}
	if !p.hasContent(in.Data, root) {
		p.writeEmptyRoot(in.Data)
	} else {
		p.emit(in.Data, root, root)
	}
	if p.err != nil {
		return nil, p.err
	}
	return sm, nil
}

// DecodeJSON decodes one JSON value from r with json.Number for numbers, so
// large or fixed-decimal numeric literals are preserved when re-emitted.
func DecodeJSON(r io.Reader) (any, error) {
	dec := json.NewDecoder(r)
	dec.UseNumber()
	var v any
	if err := dec.Decode(&v); err != nil {
		return nil, err
	}
	return v, nil
}

// projector performs the two walks:
//
//  1. hasContent decides, using ORIGINAL paths only, whether a subtree
//     contains any authorized node. It drives minimal reconstruction.
//  2. emit writes JSON directly to the writer. Kept arrays are compacted and
//     assigned fresh public indices; public paths are recorded in the source
//     map but never used for matching.
type projector struct {
	ctx    context.Context
	w      io.Writer
	grants []Grant
	sm     *SourceMap
	err    error
}

func (p *projector) fail(err error) {
	if p.err == nil && err != nil {
		p.err = err
	}
}

func (p *projector) write(b []byte) {
	if p.err != nil {
		return
	}
	if _, err := p.w.Write(b); err != nil {
		p.err = err
	}
}

func (p *projector) writeRaw(s string) { p.write([]byte(s)) }

func (p *projector) writeByte(b byte) { p.write([]byte{b}) }

func (p *projector) writeString(s string) {
	b, err := json.Marshal(s)
	if err != nil {
		p.fail(err)
		return
	}
	p.write(b)
}

func (p *projector) writeScalar(v any) {
	b, err := json.Marshal(v)
	if err != nil {
		p.fail(err)
		return
	}
	p.write(b)
}

func (p *projector) contextFailed() bool {
	if err := p.ctx.Err(); err != nil {
		p.fail(err)
		return true
	}
	return p.err != nil
}

// hasContent reports whether v contributes any exportable field. Every match
// here is against the original path orig.
func (p *projector) hasContent(v any, orig Path) bool {
	if p.err != nil || p.contextFailed() {
		return false
	}
	if len(grantMatches(p.grants, orig)) > 0 {
		// The node itself is authorized: its whole subtree is reconstructed.
		return true
	}
	switch x := v.(type) {
	case Object:
		for _, f := range x.Fields {
			if p.hasContent(f.Value, With(orig, Field(f.Name))) {
				return true
			}
		}
	case *Object:
		if x == nil {
			return false
		}
		for _, f := range x.Fields {
			if p.hasContent(f.Value, With(orig, Field(f.Name))) {
				return true
			}
		}
	case map[string]any:
		for _, key := range sortedMapKeys(x) {
			if p.hasContent(x[key], With(orig, Field(key))) {
				return true
			}
		}
	case []any:
		for i, el := range x {
			if p.hasContent(el, With(orig, Index(i))) {
				return true
			}
		}
	}
	return false
}

// emit writes the already-known-to-be-nonempty node. orig is the source path;
// pub is the path in the renumbered public output (used for the source map).
func (p *projector) emit(v any, orig, pub Path) {
	if p.err != nil || p.contextFailed() {
		return
	}
	// A match on this exact original path authorizes the node wholesale.
	if matched := grantMatches(p.grants, orig); len(matched) > 0 {
		p.writeWhole(v, orig, pub, matched[0])
		return
	}

	switch x := v.(type) {
	case Object:
		p.writeByte('{')
		first := true
		for _, f := range x.Fields {
			childOrig := With(orig, Field(f.Name))
			if !p.hasContent(f.Value, childOrig) {
				continue
			}
			if !first {
				p.writeByte(',')
			}
			first = false
			p.writeString(f.Name)
			p.writeByte(':')
			p.emit(f.Value, childOrig, With(pub, Field(f.Name)))
		}
		p.writeByte('}')
	case *Object:
		if x == nil {
			p.writeRaw("null")
			return
		}
		p.writeByte('{')
		first := true
		for _, f := range x.Fields {
			childOrig := With(orig, Field(f.Name))
			if !p.hasContent(f.Value, childOrig) {
				continue
			}
			if !first {
				p.writeByte(',')
			}
			first = false
			p.writeString(f.Name)
			p.writeByte(':')
			p.emit(f.Value, childOrig, With(pub, Field(f.Name)))
		}
		p.writeByte('}')
	case map[string]any:
		p.writeByte('{')
		first := true
		for _, key := range sortedMapKeys(x) {
			childOrig := With(orig, Field(key))
			if !p.hasContent(x[key], childOrig) {
				continue
			}
			if !first {
				p.writeByte(',')
			}
			first = false
			p.writeString(key)
			p.writeByte(':')
			p.emit(x[key], childOrig, With(pub, Field(key)))
		}
		p.writeByte('}')
	case []any:
		p.writeByte('[')
		publicIndex := 0
		first := true
		for originalIndex, el := range x {
			childOrig := With(orig, Index(originalIndex))
			if !p.hasContent(el, childOrig) {
				// Dropped elements leave no slot: no null placeholder and no
				// gap, so the public length equals the kept-element count.
				continue
			}
			if !first {
				p.writeByte(',')
			}
			first = false
			p.emit(el, childOrig, With(pub, Index(publicIndex)))
			publicIndex++
		}
		p.writeByte(']')
	default:
		// Defensive fallback: a reachable scalar must have matched at the top
		// of emit; write it rather than dropping the stream.
		p.writeScalar(v)
	}
}

// writeWhole emits a fully authorized subtree verbatim (same member order and
// same indices, because nothing inside it is filtered) and records a source
// mapping for every scalar leaf, attributing the determining grant.
func (p *projector) writeWhole(v any, orig, pub Path, g Grant) {
	if p.err != nil {
		return
	}
	switch x := v.(type) {
	case Object:
		p.writeByte('{')
		for i, f := range x.Fields {
			if i > 0 {
				p.writeByte(',')
			}
			p.writeString(f.Name)
			p.writeByte(':')
			p.writeWhole(f.Value, With(orig, Field(f.Name)), With(pub, Field(f.Name)), g)
		}
		p.writeByte('}')
	case *Object:
		if x == nil {
			p.writeRaw("null")
			p.addMapping(pub, orig, g)
			return
		}
		p.writeByte('{')
		for i, f := range x.Fields {
			if i > 0 {
				p.writeByte(',')
			}
			p.writeString(f.Name)
			p.writeByte(':')
			p.writeWhole(f.Value, With(orig, Field(f.Name)), With(pub, Field(f.Name)), g)
		}
		p.writeByte('}')
	case map[string]any:
		keys := sortedMapKeys(x)
		p.writeByte('{')
		for i, key := range keys {
			if i > 0 {
				p.writeByte(',')
			}
			p.writeString(key)
			p.writeByte(':')
			p.writeWhole(x[key], With(orig, Field(key)), With(pub, Field(key)), g)
		}
		p.writeByte('}')
	case []any:
		p.writeByte('[')
		for i, el := range x {
			if i > 0 {
				p.writeByte(',')
			}
			p.writeWhole(el, With(orig, Index(i)), With(pub, Index(i)), g)
		}
		p.writeByte(']')
	case nil:
		p.writeRaw("null")
		p.addMapping(pub, orig, g)
	default:
		p.writeScalar(v)
		p.addMapping(pub, orig, g)
	}
}

func (p *projector) addMapping(pub, orig Path, g Grant) {
	p.sm.Mappings = append(p.sm.Mappings, FieldMapping{
		PublicPath: pub.String(),
		SourcePath: orig.String(),
		RuleID:     g.RuleID,
		ReceiptID:  g.ReceiptID,
	})
}

func (p *projector) writeEmptyRoot(v any) {
	switch v.(type) {
	case Object, *Object, map[string]any:
		p.writeRaw("{}")
	case []any:
		p.writeRaw("[]")
	default:
		p.writeRaw("null")
	}
}

func sortedMapKeys(m map[string]any) []string {
	keys := make([]string, 0, len(m))
	for k := range m {
		keys = append(keys, k)
	}
	sort.Strings(keys)
	return keys
}

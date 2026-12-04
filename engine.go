package windowintegral

import (
	"errors"
	"fmt"
	"sync"
)

// Sentinel errors returned by Engine mutation methods.
var (
	// ErrSampleExists is returned by InsertSample when the key is already
	// present (use CorrectSample to revise an existing point).
	ErrSampleExists = errors.New("windowintegral: sample key already exists")
	// ErrSampleNotFound is returned by CorrectSample / SetVersion when the
	// key is unknown.
	ErrSampleNotFound = errors.New("windowintegral: sample key not found")
)

// ChangeKind describes what caused an Emission.
type ChangeKind int

const (
	// ChangeNone is used for snapshots without a mutation.
	ChangeNone ChangeKind = iota
	// ChangeInsert is a delayed point insertion.
	ChangeInsert
	// ChangeRemove is a point or fragment removal.
	ChangeRemove
	// ChangeCorrect is a full point correction (value and/or version).
	ChangeCorrect
	// ChangeVersion is a version-only correction.
	ChangeVersion
	// ChangeFragment is a fragment add or replace.
	ChangeFragment
	// ChangeGap is a gap add/remove.
	ChangeGap
)

// String returns the stable name of the change kind.
func (k ChangeKind) String() string {
	switch k {
	case ChangeInsert:
		return "insert"
	case ChangeRemove:
		return "remove"
	case ChangeCorrect:
		return "correct"
	case ChangeVersion:
		return "version"
	case ChangeFragment:
		return "fragment"
	case ChangeGap:
		return "gap"
	default:
		return "none"
	}
}

// Listener receives every mutation emission. Listeners are invoked
// synchronously after the engine lock is released; an emission's Results and
// Summary are fresh values owned by that emission.
type Listener func(Emission)

// Emission is the re-issued state after a mutation: the revision, the
// affected window indices (those whose Result changed versus the previous
// emission), the full ordered window results and the aggregate summary.
type Emission struct {
	Revision int64
	Kind     ChangeKind
	// Key identifies the mutated entity (sample key or fragment ID).
	Key string
	// Changed are indices into the Engine's window plan whose Result changed.
	Changed []int
	Results []Result
	Summary Summary
}

// Engine is the composable reactive window operator. It holds a window plan
// and the current canonical inputs (standalone samples, gaps and fragments),
// recomputes every window after each mutation, diffs against the previous
// results and re-emits the affected windows together with the summary.
//
// An Engine is safe for concurrent use.
type Engine struct {
	mu sync.Mutex

	windows []Window

	samples map[string]Sample
	gaps    map[string]Gap

	// fragmentSampleKeys / fragmentGapKeys support ReplaceFragment and
	// RemoveFragment bookkeeping.
	fragmentSampleKeys map[string][]string
	fragmentGapKeys    map[string][]string

	listeners []subscription
	nextSubID uint64

	revision    int64
	last        []Result
	lastSummary Summary
}

type subscription struct {
	id uint64
	fn Listener
}

// NewEngine creates an engine for the given window plan. The initial results
// (all empty, zero area) are computed immediately.
func NewEngine(windows []Window) *Engine {
	ws := append([]Window(nil), windows...)
	e := &Engine{
		windows:            ws,
		samples:            make(map[string]Sample),
		gaps:               make(map[string]Gap),
		fragmentSampleKeys: make(map[string][]string),
		fragmentGapKeys:    make(map[string][]string),
	}
	e.last = e.computeLocked()
	e.lastSummary = Aggregate(e.last)
	return e
}

// Subscribe registers a listener for mutation emissions and returns an
// unsubscribe function that removes exactly this subscription.
func (e *Engine) Subscribe(l Listener) (unsubscribe func()) {
	e.mu.Lock()
	e.nextSubID++
	id := e.nextSubID
	e.listeners = append(e.listeners, subscription{id: id, fn: l})
	e.mu.Unlock()
	return func() {
		e.mu.Lock()
		defer e.mu.Unlock()
		kept := e.listeners[:0]
		for _, sub := range e.listeners {
			if sub.id != id {
				kept = append(kept, sub)
			}
		}
		e.listeners = kept
	}
}

// Windows returns a copy of the configured window plan.
func (e *Engine) Windows() []Window {
	e.mu.Lock()
	defer e.mu.Unlock()
	return append([]Window(nil), e.windows...)
}

// Results returns a copy of the latest window results in plan order.
func (e *Engine) Results() []Result {
	e.mu.Lock()
	defer e.mu.Unlock()
	return append([]Result(nil), e.last...)
}

// Summary returns the latest aggregate summary.
func (e *Engine) Summary() Summary {
	e.mu.Lock()
	defer e.mu.Unlock()
	return e.lastSummary
}

// Curve builds the current canonical curve from all samples and gaps.
func (e *Engine) Curve() *Curve {
	e.mu.Lock()
	defer e.mu.Unlock()
	return e.curveLocked()
}

// Snapshot returns the current results and summary as an emission without
// incrementing the revision or notifying listeners.
func (e *Engine) Snapshot() Emission {
	e.mu.Lock()
	defer e.mu.Unlock()
	return Emission{
		Revision: e.revision,
		Kind:     ChangeNone,
		Results:  append([]Result(nil), e.last...),
		Summary:  e.lastSummary,
	}
}

// InsertSample adds a delayed point. Its key is s.Key when non-empty,
// otherwise "t:<Time>". It fails with ErrSampleExists if that key is present;
// use CorrectSample to revise an existing point.
func (e *Engine) InsertSample(s Sample) (Emission, error) {
	key := SampleKey(s)
	e.mu.Lock()
	if _, ok := e.samples[key]; ok {
		e.mu.Unlock()
		return Emission{}, ErrSampleExists
	}
	s.Key = key
	e.samples[key] = s
	em := e.commitLocked(ChangeInsert, key)
	listeners := e.snapshotListenersLocked()
	e.mu.Unlock()
	e.notify(listeners, em)
	return em, nil
}

// RemoveSample withdraws the point with the given key. It returns the
// emission and false when no such key exists.
func (e *Engine) RemoveSample(key string) (Emission, bool) {
	e.mu.Lock()
	if _, ok := e.samples[key]; !ok {
		e.mu.Unlock()
		return Emission{}, false
	}
	delete(e.samples, key)
	em := e.commitLocked(ChangeRemove, key)
	listeners := e.snapshotListenersLocked()
	e.mu.Unlock()
	e.notify(listeners, em)
	return em, true
}

// CorrectSample replaces an existing point with a corrected version (new
// value and/or Version). The key is resolved the same way as InsertSample.
func (e *Engine) CorrectSample(s Sample) (Emission, error) {
	key := SampleKey(s)
	e.mu.Lock()
	if _, ok := e.samples[key]; !ok {
		e.mu.Unlock()
		return Emission{}, ErrSampleNotFound
	}
	s.Key = key
	e.samples[key] = s
	em := e.commitLocked(ChangeCorrect, key)
	listeners := e.snapshotListenersLocked()
	e.mu.Unlock()
	e.notify(listeners, em)
	return em, nil
}

// SetVersion corrects only the version tag of an existing point. Because
// duplicate timestamps resolve by highest version, this can change the
// canonical boundary point and hence affected windows.
func (e *Engine) SetVersion(key string, version int64) (Emission, error) {
	e.mu.Lock()
	s, ok := e.samples[key]
	if !ok {
		e.mu.Unlock()
		return Emission{}, ErrSampleNotFound
	}
	s.Version = version
	e.samples[key] = s
	em := e.commitLocked(ChangeVersion, key)
	listeners := e.snapshotListenersLocked()
	e.mu.Unlock()
	e.notify(listeners, em)
	return em, nil
}

// AddGap adds (or replaces) an explicit gap under the generated key
// "gap:<Start>:<End>" and returns the key and emission.
func (e *Engine) AddGap(g Gap) (string, Emission) {
	key := fmt.Sprintf("gap:%d:%d", g.Start, g.End)
	e.mu.Lock()
	e.gaps[key] = g
	em := e.commitLocked(ChangeGap, key)
	listeners := e.snapshotListenersLocked()
	e.mu.Unlock()
	e.notify(listeners, em)
	return key, em
}

// RemoveGap removes a gap by key.
func (e *Engine) RemoveGap(key string) (Emission, bool) {
	e.mu.Lock()
	if _, ok := e.gaps[key]; !ok {
		e.mu.Unlock()
		return Emission{}, false
	}
	delete(e.gaps, key)
	em := e.commitLocked(ChangeGap, key)
	listeners := e.snapshotListenersLocked()
	e.mu.Unlock()
	e.notify(listeners, em)
	return em, true
}

// AddFragment ingests a shard. Samples are stored under composite keys
// "<FragmentID>/<sample key>", gaps under "<FragmentID>/gap/<i>". Adding a
// fragment with an ID already present replaces all of its previously stored
// samples and gaps.
func (e *Engine) AddFragment(f Fragment) Emission {
	e.mu.Lock()
	// Replace any previous contribution of this fragment.
	if oldKeys := e.fragmentSampleKeys[f.ID]; len(oldKeys) > 0 {
		for _, k := range oldKeys {
			delete(e.samples, k)
		}
	}
	if oldGapKeys := e.fragmentGapKeys[f.ID]; len(oldGapKeys) > 0 {
		for _, k := range oldGapKeys {
			delete(e.gaps, k)
		}
	}

	keys := make([]string, 0, len(f.Samples))
	for _, s := range f.Samples {
		k := f.ID + "/" + SampleKey(s)
		s.Key = k
		e.samples[k] = s
		keys = append(keys, k)
	}
	e.fragmentSampleKeys[f.ID] = keys

	gkeys := make([]string, 0, len(f.Gaps))
	for i, g := range f.Gaps {
		k := fmt.Sprintf("%s/gap/%d", f.ID, i)
		e.gaps[k] = g
		gkeys = append(gkeys, k)
	}
	e.fragmentGapKeys[f.ID] = gkeys

	em := e.commitLocked(ChangeFragment, f.ID)
	listeners := e.snapshotListenersLocked()
	e.mu.Unlock()
	e.notify(listeners, em)
	return em
}

// RemoveFragment withdraws every sample and gap contributed by the fragment
// with the given ID. It returns false if the fragment is unknown.
func (e *Engine) RemoveFragment(id string) (Emission, bool) {
	e.mu.Lock()
	keys, ok := e.fragmentSampleKeys[id]
	gkeys, gok := e.fragmentGapKeys[id]
	if !ok && !gok {
		e.mu.Unlock()
		return Emission{}, false
	}
	for _, k := range keys {
		delete(e.samples, k)
	}
	for _, k := range gkeys {
		delete(e.gaps, k)
	}
	delete(e.fragmentSampleKeys, id)
	delete(e.fragmentGapKeys, id)
	em := e.commitLocked(ChangeRemove, "fragment:"+id)
	listeners := e.snapshotListenersLocked()
	e.mu.Unlock()
	e.notify(listeners, em)
	return em, true
}

// ---- internals (caller holds e.mu) ----

func (e *Engine) curveLocked() *Curve {
	samples := make([]Sample, 0, len(e.samples))
	for _, s := range e.samples {
		samples = append(samples, s)
	}
	gaps := make([]Gap, 0, len(e.gaps))
	for _, g := range e.gaps {
		gaps = append(gaps, g)
	}
	return NewCurve(samples, gaps)
}

func (e *Engine) computeLocked() []Result {
	c := e.curveLocked()
	rs := make([]Result, len(e.windows))
	for i, w := range e.windows {
		rs[i] = c.Window(w)
	}
	return rs
}

// commitLocked recomputes, diffs against the previous results and updates
// the stored state. The returned Emission shares the fresh result slice.
func (e *Engine) commitLocked(kind ChangeKind, key string) Emission {
	e.revision++
	rs := e.computeLocked()
	changed := make([]int, 0)
	for i := range rs {
		if !rs[i].Equal(e.last[i]) {
			changed = append(changed, i)
		}
	}
	summary := Aggregate(rs)
	e.last = rs
	e.lastSummary = summary
	return Emission{
		Revision: e.revision,
		Kind:     kind,
		Key:      key,
		Changed:  changed,
		Results:  rs,
		Summary:  summary,
	}
}

func (e *Engine) snapshotListenersLocked() []Listener {
	if len(e.listeners) == 0 {
		return nil
	}
	out := make([]Listener, len(e.listeners))
	for i, sub := range e.listeners {
		out[i] = sub.fn
	}
	return out
}

func (e *Engine) notify(listeners []Listener, em Emission) {
	for _, l := range listeners {
		l(em)
	}
}

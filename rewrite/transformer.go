package rewrite

// Decision is one finalized, irreversible processing decision at the first
// unconsumed position of the message.
//
// A decision is emitted by Transformer.Feed only once it is guaranteed not to
// change for any possible future suffix: neither the winning rule, the
// emitted bytes, nor the number of consumed input bytes can change.
type Decision struct {
	// Output is the bytes contributed downstream by this decision: the fixed
	// replacement of the winning rule, or the single copied input byte when
	// no rule matched. It is always an independent copy.
	Output []byte
	// InputStart is the zero-based offset of the first consumed input byte
	// in the whole message.
	InputStart int64
	// InputLength is the number of input bytes consumed by this decision.
	// It is always >= 1 because every rule consumes at least one byte and a
	// miss copies exactly one byte.
	InputLength int
	// RuleIndex is the winning rule's registration index, or -1 when the
	// decision is a plain byte copy.
	RuleIndex int
	// RuleName is the winning rule's Name; empty for plain copies.
	RuleName string
	// Replaced reports whether a registered rule won.
	Replaced bool
}

// FrameResult collects the decisions finalized while processing one frame
// (or the final frame delivered by Finish). Output is the concatenation of
// Decision.Output in emission order.
type FrameResult struct {
	Output    []byte
	Decisions []Decision
}

// compiledRule is a Rule plus precomputed reachability information used by
// the streaming stability test.
type compiledRule struct {
	rule Rule
	// reachesAccept[q] is true iff an accepting state is reachable from q
	// through zero or more defined transitions (q itself accepting counts).
	reachesAccept []bool
	// canExtend[q] is true iff some non-empty path of defined transitions
	// starting at q reaches an accepting state.
	canExtend []bool
}

// Transformer is a stateful streaming byte rewriter.
//
// It is driven frame by frame with Feed and terminated with Finish. It keeps
// the not-yet-decided suffix in an internal pending buffer, so frames may be
// cut at arbitrary byte boundaries without losing cross-frame matches.
//
// A Transformer is not safe for concurrent use.
type Transformer struct {
	matchers []compiledRule
	// pending holds arrived but not yet consumed bytes. Its first byte is the
	// first unconsumed position.
	pending []byte
	// consumed is the total number of input bytes accounted for by finalized
	// decisions; it equals the InputStart of the next decision.
	consumed int64
	ended    bool
}

// NewTransformer builds a streaming transformer for the rules currently in
// reg (in registration order). A nil registry gives a copy-all transformer.
// The registry is not retained; later mutations do not affect the transformer.
func NewTransformer(reg *Registry) *Transformer {
	t := &Transformer{}
	if reg != nil {
		for _, rule := range reg.rules {
			t.matchers = append(t.matchers, compileRule(rule))
		}
	}
	return t
}

// NewTransformerFromRules is a convenience constructor that registers the
// given rules in argument order and returns the transformer.
func NewTransformerFromRules(rules ...Rule) (*Transformer, error) {
	reg := NewRegistry()
	for _, rule := range rules {
		if _, err := reg.Register(rule); err != nil {
			return nil, err
		}
	}
	return NewTransformer(reg), nil
}

func compileRule(rule Rule) compiledRule {
	a := rule.Auto
	n := len(a.Trans)

	// Reverse transition graph for reachability from accepting states.
	rev := make([][]int, n)
	for q := 0; q < n; q++ {
		for b := 0; b < AlphabetSize; b++ {
			if to := a.Trans[q][b]; to >= 0 {
				rev[to] = append(rev[to], q)
			}
		}
	}

	reaches := make([]bool, n)
	queue := make([]int, 0, n)
	for q, accept := range a.Accept {
		if accept {
			reaches[q] = true
			queue = append(queue, q)
		}
	}
	for head := 0; head < len(queue); head++ {
		v := queue[head]
		for _, pred := range rev[v] {
			if !reaches[pred] {
				reaches[pred] = true
				queue = append(queue, pred)
			}
		}
	}

	// canExtend[q]: a non-empty continuation from q can land in an accept.
	extend := make([]bool, n)
	for q := 0; q < n; q++ {
		for b := 0; b < AlphabetSize; b++ {
			if to := a.Trans[q][b]; to >= 0 && reaches[to] {
				extend[q] = true
				break
			}
		}
	}

	return compiledRule{rule: rule, reachesAccept: reaches, canExtend: extend}
}

// scanPrefix walks p through a from its start state. It returns:
//   - longest: the longest accepted prefix length within p (>= 0; length 0
//     acceptance at the start is intentionally not reported);
//   - survived: true iff every byte of p had a defined transition;
//   - state: the state after consuming as much of p as possible.
func scanPrefix(a *Automaton, p []byte) (longest int, survived bool, state int) {
	q := a.Start
	longest = 0
	for i, ch := range p {
		to := a.Trans[q][int(ch)]
		if to < 0 {
			return longest, false, q
		}
		q = to
		if a.Accept[q] {
			longest = i + 1
		}
	}
	return longest, true, q
}

// Feed delivers one frame of arbitrary size.
//
// It appends the frame to the pending buffer and finalizes every front
// decision that is stable under all possible future suffixes. Decisions that
// might still be extended into a longer match are retained until either a
// later frame resolves them or Finish closes the message.
//
// Feed returns ErrEnded after Finish has been called.
func (t *Transformer) Feed(frame []byte) (FrameResult, error) {
	if t.ended {
		return FrameResult{}, ErrEnded
	}
	t.pending = append(t.pending, frame...)
	return t.advance(false), nil
}

// Finish delivers the end frame: no further bytes can arrive, so every still
// pending position is settled by the ordinary longest-match rule over the
// bytes available. It is idempotent; repeated calls return an empty result.
func (t *Transformer) Finish() (FrameResult, error) {
	if t.ended {
		return FrameResult{}, nil
	}
	t.ended = true
	return t.advance(true), nil
}

// ConsumedInput returns the number of input bytes already covered by finalized
// decisions. It is the InputStart offset of the next decision.
func (t *Transformer) ConsumedInput() int64 {
	return t.consumed
}

// PendingBytes returns a copy of the bytes still waiting for a decision.
func (t *Transformer) PendingBytes() []byte {
	return append([]byte(nil), t.pending...)
}

// Ended reports whether Finish has been called.
func (t *Transformer) Ended() bool {
	return t.ended
}

// advance runs the greedy longest-match loop over the front of the pending
// buffer. When final is false it stops at the first position whose decision
// could still be changed by a future suffix; when final is true every
// position is settled.
func (t *Transformer) advance(final bool) FrameResult {
	var result FrameResult

	for len(t.pending) > 0 {
		bestLength := 0
		bestIndex := -1
		extendable := false

		for i := range t.matchers {
			m := &t.matchers[i]
			longest, survived, state := scanPrefix(m.rule.Auto, t.pending)

			// Strictly-greater update plus registration-order iteration makes
			// the earliest registered rule win equal-length matches.
			if longest > bestLength {
				bestLength = longest
				bestIndex = i
			}

			// A future suffix could create a match strictly longer than every
			// match already visible in the buffer exactly when this automaton
			// survives all buffered bytes and its current state has a
			// non-empty path to an accepting state. Such a match would start
			// at the same front position and change the decision (and the
			// consumed offset), so the front decision is not yet stable.
			if !final && survived && m.canExtend[state] {
				extendable = true
			}
		}

		if !final && extendable {
			break
		}

		var decision Decision
		var consumed int

		if bestIndex < 0 {
			// No rule matches any visible prefix: copy exactly one byte.
			consumed = 1
			decision = Decision{
				Output:      []byte{t.pending[0]},
				InputStart:  t.consumed,
				InputLength: 1,
				RuleIndex:   -1,
				Replaced:    false,
			}
		} else {
			m := t.matchers[bestIndex]
			consumed = bestLength
			out := make([]byte, len(m.rule.Replacement))
			copy(out, m.rule.Replacement)
			decision = Decision{
				Output:      out,
				InputStart:  t.consumed,
				InputLength: bestLength,
				RuleIndex:   bestIndex,
				RuleName:    m.rule.Name,
				Replaced:    true,
			}
		}

		result.Decisions = append(result.Decisions, decision)
		result.Output = append(result.Output, decision.Output...)

		t.consumed += int64(consumed)
		// Reslice rather than copy: the decided prefix is dropped from the
		// active buffer. Feed copies incoming frames on append.
		t.pending = t.pending[consumed:]
	}

	return result
}

// TransformAll runs the complete offline greedy rewrite of data with the
// registry rules and returns all decisions. It is the batch reference for the
// streaming API: feeding all of data in one Frame followed by Finish yields
// the same decision sequence.
func TransformAll(reg *Registry, data []byte) ([]Decision, error) {
	t := NewTransformer(reg)
	first, err := t.Feed(data)
	if err != nil {
		return nil, err
	}
	last, err := t.Finish()
	if err != nil {
		return nil, err
	}
	decisions := make([]Decision, 0, len(first.Decisions)+len(last.Decisions))
	decisions = append(decisions, first.Decisions...)
	decisions = append(decisions, last.Decisions...)
	return decisions, nil
}

// ConcatOutput returns the concatenation of all decision Output bytes.
func ConcatOutput(decisions []Decision) []byte {
	n := 0
	for i := range decisions {
		n += len(decisions[i].Output)
	}
	out := make([]byte, 0, n)
	for i := range decisions {
		out = append(out, decisions[i].Output...)
	}
	return out
}

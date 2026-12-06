package committer

import "fmt"

// ActionType selects one Script action.
type ActionType string

const (
	// ActionSubmit submits ScriptAction.Inst.
	ActionSubmit ActionType = "submit"
	// ActionComplete delivers ScriptAction.Completion.
	ActionComplete ActionType = "complete"
	// ActionDrain runs Engine.Drain once.
	ActionDrain ActionType = "drain"
)

// Action is one ordered replay step. The action list itself is the exact
// interleaving to reproduce, including completion-before-drain ordering.
type Action struct {
	Type       ActionType  `json:"type"`
	Inst       *Inst       `json:"inst,omitempty"`
	Completion *Completion `json:"completion,omitempty"`
}

// Script is a fully described synthetic replay: initial configuration plus
// an ordered list of submit / completion / drain actions.
type Script struct {
	Name    string   `json:"name,omitempty"`
	Config  Config   `json:"config"`
	Actions []Action `json:"actions"`
}

// RunReport collects the engine and the per-action delivery/drain results.
type RunReport struct {
	Engine     *Engine
	Result     Result
	Deliveries []Delivery
	Drains     []DrainReport
}

// RunScript executes a Script deterministically in list order. A malformed
// action or API-level Submit/Completion error aborts the run and returns the
// report accumulated so far together with the error. Anomalous bus events
// (unknown/stale/duplicate completions) are never fatal: they are recorded in
// Result.Ignored.
func RunScript(s Script) (*RunReport, error) {
	e := NewEngine(s.Config)
	rep := &RunReport{Engine: e}

	for i, action := range s.Actions {
		switch action.Type {
		case ActionSubmit:
			if action.Inst == nil {
				return rep, fmt.Errorf("script action %d: submit requires an inst", i)
			}
			if err := e.Submit(*action.Inst); err != nil {
				return rep, fmt.Errorf("script action %d: submit seq=%d: %w", i, action.Inst.Seq, err)
			}
		case ActionComplete:
			if action.Completion == nil {
				return rep, fmt.Errorf("script action %d: complete requires a completion", i)
			}
			d, err := e.DeliverCompletion(*action.Completion)
			if err != nil {
				return rep, fmt.Errorf("script action %d: complete request=%q: %w",
					i, action.Completion.RequestID, err)
			}
			rep.Deliveries = append(rep.Deliveries, d)
		case ActionDrain:
			rep.Drains = append(rep.Drains, e.Drain())
		default:
			return rep, fmt.Errorf("script action %d: unknown action type %q", i, action.Type)
		}
	}

	rep.Result = e.Result()
	return rep, nil
}

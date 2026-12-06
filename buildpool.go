// Package buildpool implements admission control for a build tool-licence pool
// whose licences are separated by architecture.
//
// Tasks move along a stage DAG. Each outgoing edge of a stage describes one
// preparation action: the licences released when leaving the current stage and
// the licences acquired to enter the next stage. A task chooses its own edge
// (and therefore its whole compilation path) at runtime. Releasing/acquiring a
// preparation action cannot be rolled back.
//
// An action may be admitted only if, afterwards, every possible runtime choice
// of every task still leaves the scheduler a way to let all tasks finish
// (deadlock avoidance under branching). If the licences needed by the action
// are not currently free the request is merely queued. If they are free but
// some path selection leads to a circular wait that can never be cleared, the
// request is unsafe and that path selection plus the mutual-wait snapshot is
// returned as evidence.
package buildpool

import (
	"errors"
	"fmt"
	"sort"
	"strings"
)

// MaxChoices bounds the number of enumerated runtime path combinations. The
// problem states that the exhaustive search runs on small-scale tasks.
const MaxChoices = 10000

// Sentinel errors returned for malformed inputs.
var (
	ErrInvalidInput   = errors.New("buildpool: invalid input")
	ErrTooManyChoices = errors.New("buildpool: number of runtime path combinations exceeds MaxChoices")
)

// Resources counts free licences per architecture. A missing key means zero.
type Resources map[string]int

// StageEdge is one preparation action leaving a stage.
type StageEdge struct {
	// From is the stage the action leaves.
	From *Stage
	// To is the stage entered by the action; nil marks task termination.
	To *Stage
	// Acquire are the licences occupied while entering To.
	Acquire Resources
	// Release are the licences given back when leaving From.
	Release Resources
}

// Stage is one node of a task's stage DAG. A stage without edges is terminal.
type Stage struct {
	Name  string
	Edges []*StageEdge
}

// Task is one active build task.
type Task struct {
	// ID is the stable task number used for deterministic tie breaking.
	ID int
	// Wait is how long the task has been waiting; larger means older.
	Wait int
	// Stage is the stage the task currently occupies.
	Stage *Stage
	// Holding are the licences currently held by the task.
	Holding Resources
}

// Action identifies one preparation request of one task.
type Action struct {
	TaskID int
	// Edge is the index of the outgoing edge of the task's current stage.
	Edge int
}

// Status classifies an admission decision.
type Status int

const (
	// Queued: the requested licences are not free right now; the request may
	// become admissible later.
	Queued Status = iota
	// Admitted: the action is safe and has been applied to the pool.
	Admitted
	// Unsafe: the action is affordable now but some runtime path selection
	// would make it impossible for all tasks to finish.
	Unsafe
)

// String returns the human-readable name of the status.
func (s Status) String() string {
	switch s {
	case Queued:
		return "queued"
	case Admitted:
		return "admitted"
	case Unsafe:
		return "unsafe"
	default:
		return "unknown"
	}
}

// BlockedTask records one task caught in the final circular wait.
type BlockedTask struct {
	TaskID int
	// Stage is the stage occupied while blocked.
	Stage string
	// Edge is the chosen outgoing edge index on that stage.
	Edge int
	// Wants are the licences the chosen edge still needs.
	Wants Resources
}

// Witness explains why an affordable action is unsafe.
type Witness struct {
	// Selection maps every unfinished task ID to the compilation path it
	// chose at runtime. A path is the sequence of edge indices taken from
	// the task's current stage (empty for an already terminal task).
	Selection map[int][]int
	// Blocked are the tasks that remain mutually waiting forever under that
	// selection, together with what each one still needs.
	Blocked []BlockedTask
}

// Decision is the result of evaluating one admission request.
type Decision struct {
	Status  Status
	Action  Action
	Witness *Witness // only set when Status == Unsafe
}

// Pool is the immutable description plus mutable runtime state of the pool.
// Pool methods are not safe for concurrent use; callers serialise access.
type Pool struct {
	Available Resources
	Tasks     []*Task
}

// ---------------------------------------------------------------------------
// Small resource helpers
// ---------------------------------------------------------------------------

func cloneRes(r Resources) Resources {
	out := make(Resources, len(r))
	for k, v := range r {
		out[k] = v
	}
	return out
}

func resGet(r Resources, key string) int {
	if r == nil {
		return 0
	}
	return r[key]
}

// applyEdge moves from one stage to the next using edge e. It returns an error
// if the transition violates resource invariants (over-release or a need that
// cannot be satisfied from free plus released licences).
func applyEdge(free, holding Resources, e *StageEdge) (Resources, Resources, error) {
	nf := cloneRes(free)
	nh := cloneRes(holding)
	for arch, n := range e.Release {
		if n <= 0 {
			continue
		}
		if nh[arch] < n {
			return nil, nil, fmt.Errorf("%w: release of %d %s licences while holding %d",
				ErrInvalidInput, n, arch, nh[arch])
		}
		nh[arch] -= n
		nf[arch] += n
	}
	for arch, n := range e.Acquire {
		if n <= 0 {
			continue
		}
		if nf[arch] < n {
			return nil, nil, fmt.Errorf("%w: cannot acquire %d %s licences, %d free",
				ErrInvalidInput, n, arch, nf[arch])
		}
		nf[arch] -= n
		nh[arch] += n
	}
	return nf, nh, nil
}

// ---------------------------------------------------------------------------
// Path enumeration over the stage DAG
// ---------------------------------------------------------------------------

// path is one root-to-terminal route: parallel slices of taken edge indices
// and entered stages.
type path struct {
	edges  []int
	stages []*Stage
}

func enumeratePaths(start *Stage) ([]path, error) {
	var out []path
	visiting := map[*Stage]bool{}

	var dfs func(cur *Stage, edgePrefix []int, stagePrefix []*Stage) error
	dfs = func(cur *Stage, edgePrefix []int, stagePrefix []*Stage) error {
		if cur == nil {
			out = append(out, path{
				edges:  append([]int(nil), edgePrefix...),
				stages: append([]*Stage(nil), stagePrefix...),
			})
			return nil
		}
		if visiting[cur] {
			return fmt.Errorf("%w: stage graph contains a cycle at stage %q", ErrInvalidInput, cur.Name)
		}
		visiting[cur] = true
		if len(cur.Edges) == 0 {
			out = append(out, path{
				edges:  append([]int(nil), edgePrefix...),
				stages: append([]*Stage(nil), stagePrefix...),
			})
		} else {
			for i, e := range cur.Edges {
				if e == nil {
					return fmt.Errorf("%w: stage %q has a nil edge at index %d", ErrInvalidInput, cur.Name, i)
				}
				if e.From != cur {
					return fmt.Errorf("%w: edge %d of stage %q does not start at that stage",
						ErrInvalidInput, i, cur.Name)
				}
				if err := dfs(e.To, append(edgePrefix, i), append(stagePrefix, e.To)); err != nil {
					return err
				}
			}
		}
		visiting[cur] = false
		return nil
	}

	if err := dfs(start, nil, nil); err != nil {
		return nil, err
	}
	return out, nil
}

// choice is one task's selected runtime path.
type choice struct {
	taskID int
	path   path
}

// allSelections enumerates the Cartesian product of every unfinished task's
// possible runtime paths. Terminal tasks contribute an empty path.
func allSelections(tasks []*Task) ([][]choice, error) {
	perTask := make([][]path, len(tasks))
	total := 1
	for i, t := range tasks {
		p, err := enumeratePaths(t.Stage)
		if err != nil {
			return nil, err
		}
		if len(p) == 0 {
			return nil, fmt.Errorf("%w: task %d has no compilation path", ErrInvalidInput, t.ID)
		}
		perTask[i] = p
		total *= len(p)
		if total > MaxChoices {
			return nil, fmt.Errorf("%w: %d > %d", ErrTooManyChoices, total, MaxChoices)
		}
	}

	selections := make([][]choice, 0, total)
	var build func(idx int, acc []choice)
	build = func(idx int, acc []choice) {
		if idx == len(tasks) {
			selections = append(selections, append([]choice(nil), acc...))
			return
		}
		for _, p := range perTask[idx] {
			build(idx+1, append(acc, choice{taskID: tasks[idx].ID, path: p}))
		}
	}
	build(0, nil)
	return selections, nil
}

// ---------------------------------------------------------------------------
// Exact feasibility simulation for one fully determined path selection
// ---------------------------------------------------------------------------

// simTask pairs a task with the runtime path it committed to.
type simTask struct {
	task *Task
	path path
	step int // edges of path already taken
	done bool
}

// canFinishAll exhaustively checks whether every task can reach its terminal
// stage. On failure it returns the blocked-task snapshot of the reached dead
// end. Deterministic DFS with memoisation; task order is fixed by tasks.
func canFinishAll(free Resources, tasks []*Task, sel []choice) (bool, []BlockedTask) {
	sim := make([]simTask, len(tasks))
	for i, c := range sel {
		sim[i] = simTask{task: tasks[i], path: c.path}
	}

	// Current free licences and per-task holdings, mutated during DFS.
	curFree := cloneRes(free)
	holding := make([]Resources, len(tasks))
	for i, t := range tasks {
		holding[i] = cloneRes(t.Holding)
	}

	// A terminal task has an empty path: mark done immediately and release
	// everything it still holds.
	finish := func(i int) {
		sim[i].done = true
		for arch, n := range holding[i] {
			curFree[arch] += n
			holding[i][arch] = 0
		}
	}
	for i := range sim {
		if len(sim[i].path.edges) == 0 {
			finish(i)
		}
	}

	memo := map[string]bool{}
	var blocked []BlockedTask

	key := func() string {
		var b strings.Builder
		for i := range sim {
			if sim[i].done {
				b.WriteString("x;")
				continue
			}
			fmt.Fprintf(&b, "%d;", sim[i].step)
		}
		return b.String()
	}

	var dfs func() bool
	dfs = func() bool {
		allDone := true
		for i := range sim {
			if !sim[i].done {
				allDone = false
				break
			}
		}
		if allDone {
			return true
		}
		k := key()
		if v, ok := memo[k]; ok {
			return v
		}

		progressed := false
		for i := range sim {
			if sim[i].done {
				continue
			}
			edgeIdx := sim[i].path.edges[sim[i].step]
			// The owning stage: first edge leaves the task's original
			// current stage; later edges leave the previously entered one.
			var owner *Stage
			if sim[i].step == 0 {
				owner = sim[i].task.Stage
			} else {
				owner = sim[i].path.stages[sim[i].step-1]
			}
			e := owner.Edges[edgeIdx]

			nf, nh, err := applyEdge(curFree, holding[i], e)
			if err != nil {
				// Infeasible transition under this selection: this branch
				// of the search cannot finish.
				continue
			}
			progressed = true

			// Commit.
			oldFree, oldHold := curFree, holding[i]
			curFree, holding[i] = nf, nh
			sim[i].step++
			if sim[i].step >= len(sim[i].path.edges) {
				finish(i)
			}

			ok := dfs()

			// Roll back.
			if sim[i].done {
				// Re-acquire what finish() released so the parent state is
				// restored exactly.
				sim[i].done = false
				for arch, n := range nh {
					curFree[arch] -= n
					holding[i][arch] = n
				}
			}
			sim[i].step--
			curFree, holding[i] = oldFree, oldHold

			if ok {
				memo[k] = true
				return true
			}
		}

		if !progressed {
			// Dead end: capture the mutual-wait snapshot once.
			if blocked == nil {
				for i := range sim {
					if sim[i].done {
						continue
					}
					edgeIdx := sim[i].path.edges[sim[i].step]
					var owner *Stage
					if sim[i].step == 0 {
						owner = sim[i].task.Stage
					} else {
						owner = sim[i].path.stages[sim[i].step-1]
					}
					e := owner.Edges[edgeIdx]
					wants := Resources{}
					for arch, n := range e.Acquire {
						deficit := n - resGet(curFree, arch)
						if deficit > 0 {
							wants[arch] = deficit
						}
					}
					blocked = append(blocked, BlockedTask{
						TaskID: sim[i].task.ID,
						Stage:  owner.Name,
						Edge:   edgeIdx,
						Wants:  wants,
					})
				}
				sort.Slice(blocked, func(a, b int) bool { return blocked[a].TaskID < blocked[b].TaskID })
			}
		}
		memo[k] = false
		return false
	}

	ok := dfs()
	return ok, blocked
}

// ---------------------------------------------------------------------------
// Validation
// ---------------------------------------------------------------------------

func validate(pool *Pool) error {
	if pool == nil {
		return fmt.Errorf("%w: nil pool", ErrInvalidInput)
	}
	for arch, n := range pool.Available {
		if n < 0 {
			return fmt.Errorf("%w: negative available count for %q", ErrInvalidInput, arch)
		}
	}
	seen := map[int]bool{}
	stagesSeen := map[*Stage]bool{}
	for _, t := range pool.Tasks {
		if t == nil {
			return fmt.Errorf("%w: nil task", ErrInvalidInput)
		}
		if seen[t.ID] {
			return fmt.Errorf("%w: duplicate task id %d", ErrInvalidInput, t.ID)
		}
		seen[t.ID] = true
		if t.Wait < 0 {
			return fmt.Errorf("%w: task %d has negative wait", ErrInvalidInput, t.ID)
		}
		for arch, n := range t.Holding {
			if n < 0 {
				return fmt.Errorf("%w: task %d holds negative %s count", ErrInvalidInput, t.ID, arch)
			}
		}
		if t.Stage == nil {
			return fmt.Errorf("%w: task %d has no current stage", ErrInvalidInput, t.ID)
		}
		// Structural walk over the reachable stage DAG.
		var walk func(s *Stage) error
		walk = func(s *Stage) error {
			if s == nil || stagesSeen[s] {
				return nil
			}
			stagesSeen[s] = true
			for i, e := range s.Edges {
				if e == nil {
					return fmt.Errorf("%w: stage %q has nil edge %d", ErrInvalidInput, s.Name, i)
				}
				if e.From != s {
					return fmt.Errorf("%w: edge %d of stage %q has mismatched From", ErrInvalidInput, i, s.Name)
				}
				for _, n := range e.Acquire {
					if n < 0 {
						return fmt.Errorf("%w: negative acquire on edge %d of stage %q", ErrInvalidInput, i, s.Name)
					}
				}
				for _, n := range e.Release {
					if n < 0 {
						return fmt.Errorf("%w: negative release on edge %d of stage %q", ErrInvalidInput, i, s.Name)
					}
				}
				if err := walk(e.To); err != nil {
					return err
				}
			}
			return nil
		}
		if err := walk(t.Stage); err != nil {
			return err
		}
	}
	return nil
}

func findTask(pool *Pool, id int) *Task {
	for _, t := range pool.Tasks {
		if t.ID == id {
			return t
		}
	}
	return nil
}

// ---------------------------------------------------------------------------
// Public API
// ---------------------------------------------------------------------------

// Evaluate checks one preparation request without mutating the pool.
//
//   - Queued  : the action needs licences that are not free right now;
//   - Unsafe  : the action is affordable but some runtime path selection
//     leaves a set of tasks waiting on each other forever (Witness set);
//   - Admitted: every runtime path selection remains completable. The pool is
//     not modified by Evaluate; call Apply to commit an admitted action.
func Evaluate(pool *Pool, act Action) (*Decision, error) {
	if err := validate(pool); err != nil {
		return nil, err
	}
	t := findTask(pool, act.TaskID)
	if t == nil {
		return nil, fmt.Errorf("%w: unknown task %d", ErrInvalidInput, act.TaskID)
	}
	if act.Edge < 0 || act.Edge >= len(t.Stage.Edges) {
		return nil, fmt.Errorf("%w: task %d stage %q has no edge %d",
			ErrInvalidInput, t.ID, t.Stage.Name, act.Edge)
	}
	edge := t.Stage.Edges[act.Edge]

	// First the action itself must be affordable right now (after its own
	// releases). Otherwise it is simply queued, not unsafe.
	nf, nh, err := applyEdge(pool.Available, t.Holding, edge)
	if err != nil {
		return &Decision{Status: Queued, Action: act}, nil
	}

	// Build the hypothetical post-action pool. A terminating edge removes
	// the task from the pool and returns every licence it still holds.
	hypTasks := make([]*Task, 0, len(pool.Tasks))
	for _, other := range pool.Tasks {
		if other.ID == t.ID {
			if edge.To == nil {
				nf = cloneRes(nf)
				for arch, n := range nh {
					nf[arch] += n
				}
				continue
			}
			hypTasks = append(hypTasks, &Task{
				ID:      t.ID,
				Wait:    t.Wait,
				Stage:   edge.To,
				Holding: nh,
			})
		} else {
			hypTasks = append(hypTasks, other)
		}
	}
	hyp := &Pool{Available: nf, Tasks: hypTasks}

	selections, err := allSelections(hyp.Tasks)
	if err != nil {
		return nil, err
	}

	for _, sel := range selections {
		ok, blocked := canFinishAll(hyp.Available, hyp.Tasks, sel)
		if !ok {
			witness := &Witness{
				Selection: map[int][]int{},
				Blocked:   blocked,
			}
			for _, c := range sel {
				witness.Selection[c.taskID] = append([]int(nil), c.path.edges...)
			}
			return &Decision{Status: Unsafe, Action: act, Witness: witness}, nil
		}
	}
	return &Decision{Status: Admitted, Action: act}, nil
}

// SafeActions returns every currently safe preparation action of every
// unfinished task. The order is deterministic: task ID, then edge index.
func SafeActions(pool *Pool) ([]Action, error) {
	if err := validate(pool); err != nil {
		return nil, err
	}
	var out []Action
	for _, t := range pool.Tasks {
		for i := range t.Stage.Edges {
			act := Action{TaskID: t.ID, Edge: i}
			d, err := Evaluate(pool, act)
			if err != nil {
				return nil, err
			}
			if d.Status == Admitted {
				out = append(out, act)
			}
		}
	}
	return out, nil
}

// Select returns the safe action whose task has waited the longest. Ties are
// broken by the smaller task ID and then the smaller edge index. It returns
// false when no action is currently safe.
func Select(pool *Pool) (Action, bool, error) {
	safe, err := SafeActions(pool)
	if err != nil {
		return Action{}, false, err
	}
	if len(safe) == 0 {
		return Action{}, false, nil
	}
	byID := map[int]*Task{}
	for _, t := range pool.Tasks {
		byID[t.ID] = t
	}
	best := safe[0]
	for _, a := range safe[1:] {
		if better(a, best, byID) {
			best = a
		}
	}
	return best, true, nil
}

func better(a, b Action, byID map[int]*Task) bool {
	ta, tb := byID[a.TaskID], byID[b.TaskID]
	if ta.Wait != tb.Wait {
		return ta.Wait > tb.Wait // longer wait first
	}
	if a.TaskID != b.TaskID {
		return a.TaskID < b.TaskID // tie: smaller ID
	}
	return a.Edge < b.Edge
}

// Apply commits an action that Evaluate classified as Admitted and returns the
// updated pool. The input pool is not modified.
func Apply(pool *Pool, act Action) (*Pool, error) {
	d, err := Evaluate(pool, act)
	if err != nil {
		return nil, err
	}
	if d.Status != Admitted {
		return nil, fmt.Errorf("%w: action %d/%d is %s, not admitted",
			ErrInvalidInput, act.TaskID, act.Edge, d.Status)
	}
	t := findTask(pool, act.TaskID)
	edge := t.Stage.Edges[act.Edge]
	nf, nh, err := applyEdge(pool.Available, t.Holding, edge)
	if err != nil {
		return nil, err
	}

	out := &Pool{Available: nf, Tasks: make([]*Task, 0, len(pool.Tasks))}
	for _, other := range pool.Tasks {
		if other.ID != t.ID {
			out.Tasks = append(out.Tasks, other)
			continue
		}
		if edge.To == nil {
			// Task finishes: release everything it still held.
			free := cloneRes(nf)
			for arch, n := range nh {
				free[arch] += n
			}
			out.Available = free
			continue // task leaves the pool
		}
		out.Tasks = append(out.Tasks, &Task{
			ID:      t.ID,
			Wait:    t.Wait,
			Stage:   edge.To,
			Holding: nh,
		})
	}
	return out, nil
}

// Release completes a task that has already reached its terminal stage,
// returning all licences it still holds. The updated pool is returned and the
// input pool is left untouched.
func Release(pool *Pool, taskID int) (*Pool, error) {
	if err := validate(pool); err != nil {
		return nil, err
	}
	t := findTask(pool, taskID)
	if t == nil {
		return nil, fmt.Errorf("%w: unknown task %d", ErrInvalidInput, taskID)
	}
	if len(t.Stage.Edges) != 0 {
		return nil, fmt.Errorf("%w: task %d is not at a terminal stage", ErrInvalidInput, taskID)
	}
	out := &Pool{Available: cloneRes(pool.Available), Tasks: make([]*Task, 0, len(pool.Tasks)-1)}
	for _, other := range pool.Tasks {
		if other.ID == taskID {
			for arch, n := range t.Holding {
				out.Available[arch] += n
			}
			continue
		}
		out.Tasks = append(out.Tasks, other)
	}
	return out, nil
}

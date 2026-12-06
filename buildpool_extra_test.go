package buildpool

import (
	"errors"
	"strings"
	"testing"
)

func TestStatusString(t *testing.T) {
	cases := map[Status]string{
		Queued:     "queued",
		Admitted:   "admitted",
		Unsafe:     "unsafe",
		Status(99): "unknown",
	}
	for s, want := range cases {
		if got := s.String(); got != want {
			t.Errorf("Status(%d).String() = %q, want %q", int(s), got, want)
		}
	}
}

func TestApplyRejectsQueuedAndUnsafe(t *testing.T) {
	// Queued: needs a licence that is not free.
	s := stage("q", edge(nil, resN("arm64", 1), nil))
	queuedPool := &Pool{
		Available: Resources{},
		Tasks:     []*Task{{ID: 1, Stage: s, Holding: Resources{}}},
	}
	if _, err := Apply(queuedPool, Action{TaskID: 1}); !errors.Is(err, ErrInvalidInput) {
		t.Fatalf("Apply on queued action: want ErrInvalidInput, got %v", err)
	}

	// Unsafe: affordable preparation entering a permanent circular wait.
	t1Block := stage("b1", edge(nil, resN("x86_64", 1), nil))
	t1Start := stage("s1", edge(t1Block, nil, nil))
	t2Block := stage("b2", edge(nil, resN("arm64", 1), nil))
	t2Start := stage("s2", edge(t2Block, nil, nil))
	unsafePool := &Pool{
		Available: Resources{},
		Tasks: []*Task{
			{ID: 1, Stage: t1Start, Holding: resN("arm64", 1)},
			{ID: 2, Stage: t2Start, Holding: resN("x86_64", 1)},
		},
	}
	if _, err := Apply(unsafePool, Action{TaskID: 1}); !errors.Is(err, ErrInvalidInput) {
		t.Fatalf("Apply on unsafe action: want ErrInvalidInput, got %v", err)
	}
}

func TestReleaseRejectsNonTerminal(t *testing.T) {
	next := stage("next")
	s := stage("non-terminal", edge(next, nil, nil))
	pool := &Pool{
		Available: Resources{},
		Tasks:     []*Task{{ID: 1, Stage: s}},
	}
	if _, err := Release(pool, 1); !errors.Is(err, ErrInvalidInput) {
		t.Fatalf("Release on non-terminal stage: want ErrInvalidInput, got %v", err)
	}
}

func TestExtraValidationBranches(t *testing.T) {
	good := stage("good", edge(nil, resN("arm64", 1), nil))

	t.Run("negative wait", func(t *testing.T) {
		p := &Pool{Tasks: []*Task{{ID: 1, Wait: -1, Stage: good}}}
		if _, err := SafeActions(p); !errors.Is(err, ErrInvalidInput) {
			t.Fatalf("got %v", err)
		}
	})
	t.Run("negative holding", func(t *testing.T) {
		p := &Pool{Tasks: []*Task{{ID: 1, Stage: good, Holding: resN("arm64", -1)}}}
		if _, err := SafeActions(p); !errors.Is(err, ErrInvalidInput) {
			t.Fatalf("got %v", err)
		}
	})
	t.Run("nil stage", func(t *testing.T) {
		p := &Pool{Tasks: []*Task{{ID: 1}}}
		if _, err := SafeActions(p); !errors.Is(err, ErrInvalidInput) {
			t.Fatalf("got %v", err)
		}
	})
	t.Run("nil task", func(t *testing.T) {
		p := &Pool{Tasks: []*Task{nil}}
		if _, err := SafeActions(p); !errors.Is(err, ErrInvalidInput) {
			t.Fatalf("got %v", err)
		}
	})
	t.Run("nil edge", func(t *testing.T) {
		bad := &Stage{Name: "bad", Edges: []*StageEdge{nil}}
		p := &Pool{Tasks: []*Task{{ID: 1, Stage: bad}}}
		if _, err := SafeActions(p); !errors.Is(err, ErrInvalidInput) {
			t.Fatalf("got %v", err)
		}
	})
	t.Run("mismatched from", func(t *testing.T) {
		other := &Stage{Name: "other"}
		bad := &Stage{Name: "bad", Edges: []*StageEdge{{From: other}}}
		p := &Pool{Tasks: []*Task{{ID: 1, Stage: bad}}}
		if _, err := SafeActions(p); !errors.Is(err, ErrInvalidInput) {
			t.Fatalf("got %v", err)
		}
	})
	t.Run("negative acquire", func(t *testing.T) {
		bad := stage("bad", edge(nil, resN("arm64", -1), nil))
		p := &Pool{Tasks: []*Task{{ID: 1, Stage: bad}}}
		if _, err := SafeActions(p); !errors.Is(err, ErrInvalidInput) {
			t.Fatalf("got %v", err)
		}
	})
	t.Run("negative release", func(t *testing.T) {
		bad := stage("bad", edge(nil, nil, resN("arm64", -1)))
		p := &Pool{Tasks: []*Task{{ID: 1, Stage: bad}}}
		if _, err := SafeActions(p); !errors.Is(err, ErrInvalidInput) {
			t.Fatalf("got %v", err)
		}
	})
}

// buildBinaryTree returns a complete binary stage tree of the given depth;
// its root has 2^depth root-to-terminal paths.
func buildBinaryTree(depth int) *Stage {
	root := &Stage{Name: "root"}
	level := []*Stage{root}
	for d := 0; d < depth; d++ {
		var next []*Stage
		for _, n := range level {
			a := &Stage{Name: "a"}
			b := &Stage{Name: "b"}
			n.Edges = []*StageEdge{
				{From: n, To: a},
				{From: n, To: b},
			}
			next = append(next, a, b)
		}
		level = next
	}
	return root
}

func TestTooManyChoices(t *testing.T) {
	// The evaluated action consumes one edge, so the tree below the entry
	// point has depth 14 -> 2^14 = 16384 > MaxChoices (10000).
	pool := &Pool{
		Available: Resources{},
		Tasks:     []*Task{{ID: 1, Stage: buildBinaryTree(15)}},
	}
	_, err := SafeActions(pool)
	if !errors.Is(err, ErrTooManyChoices) {
		t.Fatalf("want ErrTooManyChoices, got %v", err)
	}
}

func TestWitnessWantsReflectsDeficit(t *testing.T) {
	t1Block := stage("b1", edge(nil, resN("x86_64", 1), nil))
	t1Start := stage("s1", edge(t1Block, nil, nil))
	t2Block := stage("b2", edge(nil, resN("arm64", 1), nil))
	t2Start := stage("s2", edge(t2Block, nil, nil))
	pool := &Pool{
		Available: Resources{},
		Tasks: []*Task{
			{ID: 1, Stage: t1Start, Holding: resN("arm64", 1)},
			{ID: 2, Stage: t2Start, Holding: resN("x86_64", 1)},
		},
	}
	d, err := Evaluate(pool, Action{TaskID: 1})
	if err != nil {
		t.Fatal(err)
	}
	if d.Status != Unsafe {
		t.Fatalf("want Unsafe, got %s", d.Status)
	}
	for _, b := range d.Witness.Blocked {
		if len(b.Wants) == 0 {
			t.Fatalf("blocked task %d must record a positive deficit", b.TaskID)
		}
		for _, n := range b.Wants {
			if n <= 0 {
				t.Fatalf("deficit must be positive, got %d", n)
			}
		}
		if strings.TrimSpace(b.Stage) == "" {
			t.Fatal("blocked snapshot must name the occupied stage")
		}
	}
}

func TestEvaluateDoesNotMutateInput(t *testing.T) {
	mid := stage("mid", edge(nil, nil, resN("arm64", 1)))
	start := stage("start", edge(mid, resN("arm64", 1), nil))
	pool := &Pool{
		Available: resN("arm64", 1),
		Tasks:     []*Task{{ID: 1, Stage: start, Holding: Resources{}}},
	}
	if _, err := Evaluate(pool, Action{TaskID: 1}); err != nil {
		t.Fatal(err)
	}
	if pool.Tasks[0].Stage.Name != "start" {
		t.Fatal("Evaluate mutated the task stage")
	}
	if pool.Available["arm64"] != 1 {
		t.Fatal("Evaluate mutated available licences")
	}
}

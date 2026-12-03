package cenet

import "errors"

// DefaultRandomTrials is the number of synthetic replay inputs used to check
// networks larger than ExhaustiveLimit.
const DefaultRandomTrials = 2000

// DefaultRandomSeed makes large-network verification reproducible.
const DefaultRandomSeed int64 = 0xC0FFEE

// Schedule is the compiled, content-independent execution plan.
//
// Wires is the fixed input length n; Outputs is the number k of smallest
// records required on output wires 0..k-1 after execution. Layers is the
// pruned comparator network actually executed. All counts describe the
// executed schedule rather than the candidate supplied to Compile.
type Schedule struct {
	Wires                int
	Outputs              int
	Layers               Network
	Mode                 string
	VerificationTrials   int
	CandidateLayers      int
	CandidateComparators int
	RemovedLayers        int
	RemovedComparators   int
	EmptyLayersDropped   int
}

// Trace returns the static wire-number sequence of the schedule, flattened as
// [low0, high0, low1, high1, ...]. It depends only on the schedule, never on
// the records processed later.
func (s *Schedule) Trace() []int { return Trace(s.Layers) }

// Run executes the schedule on recs without modifying the input and returns
// the full resulting wire order. The first s.Outputs records are the
// required k smallest records.
func (s *Schedule) Run(recs []Record) ([]Record, error) {
	return Execute(s.Layers, recs)
}

// RunTrace behaves like Run and additionally returns the touched wire-number
// sequence, which is guaranteed to equal s.Trace() for every equal-length
// input.
func (s *Schedule) RunTrace(recs []Record) ([]Record, []int, error) {
	return ExecuteTrace(s.Layers, recs)
}

// Options controls large-network verification. The zero value selects
// DefaultRandomTrials and DefaultRandomSeed.
type Options struct {
	RandomTrials int
	RandomSeed   int64
}

// Compile validates candidate for n wires and the required k smallest
// outputs, verifies it, prunes comparators that cannot affect those outputs,
// and returns the fixed schedule to execute.
//
// For n <= ExhaustiveLimit verification and pruning are exhaustive: every
// permutation and every valid/padding layout is replayed, and each pruning
// removal is accepted only against that full enumeration. For larger n the
// structural data-flow proof (see pruneStructural) supplies the conservative
// pruning guarantee, while a fixed-seed synthetic replay stream checks the
// surviving network. The returned schedule is identical for every input of
// the same length.
func Compile(n, k int, candidate Network, opts *Options) (*Schedule, error) {
	if n < 1 {
		return nil, errors.New("cenet: wire count must be positive")
	}
	if k < 1 || k > n {
		return nil, errors.New("cenet: output count must satisfy 1 <= k <= n")
	}
	if err := validateNetwork(n, candidate); err != nil {
		return nil, err
	}
	trials := DefaultRandomTrials
	seed := DefaultRandomSeed
	if opts != nil {
		if opts.RandomTrials > 0 {
			trials = opts.RandomTrials
		}
		if opts.RandomSeed != 0 {
			seed = opts.RandomSeed
		}
	}

	cand := candidate.clone()
	candLayers := len(cand)
	candComparators := cand.ComparatorCount()

	// Step 1: prove the candidate itself meets the selection contract.
	base, err := verify(cand, n, k, trials, seed)
	if err != nil {
		return nil, err
	}

	// Step 2: content-independent structural pruning, valid for every n.
	structural := pruneStructural(cand, n, k)

	// Step 3: for small networks, strengthen pruning with exhaustive
	// evidence for every individual comparator removal.
	var final Network
	if n <= ExhaustiveLimit {
		final, err = pruneExhaustive(structural, n, k)
		if err != nil {
			return nil, err
		}
	} else {
		final = structural
	}

	// Step 4: re-verify the network that will actually be executed.
	post, err := verify(final, n, k, trials, seed)
	if err != nil {
		// Defensive fallback: if any doubt remains, execute the verified
		// candidate untouched rather than shipping an unsound schedule.
		post, err = verify(cand, n, k, trials, seed)
		if err != nil {
			return nil, err
		}
		final = cand
	}

	return &Schedule{
		Wires:                n,
		Outputs:              k,
		Layers:               final,
		Mode:                 post.mode,
		VerificationTrials:   base.trials + post.trials,
		CandidateLayers:      candLayers,
		CandidateComparators: candComparators,
		RemovedLayers:        candLayers - len(final),
		RemovedComparators:   candComparators - final.ComparatorCount(),
		EmptyLayersDropped:   countEmptyLayers(cand) - countEmptyLayers(final),
	}, nil
}

func validateNetwork(n int, net Network) error {
	for _, layer := range net {
		seen := make(map[int]bool)
		for _, c := range layer {
			if c.Low < 0 || c.Low >= n || c.High < 0 || c.High >= n {
				return errors.New("cenet: comparator references wire outside [0,n)")
			}
			if c.Low == c.High {
				return errors.New("cenet: comparator must connect two distinct wires")
			}
			if seen[c.Low] || seen[c.High] {
				return errors.New("cenet: comparators in one layer must be wire-disjoint")
			}
			seen[c.Low] = true
			seen[c.High] = true
		}
	}
	return nil
}

func countEmptyLayers(net Network) int {
	empty := 0
	for _, layer := range net {
		if len(layer) == 0 {
			empty++
		}
	}
	return empty
}

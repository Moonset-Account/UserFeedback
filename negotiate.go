// Package linknegotiate plans pair training and link negotiation for a
// two-endpoint copper link (for example a multi-pair Ethernet cable).
//
// The planner selects the highest speed tier that both ends support and for
// which a feasible wiring exists, then maximises the worst remaining margin
// (max-min fairness) among all feasible wirings of that tier.
package linknegotiate

import (
	"errors"
	"fmt"
	"math"
	"sort"
	"strconv"
	"strings"
)

// eps is the tolerance used for float comparisons of margins and matrices.
const eps = 1e-9

// Sentinel errors. Use errors.Is to distinguish them.
var (
	// ErrInvalidInput reports malformed matrices, tier tables or options.
	ErrInvalidInput = errors.New("linknegotiate: invalid input")
	// ErrNoCommonTier reports that the two ends share no speed tier.
	ErrNoCommonTier = errors.New("linknegotiate: no common speed tier")
	// ErrNoFeasible reports that a common tier exists but no wiring satisfies
	// the thresholds (plus, for Retrain, the change budget and the rule that a
	// degraded pair must not reuse its previous wiring).
	ErrNoFeasible = errors.New("linknegotiate: no feasible configuration")
)

// TierSpec describes one speed tier supported by one end.
//
// Pairs is the number of wire pairs that must be trained/enabled to run the
// tier; MinMargin is the per-pair remaining-margin threshold the end requires.
// A tier is common to both ends when both list the same Mbps value; the
// effective requirement is the stricter one (more pairs, higher threshold).
type TierSpec struct {
	Name      string
	Mbps      int
	Pairs     int
	MinMargin float64
}

// Policy describes what the cable/installer accepts.
//
//   - AllowPairSwap: when false only the identity wiring a -> a is considered
//     (no pair reordering). When true any injective pair assignment is allowed.
//   - AllowPolarityFlip: when false every enabled pair must keep normal
//     polarity. When true a pair may be flipped, and FlippedMargins (when
//     supplied) is used for the flipped orientation.
type Policy struct {
	AllowPairSwap     bool
	AllowPolarityFlip bool
}

// Input is the complete negotiation input.
//
//   - EndA / EndB list the speed tiers each endpoint supports.
//   - Margins is the N x N per-line training margin matrix: Margins[a][b] is
//     the margin measured for A-side pair a trained against B-side pair b with
//     normal polarity. Values may be negative.
//   - FlippedMargins is the optional N x N matrix for flipped polarity. When
//     nil it defaults to Margins (polarity then has no margin effect).
//   - Crosstalk is the optional N x N symmetric pairwise crosstalk matrix,
//     indexed by A-side pair numbers. When pairs i and j are both enabled,
//     Crosstalk[i][j] (== Crosstalk[j][i]) is deducted from the margin of both
//     pairs. When nil, no crosstalk is charged. The diagonal is ignored.
//
// All matrices must be square with the same dimension N.
type Input struct {
	EndA           []TierSpec
	EndB           []TierSpec
	Margins        [][]float64
	FlippedMargins [][]float64
	Crosstalk      [][]float64
	Policy         Policy
}

// RetrainOptions controls Retrain.
//
//   - MaxChanges is the maximum number of A-side pairs whose wiring state
//     (enabled and (B pair, polarity)) may differ from the previous result.
//     A newly enabled pair and a dropped pair each count as one change; a pair
//     whose B pair or polarity changes counts as one change. -1 means
//     unlimited.
//   - DegradedAPair is the A-side index of the pair that failed at runtime, or
//     -1 for none. When set, the new wiring must not reuse the previous
//     (B pair, polarity) of that A-side pair: the pair must be remapped, have
//     its polarity flipped, or be left disabled. It may never pass by simply
//     carrying the old configuration forward.
type RetrainOptions struct {
	MaxChanges    int
	DegradedAPair int
}

// Link is one enabled pair connection in the negotiated result.
type Link struct {
	APair        int     // A-side pair index
	BPair        int     // B-side pair index
	PolarityFlip bool    // true when the pair is polarity-inverted
	RawMargin    float64 // margin for this mapping before crosstalk
	Margin       float64 // remaining margin after pairwise crosstalk
}

// Result is the negotiated configuration.
type Result struct {
	Speed     string  // name of the selected common tier
	Mbps      int     // speed of the selected common tier
	Pairs     int     // number of enabled pairs
	Threshold float64 // effective per-pair margin threshold
	Links     []Link  // enabled pairs, sorted by APair ascending
	MinMargin float64 // smallest remaining margin among Links
	Changes   int     // wiring changes versus the previous result (Retrain only)
}

// Negotiate selects the highest common tier with a feasible wiring and
// maximises the minimum remaining margin within that tier.
func Negotiate(in Input) (*Result, error) {
	n, err := validateInput(in)
	if err != nil {
		return nil, err
	}
	tiers, err := commonTiers(in)
	if err != nil {
		return nil, err
	}
	return negotiateTiers(in, n, tiers, constraints{budget: -1, degraded: -1})
}

// Retrain re-negotiates after a runtime degradation of a single pair. It obeys
// the previous wiring, the maximum number of rewires and the rule that the
// degraded pair must not keep its old configuration.
func Retrain(in Input, prev *Result, opts RetrainOptions) (*Result, error) {
	n, err := validateInput(in)
	if err != nil {
		return nil, err
	}
	if prev == nil {
		return nil, fmt.Errorf("%w: Retrain requires the previous result", ErrInvalidInput)
	}
	if opts.MaxChanges < -1 {
		return nil, fmt.Errorf("%w: MaxChanges must be -1 (unlimited) or >= 0, got %d", ErrInvalidInput, opts.MaxChanges)
	}
	if opts.DegradedAPair < -1 || opts.DegradedAPair >= n {
		return nil, fmt.Errorf("%w: DegradedAPair %d outside [-1, %d)", ErrInvalidInput, opts.DegradedAPair, n)
	}
	prevMap := make(map[int]linkState, len(prev.Links))
	prevB := make(map[int]int, len(prev.Links))
	for _, l := range prev.Links {
		if l.APair < 0 || l.APair >= n || l.BPair < 0 || l.BPair >= n {
			return nil, fmt.Errorf("%w: previous link %d->%d outside %d pairs", ErrInvalidInput, l.APair, l.BPair, n)
		}
		if _, dup := prevMap[l.APair]; dup {
			return nil, fmt.Errorf("%w: previous result enables A pair %d twice", ErrInvalidInput, l.APair)
		}
		if other, dup := prevB[l.BPair]; dup {
			return nil, fmt.Errorf("%w: previous result maps A pairs %d and %d to B pair %d", ErrInvalidInput, other, l.APair, l.BPair)
		}
		prevB[l.BPair] = l.APair
		prevMap[l.APair] = linkState{b: l.BPair, flip: l.PolarityFlip}
	}
	tiers, err := commonTiers(in)
	if err != nil {
		return nil, err
	}
	return negotiateTiers(in, n, tiers, constraints{
		prev:     prevMap,
		budget:   opts.MaxChanges,
		degraded: opts.DegradedAPair,
	})
}

func negotiateTiers(in Input, n int, tiers []tier, c constraints) (*Result, error) {
	var notes []string
	for _, t := range tiers {
		if t.pairs > n {
			notes = append(notes, fmt.Sprintf("%s needs %d pairs but only %d exist", t.name, t.pairs, n))
			continue
		}
		s := &searcher{
			in:    in,
			n:     n,
			t:     t,
			c:     c,
			usedA: make([]bool, n),
			usedB: make([]bool, n),
		}
		if res := s.search(); res != nil {
			return res, nil
		}
		notes = append(notes, fmt.Sprintf("%s (%d Mbps, %d pairs, threshold %.6g) infeasible", t.name, t.mbps, t.pairs, t.threshold))
	}
	return nil, fmt.Errorf("%w: %s", ErrNoFeasible, strings.Join(notes, "; "))
}

// ---------------------------------------------------------------------------
// validation

func validateInput(in Input) (int, error) {
	n := len(in.Margins)
	if n == 0 {
		return 0, fmt.Errorf("%w: Margins must be a non-empty square matrix", ErrInvalidInput)
	}
	if err := checkSquareFinite(in.Margins, n, "Margins"); err != nil {
		return 0, err
	}
	if in.FlippedMargins != nil {
		if err := checkSquareFinite(in.FlippedMargins, n, "FlippedMargins"); err != nil {
			return 0, err
		}
	}
	if err := checkCrosstalk(in.Crosstalk, n); err != nil {
		return 0, err
	}
	if err := checkTiers(in.EndA, "EndA"); err != nil {
		return 0, err
	}
	if err := checkTiers(in.EndB, "EndB"); err != nil {
		return 0, err
	}
	return n, nil
}

func checkSquareFinite(mat [][]float64, n int, name string) error {
	if len(mat) != n {
		return fmt.Errorf("%w: %s must have %d rows, got %d", ErrInvalidInput, name, n, len(mat))
	}
	for i := 0; i < n; i++ {
		if len(mat[i]) != n {
			return fmt.Errorf("%w: %s[%d] must have %d columns, got %d", ErrInvalidInput, name, i, n, len(mat[i]))
		}
		for j, v := range mat[i] {
			if math.IsNaN(v) || math.IsInf(v, 0) {
				return fmt.Errorf("%w: %s[%d][%d] is not finite", ErrInvalidInput, name, i, j)
			}
		}
	}
	return nil
}

func checkCrosstalk(mat [][]float64, n int) error {
	if mat == nil {
		return nil
	}
	if err := checkSquareFinite(mat, n, "Crosstalk"); err != nil {
		return err
	}
	for i := 0; i < n; i++ {
		for j := 0; j < n; j++ {
			v := mat[i][j]
			if v < -eps {
				return fmt.Errorf("%w: Crosstalk[%d][%d] is negative (%g)", ErrInvalidInput, i, j, v)
			}
			if j > i {
				scale := math.Max(1, math.Abs(v))
				if math.Abs(v-mat[j][i]) > eps*scale {
					return fmt.Errorf("%w: Crosstalk is not symmetric at (%d,%d)", ErrInvalidInput, i, j)
				}
			}
		}
	}
	return nil
}

func checkTiers(tiers []TierSpec, end string) error {
	if len(tiers) == 0 {
		return fmt.Errorf("%w: %s lists no tiers", ErrInvalidInput, end)
	}
	seen := make(map[int]bool, len(tiers))
	for _, t := range tiers {
		if t.Mbps <= 0 {
			return fmt.Errorf("%w: %s tier %q has non-positive Mbps %d", ErrInvalidInput, end, t.Name, t.Mbps)
		}
		if t.Pairs <= 0 {
			return fmt.Errorf("%w: %s tier %q requires %d pairs", ErrInvalidInput, end, t.Name, t.Pairs)
		}
		// A tier needing more pairs than the cable has is not malformed; it is
		// simply infeasible and negotiateTiers falls through to lower tiers.
		if math.IsNaN(t.MinMargin) || math.IsInf(t.MinMargin, 0) {
			return fmt.Errorf("%w: %s tier %q has non-finite MinMargin", ErrInvalidInput, end, t.Name)
		}
		if seen[t.Mbps] {
			return fmt.Errorf("%w: %s lists Mbps %d twice", ErrInvalidInput, end, t.Mbps)
		}
		seen[t.Mbps] = true
	}
	return nil
}

// ---------------------------------------------------------------------------
// tiers

type tier struct {
	name      string
	mbps      int
	pairs     int
	threshold float64
}

func commonTiers(in Input) ([]tier, error) {
	bByMbps := make(map[int]TierSpec, len(in.EndB))
	for _, spec := range in.EndB {
		bByMbps[spec.Mbps] = spec
	}
	var out []tier
	for _, a := range in.EndA {
		b, ok := bByMbps[a.Mbps]
		if !ok {
			continue
		}
		pairs := a.Pairs
		if b.Pairs > pairs {
			pairs = b.Pairs
		}
		thr := a.MinMargin
		if b.MinMargin > thr {
			thr = b.MinMargin
		}
		name := a.Name
		if name == "" {
			name = b.Name
		}
		if name == "" {
			name = strconv.Itoa(a.Mbps) + "Mbps"
		}
		out = append(out, tier{name: name, mbps: a.Mbps, pairs: pairs, threshold: thr})
	}
	if len(out) == 0 {
		return nil, ErrNoCommonTier
	}
	sort.Slice(out, func(i, j int) bool {
		if out[i].mbps != out[j].mbps {
			return out[i].mbps > out[j].mbps
		}
		return out[i].name < out[j].name
	})
	return out, nil
}

// ---------------------------------------------------------------------------
// search

type linkState struct {
	b    int
	flip bool
}

type constraints struct {
	prev     map[int]linkState // nil for a first negotiation
	budget   int               // -1 unlimited
	degraded int               // -1 none
}

type searcher struct {
	in Input
	n  int
	t  tier
	c  constraints

	usedA        []bool
	usedB        []bool
	links        []Link
	changes      int // incremental changes for the A pairs already assigned
	prevAssigned int
	best         *Result
}

func (s *searcher) search() *Result {
	s.dfs(0)
	return s.best
}

// dfs assigns A-side pairs in strictly increasing index order (so each subset
// is visited once) and every B-side pair at most once.
func (s *searcher) dfs(startA int) {
	if len(s.links) == s.t.pairs {
		s.consider()
		return
	}
	// Margins of enabled pairs only ever shrink as more pairs are added, so the
	// current worst margin is an upper bound on the final objective. A bound
	// strictly below the best cannot win or tie.
	if s.best != nil && s.worstMargin() < s.best.MinMargin-eps {
		return
	}
	if s.best != nil && s.reachBound(startA) < s.best.MinMargin-eps {
		return
	}
	need := s.t.pairs - len(s.links)
	for a := startA; a <= s.n-need; a++ {
		if s.usedA[a] {
			continue
		}
		s.usedA[a] = true
		flips := []bool{false}
		if s.in.Policy.AllowPolarityFlip {
			flips = append(flips, true)
		}
		for b := 0; b < s.n; b++ {
			if s.usedB[b] {
				continue
			}
			if !s.in.Policy.AllowPairSwap && b != a {
				continue
			}
			for _, flip := range flips {
				s.tryAssign(a, b, flip)
			}
		}
		s.usedA[a] = false
	}
}

type deduction struct {
	index int
	value float64
}

func (s *searcher) tryAssign(a, b int, flip bool) {
	raw := s.margin(a, b, flip)
	if raw+eps < s.t.threshold {
		return // crosstalk only removes margin, so this can never pass
	}
	delta, ok := s.changeDelta(a, b, flip)
	if !ok {
		return
	}
	if s.c.budget >= 0 && s.changes+delta > s.c.budget {
		return
	}

	var subs []deduction
	newMargin := raw
	allAbove := true
	for i := range s.links {
		c := s.cross(a, s.links[i].APair)
		if c == 0 {
			continue
		}
		s.links[i].Margin -= c
		newMargin -= c
		subs = append(subs, deduction{index: i, value: c})
		if s.links[i].Margin+eps < s.t.threshold {
			allAbove = false
		}
	}
	revert := func() {
		for _, d := range subs {
			s.links[d.index].Margin += d.value
		}
	}
	if !allAbove || newMargin+eps < s.t.threshold {
		revert()
		return
	}

	s.links = append(s.links, Link{APair: a, BPair: b, PolarityFlip: flip, RawMargin: raw, Margin: newMargin})
	s.usedB[b] = true
	s.changes += delta
	if _, exists := s.c.prev[a]; exists {
		s.prevAssigned++
	}

	s.dfs(a + 1)

	if _, exists := s.c.prev[a]; exists {
		s.prevAssigned--
	}
	s.changes -= delta
	s.usedB[b] = false
	s.links = s.links[:len(s.links)-1]
	revert()
}

func (s *searcher) worstMargin() float64 {
	if len(s.links) == 0 {
		return math.Inf(1)
	}
	w := s.links[0].Margin
	for i := 1; i < len(s.links); i++ {
		if s.links[i].Margin < w {
			w = s.links[i].Margin
		}
	}
	return w
}

// reachBound returns an upper bound on the min margin the final wiring can
// achieve when only A pairs with index >= startA remain to be assigned.
//
// Ignoring crosstalk and B-side contention can only over-estimate margins, so
// the bound is safe. Each future pair's margin is at most its best legal raw
// margin; among the required number of pairs the smallest chosen value is thus
// no larger than the need-th largest best-raw value.
func (s *searcher) reachBound(startA int) float64 {
	need := s.t.pairs - len(s.links)
	var vals []float64
	for a := startA; a < s.n; a++ {
		if s.usedA[a] {
			continue
		}
		best := math.Inf(-1)
		for b := 0; b < s.n; b++ {
			if !s.in.Policy.AllowPairSwap && b != a {
				continue // only the identity mapping is legal
			}
			if v := s.in.Margins[a][b]; v > best {
				best = v
			}
			if s.in.Policy.AllowPolarityFlip && s.in.FlippedMargins != nil {
				if v := s.in.FlippedMargins[a][b]; v > best {
					best = v
				}
			}
		}
		vals = append(vals, best)
	}
	if len(vals) < need {
		return math.Inf(-1)
	}
	sort.Sort(sort.Reverse(sort.Float64Slice(vals)))
	bound := vals[need-1]
	if w := s.worstMargin(); w < bound {
		bound = w
	}
	return bound
}

func (s *searcher) margin(a, b int, flip bool) float64 {
	if flip && s.in.FlippedMargins != nil {
		return s.in.FlippedMargins[a][b]
	}
	return s.in.Margins[a][b]
}

func (s *searcher) cross(a, b int) float64 {
	if s.in.Crosstalk == nil {
		return 0
	}
	return s.in.Crosstalk[a][b]
}

// changeDelta reports the number of wiring changes caused by connecting A pair
// a to B pair b with the given polarity, and whether that connection is
// permitted at all (a degraded pair may not reuse its previous wiring).
func (s *searcher) changeDelta(a, b int, flip bool) (int, bool) {
	if s.c.prev == nil {
		return 0, true
	}
	st, hadPrev := s.c.prev[a]
	if s.c.degraded == a && hadPrev && st.b == b && st.flip == flip {
		return 0, false
	}
	if !hadPrev {
		return 1, true
	}
	if st.b != b || st.flip != flip {
		return 1, true
	}
	return 0, true
}

func (s *searcher) consider() {
	res := &Result{
		Speed:     s.t.name,
		Mbps:      s.t.mbps,
		Pairs:     s.t.pairs,
		Threshold: s.t.threshold,
		Links:     append([]Link(nil), s.links...),
	}
	res.MinMargin = res.Links[0].Margin
	for i := range res.Links {
		if res.Links[i].Margin < res.MinMargin {
			res.MinMargin = res.Links[i].Margin
		}
	}
	// Dropped A-side pairs are rewires too.
	res.Changes = s.changes + len(s.c.prev) - s.prevAssigned
	if s.c.budget >= 0 && res.Changes > s.c.budget {
		return
	}
	if s.best == nil || better(res, s.best) {
		s.best = res
	}
}

func better(a, b *Result) bool {
	if a.MinMargin > b.MinMargin+eps {
		return true
	}
	if b.MinMargin > a.MinMargin+eps {
		return false
	}
	if a.Changes != b.Changes {
		return a.Changes < b.Changes
	}
	if af, bf := polarityFlips(a), polarityFlips(b); af != bf {
		return af < bf
	}
	return linksLess(a.Links, b.Links)
}

func polarityFlips(r *Result) int {
	count := 0
	for _, l := range r.Links {
		if l.PolarityFlip {
			count++
		}
	}
	return count
}

func linksLess(a, b []Link) bool {
	for i := 0; i < len(a) && i < len(b); i++ {
		if a[i].APair != b[i].APair {
			return a[i].APair < b[i].APair
		}
		if a[i].BPair != b[i].BPair {
			return a[i].BPair < b[i].BPair
		}
		if a[i].PolarityFlip != b[i].PolarityFlip {
			return !a[i].PolarityFlip
		}
	}
	return len(a) < len(b)
}

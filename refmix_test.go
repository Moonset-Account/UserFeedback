package refmix_test

import (
	"errors"
	"fmt"
	"math/rand"
	"reflect"
	"testing"

	"refmix"
)

// ---------------------------------------------------------------------------
// Independent oracle: DFS enumeration of every source->destination path,
// accumulating product coefficients and total delays, then evaluating each
// sample with the same dual capture/playback permission rule. This code does
// not share the library's topological DP or binary-search interval index.
// ---------------------------------------------------------------------------

type brutePath struct {
	source string
	delay  int
	coeff  int64
}

func bruteAllowed(windows []refmix.Interval, t int) bool {
	for _, w := range windows {
		if t >= w.Start && t < w.End {
			return true
		}
	}
	return false
}

func bruteRange(spec refmix.Spec, dest string, edges []refmix.Edge, t0, n int) []int64 {
	sources := make(map[string][]int64, len(spec.Sources))
	for _, s := range spec.Sources {
		sources[s.ID] = s.Samples
	}
	grants := make(map[string][]refmix.Interval)
	for _, a := range spec.Access {
		if a.DestinationID != dest {
			continue
		}
		for _, g := range a.Grants {
			grants[g.SourceID] = append(grants[g.SourceID], g.Windows...)
		}
	}
	outEdges := make(map[string][]refmix.Edge)
	for _, e := range edges {
		outEdges[e.From] = append(outEdges[e.From], e)
	}

	var paths []brutePath
	for _, s := range spec.Sources {
		var walk func(node string, delay int, coeff int64)
		walk = func(node string, delay int, coeff int64) {
			for _, e := range outEdges[node] {
				nd := delay + e.Delay
				nc := coeff * e.Coeff
				if e.To == dest {
					paths = append(paths, brutePath{source: s.ID, delay: nd, coeff: nc})
				}
				walk(e.To, nd, nc)
			}
		}
		walk(s.ID, 0, 1)
	}

	res := make([]int64, n)
	for i := 0; i < n; i++ {
		t := t0 + i
		var sum int64
		for _, p := range paths {
			c := t - p.delay
			if c < 0 || c >= len(sources[p.source]) {
				continue
			}
			windows := grants[p.source]
			if !bruteAllowed(windows, c) || !bruteAllowed(windows, t) {
				continue
			}
			sum += p.coeff * sources[p.source][c]
		}
		res[i] = sum
	}
	return res
}

func bruteRender(spec refmix.Spec, dest string, length int, edges []refmix.Edge) []int64 {
	return bruteRange(spec, dest, edges, 0, length)
}

func wideGrant(source string) []refmix.Grant {
	return []refmix.Grant{{SourceID: source, Windows: []refmix.Interval{{Start: 0, End: 1 << 30}}}}
}

func wideAccess(dest string) []refmix.Access {
	return []refmix.Access{{DestinationID: dest, Grants: wideGrant("s")}}
}

func mustRender(t *testing.T, spec refmix.Spec) map[string][]int64 {
	t.Helper()
	out, err := refmix.Render(spec)
	if err != nil {
		t.Fatalf("refmix.Render returned unexpected error: %v", err)
	}
	return out
}

func assertTrack(t *testing.T, got, want []int64, label string) {
	t.Helper()
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("%s mismatch:\n got = %v\nwant = %v", label, got, want)
	}
}

func assertMapTrack(t *testing.T, got map[string][]int64, dest string, want []int64, label string) {
	t.Helper()
	tr, ok := got[dest]
	if !ok {
		t.Fatalf("%s: destination %q missing from result map (have %v)", label, dest, mapKeys(got))
	}
	assertTrack(t, tr, want, fmt.Sprintf("%s dest=%q", label, dest))
}

func mapKeys(m map[string][]int64) []string {
	keys := make([]string, 0, len(m))
	for k := range m {
		keys = append(keys, k)
	}
	return keys
}

// ---------------------------------------------------------------------------
// Normal scenarios with hand-computed vectors.
// ---------------------------------------------------------------------------

func TestDirectTapAndSilenceOutsideStream(t *testing.T) {
	spec := refmix.Spec{
		Sources: []refmix.Source{{ID: "mic", Samples: []int64{1, 2, 3}}},
		Edges:   []refmix.Edge{{From: "mic", To: "room", Coeff: 2, Delay: 0}},
		Access:  []refmix.Access{{DestinationID: "room", Grants: wideGrant("mic")}},
		Length:  5,
	}
	out := mustRender(t, spec)
	want := []int64{2, 4, 6, 0, 0}
	assertMapTrack(t, out, "room", want, "direct coeff")
	assertTrack(t, out["room"], bruteRender(spec, "room", 5, spec.Edges), "brute oracle")
}

func TestIntegerDelayTap(t *testing.T) {
	spec := refmix.Spec{
		Sources: []refmix.Source{{ID: "mic", Samples: []int64{1, 2, 3, 4}}},
		Edges:   []refmix.Edge{{From: "mic", To: "room", Coeff: 3, Delay: 2}},
		Access:  []refmix.Access{{DestinationID: "room", Grants: wideGrant("mic")}},
		Length:  7,
	}
	// r[t] = 3*x[t-2]: samples land at t=2..5.
	want := []int64{0, 0, 3, 6, 9, 12, 0}
	out := mustRender(t, spec)
	assertMapTrack(t, out, "room", want, "delay tap")
	assertTrack(t, out["room"], bruteRender(spec, "room", 7, spec.Edges), "brute oracle")
}

func TestMultiLevelAcyclicMixing(t *testing.T) {
	spec := refmix.Spec{
		Sources: []refmix.Source{
			{ID: "A", Samples: []int64{1, 2, 3, 4}},
			{ID: "B", Samples: []int64{10, 20}},
		},
		Edges: []refmix.Edge{
			{From: "A", To: "m1", Coeff: 1, Delay: 1},    // A[t-1]
			{From: "B", To: "m1", Coeff: -1, Delay: 0},   // -B[t]
			{From: "m1", To: "m2", Coeff: 2, Delay: 0},   // *2
			{From: "m2", To: "room", Coeff: 1, Delay: 1}, // shift 1 more
		},
		Access: []refmix.Access{{DestinationID: "room", Grants: []refmix.Grant{
			{SourceID: "A", Windows: []refmix.Interval{{Start: 0, End: 64}}},
			{SourceID: "B", Windows: []refmix.Interval{{Start: 0, End: 64}}},
		}}},
		Length: 8,
	}
	// room[t] = 2*A[t-2] - 2*B[t-1]
	want := []int64{0, -20, -38, 4, 6, 8, 0, 0}
	out := mustRender(t, spec)
	assertMapTrack(t, out, "room", want, "multi-level")
	assertTrack(t, out["room"], bruteRender(spec, "room", 8, spec.Edges), "brute oracle")

	one, err := refmix.RenderDestination(spec, "room", 8)
	if err != nil {
		t.Fatalf("RenderDestination: %v", err)
	}
	assertTrack(t, one, want, "RenderDestination matches Render")
}

func TestParallelSourcesSumAtMixer(t *testing.T) {
	spec := refmix.Spec{
		Sources: []refmix.Source{
			{ID: "a", Samples: []int64{1, 1, 1}},
			{ID: "b", Samples: []int64{2, 2, 2}},
		},
		Edges: []refmix.Edge{
			{From: "a", To: "mix", Coeff: 1, Delay: 0},
			{From: "b", To: "mix", Coeff: 1, Delay: 0},
			{From: "mix", To: "room", Coeff: 1, Delay: 0},
		},
		Access: []refmix.Access{{DestinationID: "room", Grants: []refmix.Grant{
			{SourceID: "a", Windows: []refmix.Interval{{0, 8}}},
			{SourceID: "b", Windows: []refmix.Interval{{0, 8}}},
		}}},
		Length: 3,
	}
	assertMapTrack(t, mustRender(t, spec), "room", []int64{3, 3, 3}, "sum")
}

// ---------------------------------------------------------------------------
// Opposite coefficient cancellation and the same-microphone/two-paths
// block-vs-whole identity called out in the task.
// ---------------------------------------------------------------------------

func TestOppositeCoefficientCancellation(t *testing.T) {
	mic := []int64{1, -2, 3, -4, 5}
	spec := refmix.Spec{
		Sources: []refmix.Source{{ID: "mic", Samples: mic}},
		Edges: []refmix.Edge{
			// Two equal-delay parallel paths with opposite products cancel
			// exactly after path aggregation.
			{From: "mic", To: "p", Coeff: 5, Delay: 2},
			{From: "p", To: "room", Coeff: 1, Delay: 0},
			{From: "mic", To: "q", Coeff: 5, Delay: 2},
			{From: "q", To: "room", Coeff: -1, Delay: 0},
			// A second cancelled pair built at different levels/delays that
			// nevertheless share the same total delay 1.
			{From: "mic", To: "r", Coeff: 7, Delay: 0},
			{From: "r", To: "room", Coeff: 1, Delay: 1},
			{From: "mic", To: "s", Coeff: -7, Delay: 0},
			{From: "s", To: "room", Coeff: 1, Delay: 1},
		},
		Access: []refmix.Access{{DestinationID: "room", Grants: wideGrant("mic")}},
		Length: 8,
	}
	out := mustRender(t, spec)
	assertMapTrack(t, out, "room", []int64{0, 0, 0, 0, 0, 0, 0, 0}, "exact cancellation")
	assertTrack(t, out["room"], bruteRender(spec, "room", 8, spec.Edges), "brute oracle")

	// Opposite coefficients with DIFFERENT delays do not cancel samplewise;
	// the shifted residual must be preserved exactly.
	shifted := refmix.Spec{
		Sources: []refmix.Source{{ID: "mic", Samples: mic}},
		Edges: []refmix.Edge{
			{From: "mic", To: "room2", Coeff: 1, Delay: 0},
			{From: "mic", To: "room2", Coeff: -1, Delay: 1},
		},
		Access: []refmix.Access{{DestinationID: "room2", Grants: wideGrant("mic")}},
		Length: 6,
	}
	// r[t] = x[t] - x[t-1]; at t=5 the direct tap is silent but the delayed
	// tap still reads x[4] = 5, giving -5.
	want := []int64{1, -3, 5, -7, 9, -5}
	assertMapTrack(t, mustRender(t, shifted), "room2", want, "misaligned opposite taps")
}

func TestSameMicrophoneTwoPathsBlockWholeIdentical(t *testing.T) {
	mic := []int64{7, -3, 5, 11, -2, 9, 4, -8, 6, 1, 13, -5}
	spec := refmix.Spec{
		Sources: []refmix.Source{{ID: "phys-mic", Samples: mic}},
		Edges: []refmix.Edge{
			// Path 1 (multi-level): total delay 1, product coefficient 1.
			{From: "phys-mic", To: "mixA", Coeff: 1, Delay: 1},
			{From: "mixA", To: "ref", Coeff: 1, Delay: 0},
			// Path 2 (three levels): total delay 2, product coefficient 2.
			{From: "phys-mic", To: "mixB", Coeff: 2, Delay: 0},
			{From: "mixB", To: "mixC", Coeff: 1, Delay: 0},
			{From: "mixC", To: "ref", Coeff: 1, Delay: 2},
		},
		Access: []refmix.Access{{DestinationID: "ref", Grants: wideGrant("phys-mic")}},
		Length: 16,
	}

	// Hand-computed oracle: r[t] = x[t-1] + 2*x[t-2].
	want := []int64{0, 7, 11, -1, 21, 20, 5, 22, 0, -10, 13, 15, 21, -10, 0, 0}
	whole := mustRender(t, spec)["ref"]
	assertTrack(t, whole, want, "hand-computed two-path vector")
	assertTrack(t, whole, bruteRender(spec, "ref", 16, spec.Edges), "independent brute oracle")

	// Every block size, including sizes larger than the source and odd
	// boundaries, must reproduce the whole-segment track sample by sample.
	for _, B := range []int{1, 2, 3, 4, 5, 6, 7, 8, 11, 12, 13, 16, 17} {
		br, err := refmix.NewBlockRenderer(spec, B)
		if err != nil {
			t.Fatalf("block size %d: NewBlockRenderer: %v", B, err)
		}
		var got []int64
		cursor := 0
		for cursor < spec.Length {
			n := B
			if rem := spec.Length - cursor; rem < n {
				n = rem // final partial block
			}
			block, err := br.Process(n, nil)
			if err != nil {
				t.Fatalf("block size %d cursor %d: Process: %v", B, cursor, err)
			}
			got = append(got, block["ref"]...)
			cursor += n
		}
		assertTrack(t, got, whole, fmt.Sprintf("chunked Process B=%d", B))
		if br.Cursor() != spec.Length {
			t.Fatalf("B=%d: cursor=%d want %d", B, br.Cursor(), spec.Length)
		}

		// Fixed-block driver with a prefix comparison on the trailing partial.
		br2, err := refmix.NewBlockRenderer(spec, B)
		if err != nil {
			t.Fatalf("block size %d (ProcessBlocks): %v", B, err)
		}
		nb := (spec.Length + B - 1) / B
		merged, err := br2.ProcessBlocks(nb, nil)
		if err != nil {
			t.Fatalf("B=%d ProcessBlocks: %v", B, err)
		}
		assertTrack(t, merged["ref"][:spec.Length], whole, fmt.Sprintf("ProcessBlocks B=%d", B))
	}
}

// ---------------------------------------------------------------------------
// Dual capture/playback permission checks and time-segment interleaving.
// ---------------------------------------------------------------------------

func TestDualTimePermissionChecks(t *testing.T) {
	x := []int64{1, 2, 3, 4, 5, 6, 7, 8}
	mk := func(windows []refmix.Interval) refmix.Spec {
		return refmix.Spec{
			Sources: []refmix.Source{{ID: "mic", Samples: x}},
			Edges:   []refmix.Edge{{From: "mic", To: "room", Coeff: 1, Delay: 2}},
			Access: []refmix.Access{{DestinationID: "room", Grants: []refmix.Grant{
				{SourceID: "mic", Windows: windows},
			}}},
			Length: 8,
		}
	}
	cases := []struct {
		name    string
		windows []refmix.Interval
		want    []int64
	}{
		{
			name:    "wide schedule equals raw delayed mix",
			windows: []refmix.Interval{{Start: 0, End: 64}},
			want:    []int64{0, 0, 1, 2, 3, 4, 5, 6},
		},
		{
			// W=[0,5): capture c=t-2 allowed for c<5, playback t=c+2 must be
			// <5 -> c<3. The sample captured at c=3 is authorized at capture
			// but its playback at t=5 is on the exclusive end boundary.
			name:    "playback boundary cuts late arrival",
			windows: []refmix.Interval{{Start: 0, End: 5}},
			want:    []int64{0, 0, 1, 2, 3, 0, 0, 0},
		},
		{
			// W=[2,6): low capture boundary removes c=0,1; high end is
			// shrunk by the delay on the playback clock.
			name:    "capture start boundary",
			windows: []refmix.Interval{{Start: 2, End: 6}},
			want:    []int64{0, 0, 0, 0, 3, 4, 0, 0},
		},
		{
			// Two segments with a gap bridged by the 2-sample delay:
			// c=1 is captured in [0,2) and played at t=3 inside [3,6);
			// c=3 is both captured and played inside [3,6). Cross-segment
			// journeys pass because each endpoint is independently authorized.
			name:    "interleaved segments bridged by delay",
			windows: []refmix.Interval{{Start: 0, End: 2}, {Start: 3, End: 6}},
			want:    []int64{0, 0, 0, 2, 0, 4, 0, 0},
		},
		{
			// No window covers anything: every contribution is denied even
			// though the graph is connected.
			name:    "empty windows deny all",
			windows: nil,
			want:    []int64{0, 0, 0, 0, 0, 0, 0, 0},
		},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			spec := mk(tc.windows)
			got := mustRender(t, spec)["room"]
			assertTrack(t, got, tc.want, "hand vector")
			assertTrack(t, got, bruteRender(spec, "room", 8, spec.Edges), "brute oracle")

			// Block processing with a boundary inside the segment pattern.
			br, err := refmix.NewBlockRenderer(spec, 3)
			if err != nil {
				t.Fatalf("NewBlockRenderer: %v", err)
			}
			merged, err := br.ProcessBlocks(3, nil) // 9 samples, compare prefix
			if err != nil {
				t.Fatalf("ProcessBlocks: %v", err)
			}
			assertTrack(t, merged["room"][:8], tc.want, "block B=3")
		})
	}
}

func TestMissingGrantDeniesSource(t *testing.T) {
	spec := refmix.Spec{
		Sources: []refmix.Source{{ID: "secret", Samples: []int64{1, 2, 3}}},
		Edges:   []refmix.Edge{{From: "secret", To: "room", Coeff: 1, Delay: 0}},
		// room has an Access entry but no Grant for "secret".
		Access: []refmix.Access{{DestinationID: "room"}},
		Length: 3,
	}
	got := mustRender(t, spec)["room"]
	assertTrack(t, got, []int64{0, 0, 0}, "no grant")
	assertTrack(t, got, bruteRender(spec, "room", 3, spec.Edges), "brute oracle")
}

func TestSameMicTwoPathsPermissionIsPathSensitive(t *testing.T) {
	// The same physical microphone reaches ref via a zero-delay direct path
	// and a 3-sample delayed path. A single permission window is evaluated
	// at the two different playback instants, so the two copies of one source
	// sample can be gated independently.
	mic := []int64{1, 2, 3, 4, 5, 6, 7, 8}
	spec := refmix.Spec{
		Sources: []refmix.Source{{ID: "mic", Samples: mic}},
		Edges: []refmix.Edge{
			{From: "mic", To: "ref", Coeff: 1, Delay: 0},
			{From: "mic", To: "ref", Coeff: 1, Delay: 3},
		},
		Access: []refmix.Access{{DestinationID: "ref", Grants: []refmix.Grant{
			{SourceID: "mic", Windows: []refmix.Interval{{Start: 2, End: 6}}},
		}}},
		Length: 8,
	}
	// Direct path: t in [2,6) -> x[2..5] = 3,4,5,6.
	// Delayed path: c=t-3 must be in [2,6) and t in [2,6) -> only c=2,t=5
	// contributes x[2]=3 at t=5.
	want := []int64{0, 0, 3, 4, 5, 9, 0, 0}
	got := mustRender(t, spec)["ref"]
	assertTrack(t, got, want, "path-sensitive hand vector")
	assertTrack(t, got, bruteRender(spec, "ref", 8, spec.Edges), "brute oracle")
	for _, B := range []int{1, 2, 3, 4, 5, 8} {
		br, err := refmix.NewBlockRenderer(spec, B)
		if err != nil {
			t.Fatalf("B=%d: %v", B, err)
		}
		merged, err := br.ProcessBlocks((spec.Length+B-1)/B, nil)
		if err != nil {
			t.Fatalf("B=%d: %v", B, err)
		}
		assertTrack(t, merged["ref"][:8], want, fmt.Sprintf("permissioned blocks B=%d", B))
	}
}

// ---------------------------------------------------------------------------
// The opening scenario: a venue stops sending samples; delayed connections
// keep a few beats of old sound in the filter/history across blocks.
// ---------------------------------------------------------------------------

func TestVenueExitTailRingsAcrossBlocks(t *testing.T) {
	venue := []int64{10, 20, 30, 40} // venue exits after these four samples
	spec := refmix.Spec{
		Sources: []refmix.Source{{ID: "venue", Samples: venue}},
		Edges:   []refmix.Edge{{From: "venue", To: "bridge", Coeff: 1, Delay: 3}},
		Access:  []refmix.Access{{DestinationID: "bridge", Grants: wideGrant("venue")}},
		Length:  8,
	}
	want := []int64{0, 0, 0, 10, 20, 30, 40, 0}
	got := mustRender(t, spec)["bridge"]
	assertTrack(t, got, want, "tail vector")
	assertTrack(t, got, bruteRender(spec, "bridge", 8, spec.Edges), "brute oracle")

	for _, B := range []int{1, 2, 3, 4} {
		br, err := refmix.NewBlockRenderer(spec, B)
		if err != nil {
			t.Fatalf("B=%d: %v", B, err)
		}
		var chunks [][]int64
		merged := map[string][]int64{}
		for cursor := 0; cursor < spec.Length; {
			n := B
			if rem := spec.Length - cursor; rem < n {
				n = rem
			}
			block, err := br.Process(n, nil)
			if err != nil {
				t.Fatalf("B=%d: %v", B, err)
			}
			chunks = append(chunks, block["bridge"])
			merged["bridge"] = append(merged["bridge"], block["bridge"]...)
			cursor += n
		}
		assertTrack(t, merged["bridge"], want, fmt.Sprintf("tail across blocks B=%d", B))
		// The tail sample x[3]=40 is produced at t=6, strictly after the
		// source stream ended at index 3: filter memory demonstrably rings.
		if chunks[len(chunks)-1] == nil {
			t.Fatalf("B=%d: empty final chunk", B)
		}
	}

	// Automatic horizon ends exactly at len(source)+delay = 7.
	auto, err := refmix.RenderDestination(spec, "bridge", 0)
	if err != nil {
		t.Fatalf("RenderDestination auto: %v", err)
	}
	assertTrack(t, auto, want[:7], "automatic horizon")
}

func TestRevocationSegmentWithDualClock(t *testing.T) {
	// Permission segment [0,4): capture-side revocation at c=4. The dual
	// playback check additionally withholds arrivals at/after t=4, so the
	// one-beat-delayed last authorized capture x[3] (arriving t=4) is not
	// emitted. This pins the exact dual-clock semantics on a revocation.
	spec := refmix.Spec{
		Sources: []refmix.Source{{ID: "v", Samples: []int64{10, 20, 30, 40, 50, 60}}},
		Edges:   []refmix.Edge{{From: "v", To: "d", Coeff: 1, Delay: 1}},
		Access: []refmix.Access{{DestinationID: "d", Grants: []refmix.Grant{
			{SourceID: "v", Windows: []refmix.Interval{{Start: 0, End: 4}}},
		}}},
		Length: 6,
	}
	want := []int64{0, 10, 20, 30, 0, 0}
	got := mustRender(t, spec)["d"]
	assertTrack(t, got, want, "revocation dual clock")
	assertTrack(t, got, bruteRender(spec, "d", 6, spec.Edges), "brute oracle")
}

// ---------------------------------------------------------------------------
// Connection switching at block boundaries, with an independent switched
// oracle that evaluates each block's own edge set on absolute time.
// ---------------------------------------------------------------------------

func TestConnectionSwitchAtBlockBoundary(t *testing.T) {
	B := 4
	x := []int64{1, 2, 3, 4, 5, 6, 7, 8}
	spec := refmix.Spec{
		Sources: []refmix.Source{{ID: "mic", Samples: x}},
		Edges:   []refmix.Edge{{From: "mic", To: "room", Coeff: 1, Delay: 0}},
		Access: []refmix.Access{{DestinationID: "room", Grants: []refmix.Grant{
			{SourceID: "mic", Windows: []refmix.Interval{{Start: 0, End: 64}}},
		}}},
		Length: 8,
	}
	edgeSets := [][]refmix.Edge{
		{{From: "mic", To: "room", Coeff: 1, Delay: 0}},
		{{From: "mic", To: "room", Coeff: 1, Delay: 2}}, // new delayed route reads pre-boundary history
	}
	br, err := refmix.NewBlockRenderer(spec, B)
	if err != nil {
		t.Fatalf("NewBlockRenderer: %v", err)
	}
	got, err := br.ProcessBlocks(2, edgeSets)
	if err != nil {
		t.Fatalf("ProcessBlocks: %v", err)
	}
	want := []int64{1, 2, 3, 4, 3, 4, 5, 6}
	assertTrack(t, got["room"], want, "switch direct -> delayed")

	var oracle []int64
	for k, es := range edgeSets {
		oracle = append(oracle, bruteRange(spec, "room", es, k*B, B)...)
	}
	assertTrack(t, got["room"], oracle, "switched brute oracle")
	if br.Cursor() != 8 {
		t.Fatalf("cursor = %d, want 8", br.Cursor())
	}

	// Switching to an explicit empty connection set silences the destination
	// for the new block; a nil entry would instead keep the active set.
	br2, err := refmix.NewBlockRenderer(spec, B)
	if err != nil {
		t.Fatalf("NewBlockRenderer2: %v", err)
	}
	removed := [][]refmix.Edge{
		{{From: "mic", To: "room", Coeff: 1, Delay: 0}},
		{}, // non-nil empty slice: switch to no connections
	}
	got2, err := br2.ProcessBlocks(2, removed)
	if err != nil {
		t.Fatalf("ProcessBlocks remove: %v", err)
	}
	assertTrack(t, got2["room"], []int64{1, 2, 3, 4, 0, 0, 0, 0}, "switch to empty")
}

func TestProcessAllWithFinalPartialBlock(t *testing.T) {
	spec := refmix.Spec{
		Sources: []refmix.Source{{ID: "mic", Samples: []int64{1, 2, 3, 4, 5, 6, 7, 8, 9, 10}}},
		Edges:   []refmix.Edge{{From: "mic", To: "room", Coeff: 1, Delay: 2}},
		Access:  []refmix.Access{{DestinationID: "room", Grants: wideGrant("mic")}},
		Length:  11, // not a multiple of block size 4
	}
	want := mustRender(t, spec)["room"]
	br, err := refmix.NewBlockRenderer(spec, 4)
	if err != nil {
		t.Fatalf("NewBlockRenderer: %v", err)
	}
	got, err := br.ProcessAll()
	if err != nil {
		t.Fatalf("ProcessAll: %v", err)
	}
	assertTrack(t, got["room"], want, "ProcessAll partial tail")
	if len(got["room"]) != 11 {
		t.Fatalf("length = %d, want 11", len(got["room"]))
	}
}

func TestMultipleDestinationsInterleavedInBlocks(t *testing.T) {
	spec := refmix.Spec{
		Sources: []refmix.Source{
			{ID: "a", Samples: []int64{1, 2, 3, 4, 5, 6, 7, 8}},
			{ID: "b", Samples: []int64{10, 20, 30, 40, 50, 60, 70, 80}},
		},
		Edges: []refmix.Edge{
			{From: "a", To: "d1", Coeff: 1, Delay: 0},
			{From: "b", To: "d2", Coeff: 1, Delay: 0},
			{From: "b", To: "d2", Coeff: -1, Delay: 2},
		},
		Access: []refmix.Access{
			{DestinationID: "d1", Grants: []refmix.Grant{{SourceID: "a", Windows: []refmix.Interval{{0, 8}}}}},
			{DestinationID: "d2", Grants: []refmix.Grant{{SourceID: "b", Windows: []refmix.Interval{{1, 7}}}}},
		},
		Length: 8,
	}
	whole := mustRender(t, spec)
	B := 3
	br, err := refmix.NewBlockRenderer(spec, B)
	if err != nil {
		t.Fatalf("NewBlockRenderer: %v", err)
	}
	merged, err := br.ProcessBlocks(3, nil) // 9 samples, prefix 8
	if err != nil {
		t.Fatalf("ProcessBlocks: %v", err)
	}
	for _, d := range []string{"d1", "d2"} {
		assertTrack(t, merged[d][:8], whole[d], fmt.Sprintf("interleaved %s", d))
		assertTrack(t, whole[d], bruteRender(spec, d, 8, spec.Edges), fmt.Sprintf("brute %s", d))
	}
}

// ---------------------------------------------------------------------------
// Deterministic randomized property tests over many synthetic DAGs.
// ---------------------------------------------------------------------------

// randomDAG builds a forward-only (hence acyclic) edge set over ordered node
// IDs [sources..., mixers..., destinations...].
func randomDAG(rng *rand.Rand, sourceIDs, mixerIDs, destIDs []string) []refmix.Edge {
	ids := append(append([]string{}, sourceIDs...), mixerIDs...)
	ids = append(ids, destIDs...)
	ns := len(sourceIDs)
	choices := []int64{-4, -3, -2, -1, 1, 2, 3, 4}
	var edges []refmix.Edge
	add := func() {
		fromIdx := rng.Intn(len(ids) - 1)
		minTo := ns
		if fromIdx >= ns {
			minTo = fromIdx + 1
		}
		if minTo >= len(ids) {
			return
		}
		toIdx := minTo + rng.Intn(len(ids)-minTo)
		edges = append(edges, refmix.Edge{
			From:  ids[fromIdx],
			To:    ids[toIdx],
			Coeff: choices[rng.Intn(len(choices))],
			Delay: rng.Intn(5),
		})
	}
	for i := 0; i < 4+rng.Intn(8); i++ {
		add()
	}
	// Guarantee every destination receives at least one direct connection.
	for _, d := range destIDs {
		fromIdx := rng.Intn(ns + len(mixerIDs))
		sign := int64(1)
		if rng.Intn(2) == 0 {
			sign = -1
		}
		edges = append(edges, refmix.Edge{
			From:  ids[fromIdx],
			To:    d,
			Coeff: sign * int64(1+rng.Intn(3)),
			Delay: rng.Intn(4),
		})
	}
	return edges
}

func randomSpec(rng *rand.Rand, length int) refmix.Spec {
	ns := 2 + rng.Intn(3)
	nm := 1 + rng.Intn(3)
	nd := 1 + rng.Intn(2)
	sourceIDs := make([]string, ns)
	sources := make([]refmix.Source, ns)
	for i := range sources {
		id := fmt.Sprintf("s%d", i)
		sourceIDs[i] = id
		n := 6 + rng.Intn(10)
		samples := make([]int64, n)
		for j := range samples {
			samples[j] = int64(rng.Intn(9) - 4)
		}
		sources[i] = refmix.Source{ID: id, Samples: samples}
	}
	mixerIDs := make([]string, nm)
	for i := range mixerIDs {
		mixerIDs[i] = fmt.Sprintf("m%d", i)
	}
	destIDs := make([]string, nd)
	for i := range destIDs {
		destIDs[i] = fmt.Sprintf("d%d", i)
	}
	edges := randomDAG(rng, sourceIDs, mixerIDs, destIDs)
	access := make([]refmix.Access, nd)
	for di, d := range destIDs {
		var grants []refmix.Grant
		for _, sid := range sourceIDs {
			if rng.Float64() < 0.8 {
				var windows []refmix.Interval
				for w := 0; w < 1+rng.Intn(3); w++ {
					start := rng.Intn(length + 4)
					end := start + 1 + rng.Intn(8)
					if end > length+8 {
						end = length + 8
					}
					windows = append(windows, refmix.Interval{Start: start, End: end})
				}
				grants = append(grants, refmix.Grant{SourceID: sid, Windows: windows})
			}
		}
		access[di] = refmix.Access{DestinationID: d, Grants: grants}
	}
	return refmix.Spec{Sources: sources, Edges: edges, Access: access, Length: length}
}

func TestRandomizedRenderMatchesBrute(t *testing.T) {
	rng := rand.New(rand.NewSource(20261206))
	for iter := 0; iter < 300; iter++ {
		length := 1 + rng.Intn(40)
		spec := randomSpec(rng, length)
		out, err := refmix.Render(spec)
		if err != nil {
			t.Fatalf("iter %d Render: %v\n spec=%+v", iter, err, spec)
		}
		for _, a := range spec.Access {
			d := a.DestinationID
			want := bruteRender(spec, d, length, spec.Edges)
			got, ok := out[d]
			if !ok {
				t.Fatalf("iter %d dest %s missing", iter, d)
			}
			if !reflect.DeepEqual(got, want) {
				t.Fatalf("iter %d dest %s Render vs brute mismatch\n got=%v\nwant=%v\n spec=%+v",
					iter, d, got, want, spec)
			}
		}
	}
}

func TestRandomizedBlockMatchesWhole(t *testing.T) {
	rng := rand.New(rand.NewSource(424242))
	for iter := 0; iter < 300; iter++ {
		length := 1 + rng.Intn(48)
		spec := randomSpec(rng, length)
		whole := mustRender(t, spec)
		B := 1 + rng.Intn(7)
		br, err := refmix.NewBlockRenderer(spec, B)
		if err != nil {
			t.Fatalf("iter %d NewBlockRenderer B=%d: %v", iter, B, err)
		}
		// Chunk with a final partial block, exactly like a live caller.
		merged := make(map[string][]int64)
		cursor := 0
		for cursor < length {
			n := B
			if rem := length - cursor; rem < n {
				n = rem
			}
			block, err := br.Process(n, nil)
			if err != nil {
				t.Fatalf("iter %d cursor %d: %v", iter, cursor, err)
			}
			for d, tr := range block {
				merged[d] = append(merged[d], tr...)
			}
			cursor += n
		}
		for _, a := range spec.Access {
			d := a.DestinationID
			assertTrack(t, merged[d], whole[d], fmt.Sprintf("iter %d B=%d dest %s", iter, B, d))
			want := bruteRender(spec, d, length, spec.Edges)
			assertTrack(t, merged[d], want, fmt.Sprintf("iter %d B=%d dest %s brute", iter, B, d))
		}
	}
}

func TestRandomizedSwitchingMatchesSwitchedBrute(t *testing.T) {
	rng := rand.New(rand.NewSource(7777))
	for iter := 0; iter < 120; iter++ {
		ns := 2 + rng.Intn(2)
		nm := 1 + rng.Intn(3)
		nd := 1 + rng.Intn(2)
		sourceIDs := make([]string, ns)
		sources := make([]refmix.Source, ns)
		B := 1 + rng.Intn(5)
		K := 2 + rng.Intn(4)
		length := K * B
		for i := range sources {
			id := fmt.Sprintf("s%d", i)
			sourceIDs[i] = id
			n := length + 4 + rng.Intn(8)
			samples := make([]int64, n)
			for j := range samples {
				samples[j] = int64(rng.Intn(7) - 3)
			}
			sources[i] = refmix.Source{ID: id, Samples: samples}
		}
		mixerIDs := make([]string, nm)
		for i := range mixerIDs {
			mixerIDs[i] = fmt.Sprintf("m%d", i)
		}
		destIDs := make([]string, nd)
		for i := range destIDs {
			destIDs[i] = fmt.Sprintf("d%d", i)
		}
		access := make([]refmix.Access, nd)
		for di, d := range destIDs {
			var grants []refmix.Grant
			for _, sid := range sourceIDs {
				// Broad segments with occasional cuts so both gates are live.
				wins := []refmix.Interval{{Start: 0, End: length + 6}}
				if rng.Float64() < 0.5 {
					wins = append(wins, refmix.Interval{Start: rng.Intn(length), End: length + 6})
				}
				grants = append(grants, refmix.Grant{SourceID: sid, Windows: wins})
			}
			access[di] = refmix.Access{DestinationID: d, Grants: grants}
		}
		edgeSets := make([][]refmix.Edge, K)
		for k := range edgeSets {
			edgeSets[k] = randomDAG(rng, sourceIDs, mixerIDs, destIDs)
		}
		spec := refmix.Spec{
			Sources: sources, Edges: edgeSets[0], Access: access, Length: length,
		}
		br, err := refmix.NewBlockRenderer(spec, B)
		if err != nil {
			t.Fatalf("iter %d: NewBlockRenderer: %v", iter, err)
		}
		got, err := br.ProcessBlocks(K, edgeSets)
		if err != nil {
			t.Fatalf("iter %d ProcessBlocks: %v", iter, err)
		}
		if br.Cursor() != length {
			t.Fatalf("iter %d cursor %d want %d", iter, br.Cursor(), length)
		}
		for _, d := range destIDs {
			var want []int64
			for k := 0; k < K; k++ {
				want = append(want, bruteRange(spec, d, edgeSets[k], k*B, B)...)
			}
			assertTrack(t, got[d], want, fmt.Sprintf("switch iter %d B=%d K=%d dest %s", iter, B, K, d))
		}
	}
}

// ---------------------------------------------------------------------------
// Validation and error handling.
// ---------------------------------------------------------------------------

func TestValidationErrors(t *testing.T) {
	goodSource := func() []refmix.Source {
		return []refmix.Source{{ID: "s", Samples: []int64{1}}}
	}
	tests := []struct {
		name string
		spec refmix.Spec
	}{
		{
			name: "cycle",
			spec: refmix.Spec{
				Sources: goodSource(),
				Edges: []refmix.Edge{
					{From: "m1", To: "m2", Coeff: 1, Delay: 0},
					{From: "m2", To: "m1", Coeff: 1, Delay: 0},
					{From: "s", To: "d", Coeff: 1, Delay: 0},
				},
				Access: wideAccess("d"),
			},
		},
		{
			name: "negative delay",
			spec: refmix.Spec{
				Sources: goodSource(),
				Edges:   []refmix.Edge{{From: "s", To: "d", Coeff: 1, Delay: -1}},
				Access:  wideAccess("d"),
			},
		},
		{
			name: "duplicate source id",
			spec: refmix.Spec{
				Sources: []refmix.Source{{ID: "s", Samples: []int64{1}}, {ID: "s", Samples: []int64{2}}},
				Edges:   []refmix.Edge{{From: "s", To: "d", Coeff: 1, Delay: 0}},
				Access:  wideAccess("d"),
			},
		},
		{
			name: "grant references unknown source",
			spec: refmix.Spec{
				Sources: goodSource(),
				Edges:   []refmix.Edge{{From: "s", To: "d", Coeff: 1, Delay: 0}},
				Access: []refmix.Access{{DestinationID: "d", Grants: []refmix.Grant{
					{SourceID: "ghost", Windows: []refmix.Interval{{0, 2}}},
				}}},
			},
		},
		{
			name: "edge targets a source node",
			spec: refmix.Spec{
				Sources: []refmix.Source{{ID: "s", Samples: []int64{1}}, {ID: "s2", Samples: []int64{1}}},
				Edges: []refmix.Edge{
					{From: "d", To: "s", Coeff: 1, Delay: 0},
					{From: "s2", To: "d", Coeff: 1, Delay: 0},
				},
				Access: wideAccess("d"),
			},
		},
		{
			name: "empty window",
			spec: refmix.Spec{
				Sources: goodSource(),
				Edges:   []refmix.Edge{{From: "s", To: "d", Coeff: 1, Delay: 0}},
				Access: []refmix.Access{{DestinationID: "d", Grants: []refmix.Grant{
					{SourceID: "s", Windows: []refmix.Interval{{Start: 3, End: 3}}},
				}}},
			},
		},
		{
			name: "negative length",
			spec: refmix.Spec{
				Sources: goodSource(),
				Edges:   []refmix.Edge{{From: "s", To: "d", Coeff: 1, Delay: 0}},
				Access:  wideAccess("d"),
				Length:  -1,
			},
		},
	}
	for _, tc := range tests {
		t.Run(tc.name+"/Render", func(t *testing.T) {
			_, err := refmix.Render(tc.spec)
			if err == nil {
				t.Fatalf("expected validation error, got nil")
			}
			if !errors.Is(err, refmix.ErrInvalidSpec) {
				t.Fatalf("error %v does not wrap ErrInvalidSpec", err)
			}
		})
		t.Run(tc.name+"/Block", func(t *testing.T) {
			_, err := refmix.NewBlockRenderer(tc.spec, 2)
			if err == nil {
				t.Fatalf("expected validation error, got nil")
			}
			if !errors.Is(err, refmix.ErrInvalidSpec) {
				t.Fatalf("error %v does not wrap ErrInvalidSpec", err)
			}
		})
	}

	if _, err := refmix.NewBlockRenderer(refmix.Spec{}, 0); !errors.Is(err, refmix.ErrInvalidSpec) {
		t.Fatalf("blockSize 0: err=%v, want ErrInvalidSpec", err)
	}
	br, err := refmix.NewBlockRenderer(refmix.Spec{
		Sources: goodSource(),
		Edges:   []refmix.Edge{{From: "s", To: "d", Coeff: 1, Delay: 0}},
		Access:  wideAccess("d"),
	}, 2)
	if err != nil {
		t.Fatalf("NewBlockRenderer: %v", err)
	}
	if _, err := br.Process(0, nil); !errors.Is(err, refmix.ErrInvalidSpec) {
		t.Fatalf("Process(0): err=%v, want ErrInvalidSpec", err)
	}
	if _, err := refmix.RenderDestination(refmix.Spec{}, "nope", 1); !errors.Is(err, refmix.ErrInvalidSpec) {
		t.Fatalf("unknown destination: err=%v", err)
	}
	if _, err := refmix.RenderDestination(refmix.Spec{
		Sources: goodSource(), Access: wideAccess("d"),
	}, "d", -2); !errors.Is(err, refmix.ErrInvalidSpec) {
		t.Fatalf("negative RenderDestination length: err=%v", err)
	}
}

func TestSwitchedInvalidGraphErrorsAndKeepsState(t *testing.T) {
	spec := refmix.Spec{
		Sources: []refmix.Source{{ID: "s", Samples: []int64{1, 2, 3, 4}}},
		Edges:   []refmix.Edge{{From: "s", To: "d", Coeff: 1, Delay: 0}},
		Access:  wideAccess("d"),
		Length:  8,
	}
	br, err := refmix.NewBlockRenderer(spec, 2)
	if err != nil {
		t.Fatalf("NewBlockRenderer: %v", err)
	}
	if _, err := br.ProcessBlock(nil); err != nil {
		t.Fatalf("first block: %v", err)
	}
	bad := []refmix.Edge{
		{From: "m1", To: "m2", Coeff: 1, Delay: 0},
		{From: "m2", To: "m1", Coeff: 1, Delay: 0},
	}
	if _, err := br.ProcessBlock(bad); !errors.Is(err, refmix.ErrInvalidSpec) {
		t.Fatalf("switch to cycle: err=%v, want ErrInvalidSpec", err)
	}
	// Failed switch must not advance the cursor or corrupt the active graph.
	if br.Cursor() != 2 {
		t.Fatalf("cursor after failed switch = %d, want 2", br.Cursor())
	}
	block, err := br.ProcessBlock(nil) // keeps original direct graph
	if err != nil {
		t.Fatalf("block after failed switch: %v", err)
	}
	assertTrack(t, block["d"], []int64{3, 4}, "state preserved after failed switch")
}

func TestConcatBlocksHelper(t *testing.T) {
	blocks := []map[string][]int64{
		{"a": {1, 2}, "b": {9}},
		{"a": {3, 4}, "b": {8}},
	}
	merged := refmix.ConcatBlocks(blocks)
	assertTrack(t, merged["a"], []int64{1, 2, 3, 4}, "concat a")
	assertTrack(t, merged["b"], []int64{9, 8}, "concat b")
	if len(refmix.ConcatBlocks(nil)) != 0 {
		t.Fatalf("ConcatBlocks(nil) must be empty")
	}
}

func TestProcessAllAutoHorizon(t *testing.T) {
	spec := refmix.Spec{
		Sources: []refmix.Source{{ID: "venue", Samples: []int64{10, 20, 30, 40}}},
		Edges:   []refmix.Edge{{From: "venue", To: "bridge", Coeff: 1, Delay: 3}},
		Access:  []refmix.Access{{DestinationID: "bridge", Grants: wideGrant("venue")}},
		// Length intentionally zero: both Render and ProcessAll derive the
		// horizon len(source)+maxDelay = 7.
	}
	whole, err := refmix.Render(spec)
	if err != nil {
		t.Fatalf("Render auto: %v", err)
	}
	if len(whole["bridge"]) != 7 {
		t.Fatalf("Render auto length = %d, want 7", len(whole["bridge"]))
	}
	for _, B := range []int{1, 2, 3} {
		br, err := refmix.NewBlockRenderer(spec, B)
		if err != nil {
			t.Fatalf("B=%d: %v", B, err)
		}
		got, err := br.ProcessAll()
		if err != nil {
			t.Fatalf("B=%d ProcessAll: %v", B, err)
		}
		assertTrack(t, got["bridge"], whole["bridge"], fmt.Sprintf("ProcessAll auto B=%d", B))
	}
}

func TestProcessBlocksArgumentErrors(t *testing.T) {
	spec := refmix.Spec{
		Sources: []refmix.Source{{ID: "s", Samples: []int64{1, 2}}},
		Edges:   []refmix.Edge{{From: "s", To: "d", Coeff: 1, Delay: 0}},
		Access:  wideAccess("d"),
	}
	br, err := refmix.NewBlockRenderer(spec, 2)
	if err != nil {
		t.Fatalf("NewBlockRenderer: %v", err)
	}
	if _, err := br.ProcessBlocks(-1, nil); !errors.Is(err, refmix.ErrInvalidSpec) {
		t.Fatalf("count=-1: err=%v", err)
	}
	if _, err := br.ProcessBlocks(1, [][]refmix.Edge{nil, nil}); !errors.Is(err, refmix.ErrInvalidSpec) {
		t.Fatalf("too many edge sets: err=%v", err)
	}
}

func TestNegativeWindowStartRejected(t *testing.T) {
	spec := refmix.Spec{
		Sources: []refmix.Source{{ID: "s", Samples: []int64{1}}},
		Edges:   []refmix.Edge{{From: "s", To: "d", Coeff: 1, Delay: 0}},
		Access: []refmix.Access{{DestinationID: "d", Grants: []refmix.Grant{
			{SourceID: "s", Windows: []refmix.Interval{{Start: -1, End: 2}}},
		}}},
	}
	if _, err := refmix.Render(spec); !errors.Is(err, refmix.ErrInvalidSpec) {
		t.Fatalf("negative window start: err=%v, want ErrInvalidSpec", err)
	}
}

func TestEmptyEdgeEndpointRejected(t *testing.T) {
	spec := refmix.Spec{
		Sources: []refmix.Source{{ID: "s", Samples: []int64{1}}},
		Edges:   []refmix.Edge{{From: "s", To: "", Coeff: 1, Delay: 0}},
		Access:  []refmix.Access{{DestinationID: "d", Grants: wideGrant("s")}},
	}
	if _, err := refmix.Render(spec); !errors.Is(err, refmix.ErrInvalidSpec) {
		t.Fatalf("empty edge endpoint: err=%v, want ErrInvalidSpec", err)
	}
}

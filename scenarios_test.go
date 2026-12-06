package committer_test

import (
	"bytes"
	"encoding/json"
	"os"
	"path/filepath"
	"testing"

	"buscommitter"
)

// TestTestdataScenarios replays every synthetic JSON scenario shipped under
// testdata through the public Script API and checks the headline outcomes.
// These same files drive the cmd/busreplay CLI documented in the README.
func TestTestdataScenarios_ReplayAndExpectations(t *testing.T) {
	paths, err := filepath.Glob(filepath.Join("testdata", "*.json"))
	if err != nil {
		t.Fatalf("glob testdata: %v", err)
	}
	if len(paths) == 0 {
		t.Fatal("no testdata scenarios found")
	}

	for _, path := range paths {
		path := path
		t.Run(filepath.Base(path), func(t *testing.T) {
			raw, err := os.ReadFile(path)
			if err != nil {
				t.Fatalf("read %s: %v", path, err)
			}
			var script committer.Script
			if err := json.Unmarshal(raw, &script); err != nil {
				t.Fatalf("parse %s: %v", path, err)
			}
			rep, err := committer.RunScript(script)
			if err != nil {
				t.Fatalf("RunScript %s: %v", path, err)
			}
			res := rep.Result

			switch script.Name {
			case "ordering-and-peripheral-side-effects":
				equalU64(t, commitSeqs(res), []uint64{1, 2, 3, 4})
				if res.FirstException != nil {
					t.Fatalf("unexpected exception: %+v", res.FirstException)
				}
				if len(res.Peripherals) != 2 {
					t.Fatalf("want 2 peripheral records, got %d", len(res.Peripherals))
				}
				if res.Peripherals[0].Kind != committer.PeriphWrite || res.Peripherals[0].Seq != 2 {
					t.Fatalf("first peripheral must be write seq2: %+v", res.Peripherals[0])
				}
				if res.Peripherals[1].Kind != committer.PeriphRead || res.Peripherals[1].Seq != 3 {
					t.Fatalf("second peripheral must be read seq3: %+v", res.Peripherals[1])
				}
				if res.Registers["r1"] != 0 {
					t.Fatalf("r1 should be cleared by periph read, got %d", res.Registers["r1"])
				}
				if res.Device[256] != 170 {
					t.Fatalf("device[0x100] = %d, want 170", res.Device[256])
				}
				if res.Device[32] != 85 {
					t.Fatalf("device[0x20] = %d, want 85", res.Device[32])
				}

			case "younger-fault-branch-flush-slot-reuse-stale-response":
				equalU64(t, commitSeqs(res), []uint64{1, 2, 4, 5, 6})
				equalU64(t, flushSeqs(res), []uint64{3})
				if res.FirstException != nil {
					t.Fatalf("early younger fault must be suppressed by redirect: %+v", res.FirstException)
				}
				if len(res.Flushed) == 1 && res.Flushed[0].DiscardedFault == nil {
					t.Fatal("flushed seq3 must retain its early fault")
				}
				var staleGen, staleFlush int
				for _, ig := range res.Ignored {
					switch ig.Reason {
					case committer.IgnoreStaleGeneration:
						staleGen++
					case committer.IgnoreStaleFlush:
						staleFlush++
					}
				}
				if staleGen != 1 || staleFlush != 1 {
					t.Fatalf("stale events: generation=%d flush=%d, want 1/1; all=%+v",
						staleGen, staleFlush, res.Ignored)
				}
				if res.CommittedCount != 5 || res.FlushedCount != 1 {
					t.Fatalf("counts committed=%d flushed=%d", res.CommittedCount, res.FlushedCount)
				}

			default:
				t.Fatalf("unhandled scenario name %q; add explicit expectations", script.Name)
			}
		})
	}
}

// The same script replayed twice must produce byte-identical JSON results:
// the replay is deterministic and independent of map iteration or scheduling.
func TestRunScript_DeterministicJSON(t *testing.T) {
	raw, err := os.ReadFile(filepath.Join("testdata", "fault_path_slot_reuse.json"))
	if err != nil {
		t.Fatal(err)
	}
	var script committer.Script
	if err := json.Unmarshal(raw, &script); err != nil {
		t.Fatal(err)
	}

	run := func() []byte {
		rep, err := committer.RunScript(script)
		if err != nil {
			t.Fatalf("RunScript: %v", err)
		}
		b, err := json.Marshal(rep.Result)
		if err != nil {
			t.Fatalf("marshal result: %v", err)
		}
		return b
	}
	if !bytes.Equal(run(), run()) {
		t.Fatal("two replays of the same script produced different results")
	}
}

# label_projection — deterministic augmentation geometry for interval labels

Given a sample's **original time base**, a **stretch plan**, a **retained
window** (the random crop), **padding**, and a **frame alignment rule**, this
module computes exactly where the original interval labels land in the
augmented frame grid, and which output frames are padding rather than signal.

It is geometry only: no audio is loaded, resampled or synthesised. Every
number is an exact rational, so boundary decisions are reproducible.

## Why exact rationals

All times are `fractions.Fraction` seconds; there is no floating point in the
geometry. A label that ends *exactly* on a frame edge is therefore classified
identically on every run and platform, which float seconds cannot guarantee.
Floats are accepted as *input* convenience and are interpreted through their
shortest decimal representation (`0.25` → `1/4`), not the nearest binary
double.

## Model

Source time → augmented time is piecewise affine:

* the retained window `[window_start_s, window_end_s)` is the crop;
* inside it, `StretchSegment`s give constant speed `v` (a segment of source
  duration `d` occupies `d / v` seconds; `v = 2` halves it);
* source regions in the window not covered by a segment keep speed `1.0`;
* `lead_pad_s` / `tail_pad_s` are inserted around the stretched signal in the
  output timeline.

Output frame `k` on an `AlignmentRule` grid covers
`[origin + k/fr, origin + (k+1)/fr)`.

## Public API

```python
from fractions import Fraction as F
from label_projection import (
    Sample, Label, StretchSegment, AugmentPlan, AlignmentRule,
    make_plan, make_plans, derive_seed,
    augment_sample, to_frames, project_sample, project_batch,
)
```

Inputs (all frozen dataclasses, validated on construction):

| Type | Fields | Meaning |
| --- | --- | --- |
| `Sample` | `sample_rate_hz: int`, `num_native_samples: int`, `name: str = ""` | source waveform in **its own** time base; duration `num/sr` exactly |
| `Label` | `label_id: Hashable`, `start_s`, `end_s` | half-open source interval `[start, end)`; positive extent |
| `StretchSegment` | `src_start_s`, `src_end_s`, `speed` | constant speed over a source region; must lie in the window, segments must not overlap |
| `AugmentPlan` | `seed: int`, `window_start_s`, `window_end_s`, `lead_pad_s = 0`, `tail_pad_s = 0`, `segments = ()` | one concrete augmentation |
| `AlignmentRule` | `frame_rate_hz: int`, `grid_origin_s = 0` (`0 <= origin < 1/fr`), `num_frames: int \| None`, `edge_policy = "overlap"` | output frame grid; may pad the grid beyond the signal |

Functions:

* `augment_sample(sample, plan, labels=()) -> SampleAugmentation` — stage 1,
  entirely in the sample's own time base. The result exposes `pieces`
  (the affine segments), `signal_start_s` / `signal_end_s` /
  `output_duration_s`, `source_to_output(t)`, and a `ProjectedLabel` per
  label.
* `to_frames(augmentation, alignment) -> ProjectionResult` — stage 2,
  converts exact times to frame indices and derives masks.
* `project_sample(sample, plan, labels=(), alignment=None) -> ProjectionResult`
  — both stages; if `alignment` is omitted the sample's **own rate** is the
  output grid.
* `project_batch(items, alignment) -> list[ProjectionResult]` — `items` is
  `(sample, plan, labels)` triples; every sample is processed in its own time
  base first and only the final step uses the shared `alignment`. Input order
  is preserved.
* `make_plan(sample, *, seed, crop_duration_s=None, crop_duration_range_s=None,
  lead_pad_range_s=(0,0), tail_pad_range_s=(0,0), num_segments=0,
  speed_range=(1,1)) -> AugmentPlan` — seeded, reproducible plan. All drawn
  times land on a 1 µs grid and speeds on a 1 milli-speed grid, so plans are
  exact and directly comparable.
* `make_plans(samples, seeds, **kwargs)` — one plan per `(sample, seed)`.
* `derive_seed(base_seed, index) -> int` — independent per-augmentation seed
  from a SHA-256 counter; use it to expand “one sample, N repetitions”.

### `ProjectedLabel` — narrowed / truncated labels

The original source interval is **always** preserved:

* `clipped_head` / `clipped_tail` — the window cut that end of the label;
* `narrowed` — the label was cut but part was kept;
* `retained_start_s` / `retained_end_s` — the part of the source that survived
  the crop (before stretching);
* `augmented_start_s` / `augmented_end_s` — its position in the output
  timeline (seconds);
* `dropped` — the label fell wholly outside the window. Its source interval is
  still reported; it owns no frames.

### `ProjectionResult` — frames and masks

* `labels: tuple[FrameLabel, ...]` — each has `frames: tuple[int, ...]`,
  `grid_clipped`, and pass-throughs of the projected fields.
* `padding_mask[k]` — frame is padding (outside the signal span).
* `loss_mask[k]` — frame is fully inside the signal: usable for training loss.
* `partial_mask[k]` — frame straddles the signal/padding boundary; excluded
  from the loss but not counted as padding. The three masks partition the
  grid exactly (asserted in the tests).
* `regions[k]` — `"lead_pad" | "signal" | "tail_pad"` for diagnostics.
* helpers: `frames_for(id)`, `label_mask(id)`, `union_label_mask()`,
  `frame_interval(k)`, `num_frames`, `padding_frame_count`,
  `loss_frame_count`, `partial_frame_count`.

Padding is *never* encoded in the label space: it is only in the masks.

## Frame edge semantics

* `edge_policy="overlap"` (default): a frame is labelled if it has
  **positive-duration** overlap with the label. A label ending exactly on an
  edge does not touch the next frame; a 1 µs label straddling an edge touches
  two. Every positive-length label occupies ≥ 1 frame.
* `edge_policy="center"`: a frame is labelled iff its centre lies in
  `[start, end)`. A sub-frame label can occupy zero frames.

Labels are clipped to the frame grid; a label partly before the grid origin or
past the last frame sets `grid_clipped=True` and keeps only on-grid frames.

## Determinism

* `AugmentPlan` is a pure value object: equal inputs → equal plans → equal
  results. Re-projecting the same `(sample, plan, labels, alignment)` returns
  an equal `ProjectionResult` (tests compare field-by-field, not identity).
* Seeded draws come from a SHA-256 counter stream (`sha256(seed || counter)`)
  with rejection sampling, **not** from `random.Random`'s `randrange`/`sample`
  or its string-seeding, whose mapping is an interpreter implementation
  detail. Consequently the same seed gives the same plan on any Python 3.11+
  interpreter; `tests/test_determinism.py` pins golden values.
* `derive_seed` is likewise SHA-256 based, so repeat-augmentation indices
  (`derive_seed(base, 0..N-1)`) are stable and uncorrelated.

## Running the tests

Python 3.11.6, standard library only (no third-party packages, no installs).

```sh
python3 -m unittest discover -s tests -v
```

104 tests across seven modules: `test_geometry`, `test_frames`, `test_masks`,
`test_determinism`, `test_properties`, `test_edge_cases`, `test_integration`.
Every test imports the package by path (via `tests/support.py`), so the suite
runs from the repo root with no installation step.

## What is verified (and how)

All assertions are executed by the suite above; the table maps each
requirement to the tests that pin it.

| Requirement | Where |
| --- | --- |
| Identity mapping of labels on an untouched sample | `test_geometry.IdentityGeometryTest` |
| Uniform and piecewise-constant speed maps, boundary continuity | `test_geometry.StretchMappingTest` |
| Head/tail narrowing preserves the full source interval; exact-edge labels are not "narrowed"; wholly-outside labels are dropped with source kept | `test_geometry.WindowTruncationTest` |
| Truncate-then-stretch ordering | `test_geometry.NarrowedStretchInteractionTest` |
| 1 µs labels on/inside/across frame edges; exact frame-width label | `test_frames.TinyLabelBoundaryTest` |
| `center` vs `overlap` disagreement on sub-frame labels | `test_frames.TinyLabelBoundaryTest.test_center_policy_*` |
| Brute-force cross-check of frame assignment (both policies, ~300 intervals each) | `test_frames.TinyLabelBoundaryTest.test_brute_force_*`, `test_edge_cases.CenterPolicyCrossCheckTest` |
| Padding on both sides, partial boundary frames, grid padding beyond the signal, non-zero grid origin | `test_frames.PaddingMaskTest` |
| Masks partition every frame exactly; labels never overlap padding | `test_frames.PaddingMaskTest`, `test_properties`, `test_integration` |
| Mixed sample rates: per-sample native time base, then one shared grid; native-frame labels depend on the owning rate; batch order/validation | `test_frames.MixedRateBatchTest` |
| Repeat augmentation / rebuilt plans are bit-identical; golden digests | `test_determinism` |
| Randomised plans cross-checked against an independent reference map (200 cases) | `test_properties.RandomGeometryPropertyTest` |
| Signals shorter than a frame, 1 µs residuals, very slow speeds, odd rates (44.1 kHz), fine grids | `test_edge_cases` |
| End-to-end padded + stretched crops with tiny boundary labels | `test_integration` |

Scope honestly **not** covered: no audio I/O, resampling, or sample-level
waveform alignment; the module reasons about time intervals only. Frame
quantisation is exactly specified, but it does not model filter delay or
codec offsets. The randomised property tests use fixed seeds, so they are
reproducible but are not an exhaustive proof over all rational inputs.

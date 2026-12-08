// Deterministic 32-seek drag plan.
// Requirements encoded here:
//   * exactly 32 seeks;
//   * the first seek lands on the start of segment 1 (index 1), so it must
//     still return the tail sentence of segment 0 as the previous sentence;
//   * every planned seek has a previous segment, hence every seek reads two
//     cues — the naive baseline is therefore 32 x 2 x 64 = 4096 bytes;
//   * seeks repeatedly switch across internal boundaries (exact boundary,
//     1ms before and 1ms after) so previous/current segments keep changing;
//   * some seeks repeat earlier landing points to prove cache hits;
//   * the plan is rebuilt from each scenario's own boundaries, so changing
//     segment lengths or jump order still produces 32 valid seeks.
//
// The t=0 "no previous cue" edge and the final-end edge are exercised
// separately in harness.js.

const SEEKS = 32;
const EPS = 0.001;

// Small deterministic PRNG so the "jump order change" is reproducible.
function mulberry32(seed) {
  let a = seed >>> 0;
  return function rand() {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export function buildSeekPlan(boundaries, seed = 20261209) {
  const n = boundaries.length - 1;
  const rand = mulberry32(seed);
  const points = [];
  // Only land on segments with index >= 1 so a previous cue always exists.
  const legalMax = boundaries[n - 1];
  const push = (t) => {
    points.push(Math.min(Math.max(t, 0), legalMax));
  };

  // 1. Mandatory first landing point: start of segment index 1.
  push(boundaries[1]);

  // 2. Every internal boundary: 1ms before, exactly on, 1ms after.
  for (let i = 1; i < n; i += 1) {
    push(boundaries[i] - EPS);
    push(boundaries[i]);
    push(boundaries[i] + EPS);
  }

  // 3. Midpoint of every segment (normal, non-boundary condition).
  for (let i = 0; i < n; i += 1) {
    push((boundaries[i] + boundaries[i + 1]) / 2);
  }

  // 4. Two rounds of repeated boundary switching on every internal boundary.
  for (let round = 0; round < 2; round += 1) {
    for (let i = 1; i < n; i += 1) {
      push(boundaries[i] - EPS);
      push(boundaries[i] + EPS);
    }
  }

  // 5. Deterministically shuffled extra landing points until 32 are queued.
  const candidates = [];
  for (let i = 1; i < n; i += 1) {
    candidates.push(boundaries[i], boundaries[i] - EPS, boundaries[i] + EPS);
    candidates.push(
      boundaries[i - 1] + (boundaries[i] - boundaries[i - 1]) * 0.25,
      boundaries[i - 1] + (boundaries[i] - boundaries[i - 1]) * 0.75,
      boundaries[i] + (boundaries[i + 1] - boundaries[i]) * 0.25,
      boundaries[i] + (boundaries[i + 1] - boundaries[i]) * 0.75
    );
  }
  // Fisher-Yates with the seeded PRNG.
  for (let i = candidates.length - 1; i > 0; i -= 1) {
    const j = Math.floor(rand() * (i + 1));
    [candidates[i], candidates[j]] = [candidates[j], candidates[i]];
  }
  for (const t of candidates) {
    if (points.length >= SEEKS) break;
    push(t);
  }
  while (points.length < SEEKS) {
    const i = 1 + Math.floor(rand() * (n - 1));
    push(boundaries[i]);
  }

  const plan = points.slice(0, SEEKS);
  return plan.map((time, order) => ({ order: order + 1, time }));
}

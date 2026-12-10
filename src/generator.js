// Synthetic stream generator for the demo and for tests.
// No network, no external targets: everything is generated locally.

import { MIN_FRAME_SAMPLES, MAX_FRAME_SAMPLES } from './frames.js';

/** Deterministic PRNG (mulberry32) so a run is reproducible from its seed. */
export function createRng(seed) {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = state;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/**
 * Build one frame. Each column has its own sample count in 17..37.
 *
 * With `spike: true` both columns get an opposite-direction spike inside the
 * frame (left positive, right negative). The final sample of each column then
 * settles back to zero, so forwarding only "last" would hide both spikes.
 */
export function makeFrame({ seq, rng, spike = false }) {
  const count = (r) => MIN_FRAME_SAMPLES + Math.floor(r() * (MAX_FRAME_SAMPLES - MIN_FRAME_SAMPLES + 1));

  const leftCount = count(rng);
  const rightCount = count(rng);
  const left = new Array(leftCount);
  const right = new Array(rightCount);

  for (let i = 0; i < leftCount; i += 1) left[i] = Math.round((rng() * 2 - 1) * 20);
  for (let i = 0; i < rightCount; i += 1) right[i] = Math.round((rng() * 2 - 1) * 20);

  // Resting state: the last sample settles back to zero, so "last" alone
  // would tell a very calm story while a spike hides inside the frame.
  left[leftCount - 1] = 0;
  right[rightCount - 1] = 0;

  if (spike) {
    const magnitude = () => 60 + Math.floor(rng() * 400);
    const leftAt = Math.floor(rng() * (leftCount - 1));
    const rightAt = Math.floor(rng() * (rightCount - 1));
    // Opposite-direction spikes: the mirror of "两列各有反向尖峰".
    left[leftAt] = magnitude();
    right[rightAt] = -magnitude();
  }

  return { seq, left, right };
}

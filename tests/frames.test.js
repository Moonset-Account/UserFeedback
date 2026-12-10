import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  summarizeFrame,
  isCompleteFrame,
  FrameError,
  MIN_FRAME_SAMPLES,
  MAX_FRAME_SAMPLES,
} from '../src/frames.js';
import { MeterStore } from '../src/store.js';
import { makeFrame, createRng } from '../src/generator.js';

test('summarizeFrame finds min/max/last including a mid-frame spike', () => {
  const left = new Array(20).fill(0);
  left[5] = 999; // spike hidden if only the last sample were forwarded
  const right = new Array(17).fill(-3);
  right[0] = -50;
  const summary = summarizeFrame({ seq: 1, left, right });
  assert.deepEqual(summary.left, { min: 0, max: 999, last: 0 });
  assert.deepEqual(summary.right, { min: -50, max: -3, last: -3 });
  assert.deepEqual(summary.counts, { left: 20, right: 17 });
});

test('negative spike wins on min and still hides its last value', () => {
  const left = new Array(37).fill(0);
  left[18] = -4321;
  const right = new Array(17).fill(0);
  const s = summarizeFrame({ seq: 2, left, right });
  assert.deepEqual(s.left, { min: -4321, max: 0, last: 0 });
  assert.deepEqual(s.right, { min: 0, max: 0, last: 0 });
});

test('frame sample counts: 17 and 37 accepted, 16 and 38 rejected', () => {
  assert.ok(isCompleteFrame({ seq: 0, left: new Array(17).fill(0), right: new Array(37).fill(0) }));
  assert.ok(isCompleteFrame({ seq: 0, left: new Array(37).fill(0), right: new Array(17).fill(0) }));
  assert.equal(isCompleteFrame({ seq: 0, left: new Array(16).fill(0), right: new Array(17).fill(0) }), false);
  assert.equal(isCompleteFrame({ seq: 0, left: new Array(38).fill(0), right: new Array(17).fill(0) }), false);
  assert.equal(MIN_FRAME_SAMPLES, 17);
  assert.equal(MAX_FRAME_SAMPLES, 37);
});

test('non-integer, out-of-range and bad seq frames throw FrameError', () => {
  assert.throws(() => summarizeFrame({ seq: -1, left: new Array(17).fill(0), right: new Array(17).fill(0) }), FrameError);
  assert.throws(() => summarizeFrame({ seq: 0, left: new Array(17).fill(0.5), right: new Array(17).fill(0) }), FrameError);
  assert.throws(
    () => summarizeFrame({ seq: 0, left: new Array(17).fill(0), right: new Array(17).fill(10_000_000) }),
    FrameError,
  );
  assert.throws(() => summarizeFrame({ seq: 0, left: 'nope', right: new Array(17).fill(0) }), FrameError);
});

test('receive rejects incomplete frames without painting', () => {
  const store = new MeterStore();
  assert.equal(store.receive({ seq: 0, left: new Array(8).fill(0), right: new Array(17).fill(0) }), null);
  assert.equal(store.snapshot().visible, null);
  assert.equal(store.snapshot().pendingCount, 0);
});

test('last value may be zero while spike is still the displayed peak', () => {
  const store = new MeterStore();
  const frame = makeFrame({ seq: 1, rng: createRng(7), spike: true });
  const summary = summarizeFrame(frame);
  assert.equal(summary.left.last, 0);
  assert.equal(summary.right.last, 0);
  const accepted = store.receive(frame);
  assert.notEqual(accepted, null);
  const peak = Math.max(
    Math.abs(accepted.left.min), Math.abs(accepted.left.max),
    Math.abs(accepted.right.min), Math.abs(accepted.right.max),
  );
  assert.ok(peak > 40, `expected a real spike, got ${peak}`);
});

test('generator stays inside the 17..37 sample contract for many frames', () => {
  const rng = createRng(2026);
  for (let i = 0; i < 200; i += 1) {
    const frame = makeFrame({ seq: i, rng, spike: i % 3 === 0 });
    assert.ok(frame.left.length >= MIN_FRAME_SAMPLES && frame.left.length <= MAX_FRAME_SAMPLES);
    assert.ok(frame.right.length >= MIN_FRAME_SAMPLES && frame.right.length <= MAX_FRAME_SAMPLES);
  }
});

test('spike frames put an opposite-direction spike in each column', () => {
  const rng = createRng(12);
  for (let i = 0; i < 50; i += 1) {
    const frame = makeFrame({ seq: i, rng, spike: true });
    const s = summarizeFrame(frame);
    // Background noise is +/-20 and the spike is >=60, so the spike must own
    // the extreme, while the final sample stays at 0 and hides its sign.
    assert.equal(s.left.last, 0);
    assert.equal(s.right.last, 0);
    assert.ok(s.left.max >= 60, `left peak ${s.left.max} should be the positive spike`);
    assert.ok(s.right.min <= -60, `right trough ${s.right.min} should be the negative spike`);
    assert.ok(s.left.max > Math.abs(s.left.min), 'left spike should dominate left noise');
    assert.ok(Math.abs(s.right.min) > s.right.max, 'right spike should dominate right noise');
  }
});

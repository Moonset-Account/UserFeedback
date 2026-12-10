import { test } from 'node:test';
import assert from 'node:assert/strict';
import { MeterStore } from '../src/store.js';
import { makeFrame, createRng } from '../src/generator.js';

// Store-level behaviour: backlog admission, newest-only resume, collapsed peaks,
// and history trimming. These run without any DOM.

test('resume after 3-frame backlog paints only the newest complete frame', () => {
  const store = new MeterStore();
  const rng = createRng(11);
  store.suspend();
  for (let seq = 1; seq <= 3; seq += 1) {
    store.receive(makeFrame({ seq, rng, spike: seq === 1 }));
  }
  assert.equal(store.snapshot().pendingCount, 3);
  const painted = store.resume();
  assert.equal(painted.seq, 3);
  assert.equal(store.snapshot().visible.seq, 3);
  assert.equal(store.snapshot().pendingCount, 0);
  assert.equal(store.droppedBacklog, 2);
});

test('resume picks highest seq even when backlog arrives out of order', () => {
  const store = new MeterStore();
  const rng = createRng(21);
  store.suspend();
  store.receive(makeFrame({ seq: 5, rng }));
  store.receive(makeFrame({ seq: 9, rng, spike: true }));
  store.receive(makeFrame({ seq: 2, rng }));
  assert.equal(store.resume().seq, 9);
  assert.equal(store.snapshot().visible.seq, 9);
  assert.equal(store.droppedBacklog, 2);
});

test('no frame is painted while suspended, then a single paint on resume', () => {
  const store = new MeterStore();
  const rng = createRng(31);
  store.receive(makeFrame({ seq: 1, rng }));
  store.suspend();

  const paints = [];
  store.subscribe((snap) => {
    if (snap.visible) paints.push(snap.visible.seq);
  });
  store.receive(makeFrame({ seq: 2, rng }));
  store.receive(makeFrame({ seq: 3, rng }));
  store.receive(makeFrame({ seq: 4, rng }));
  // Only the suspend notification may have fired (visible still seq 1);
  // no new seq was painted while suspended.
  assert.ok(!paints.includes(2) && !paints.includes(3) && !paints.includes(4));

  store.resume();
  assert.equal(paints.at(-1), 4);
  // Exactly one paint happened during resume: the newest frame.
  assert.equal(paints.filter((s) => s === 4).length, 1);
});

test('collapsed snapshot preserves the newest peak after reopen', () => {
  const store = new MeterStore();
  const rng = createRng(3);
  store.receive(makeFrame({ seq: 1, rng, spike: true }));
  store.receive(makeFrame({ seq: 2, rng, spike: false }));
  const snap = store.snapshot();
  assert.equal(snap.collapsed.seq, 2);
  assert.equal(snap.collapsed.left.max, snap.newest.left.max);
  assert.equal(snap.collapsed.right.max, snap.newest.right.max);
});

test('history keeps at most 3 painted frames; collapsed tracks newest', () => {
  const store = new MeterStore();
  const rng = createRng(41);
  for (let seq = 1; seq <= 10; seq += 1) store.receive(makeFrame({ seq, rng }));
  const snap = store.snapshot();
  assert.equal(snap.history.length, 3);
  assert.equal(snap.history[0].seq, 10);
  assert.equal(snap.collapsed.seq, 10);
});

test('a rejected frame never disturbs visible state, even while suspended', () => {
  const store = new MeterStore();
  const rng = createRng(51);
  store.receive(makeFrame({ seq: 1, rng }));
  store.suspend();
  const okFrame = makeFrame({ seq: 2, rng });
  store.receive(okFrame);
  const bad = { seq: 3, left: new Array(17).fill(0), right: new Array(5).fill(0) };
  assert.equal(store.receive(bad), null);
  assert.equal(store.snapshot().pendingCount, 1);
  assert.equal(store.resume().seq, 2);
});

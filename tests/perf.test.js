import { test } from 'node:test';
import assert from 'node:assert/strict';
import { MeterStore } from '../src/store.js';
import { encodeFrame, decodePacket, utf8ByteLength } from '../src/protocol.js';
import { makeFrame, createRng } from '../src/generator.js';

// Performance is verified only as a coarse budget: summarization must stay
// linear in the 17..37-sample contract and packet encoding must be constant
// work, regardless of how many frames the console emits.

test('per-frame work scales with samples, not with raw sample volume on the link', () => {
  const rng = createRng(777);
  const store = new MeterStore({ historyLimit: 3 });
  const frames = [];
  for (let seq = 0; seq < 2000; seq += 1) frames.push(makeFrame({ seq, rng, spike: seq % 5 === 0 }));

  const started = performance.now();
  for (const frame of frames) store.receive(frame);
  const elapsed = performance.now() - started;

  // 2000 frames of <=37 samples per column must finish well under a second
  // on any machine able to run the page; a generous ceiling avoids flakes.
  assert.ok(elapsed < 500, `2000 frames took ${elapsed.toFixed(1)} ms`);

  // The link volume stays bounded: exactly one summary-sized packet exists
  // at any moment, independent of the raw samples received.
  const snap = store.snapshot();
  const packet = encodeFrame(snap.newest.left, snap.newest.right);
  assert.ok(utf8ByteLength(packet) <= 64, `packet ${utf8ByteLength(packet)} B`);
  assert.equal(decodePacket(packet).left.max, snap.newest.left.max);
});

test('resume cost is flat in backlog depth (only the newest is painted)', () => {
  const store = new MeterStore();
  const rng = createRng(888);
  store.suspend();
  const backlog = 500;
  for (let seq = 0; seq < backlog; seq += 1) store.receive(makeFrame({ seq, rng }));

  const started = performance.now();
  const painted = store.resume();
  const elapsed = performance.now() - started;

  assert.equal(painted.seq, backlog - 1);
  assert.equal(store.droppedBacklog, backlog - 1);
  assert.ok(elapsed < 100, `resume over ${backlog} backlog took ${elapsed.toFixed(1)} ms`);
});

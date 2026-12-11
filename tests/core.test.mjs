import { test } from 'node:test';
import assert from 'node:assert/strict';
import { PreviewSession, PublicPreview } from '../src/core.mjs';

// MessagePort delivery is a macrotask. Wait until the predicate holds (bounded),
// rather than assuming a fixed number of ticks.
async function settle(predicate = () => false, timeoutMs = 500) {
  const started = Date.now();
  while (!predicate()) {
    if (Date.now() - started > timeoutMs) return false;
    await new Promise((r) => setTimeout(r, 0));
  }
  return true;
}

function send(port, message) {
  try {
    port.postMessage(message);
  } catch {
    // A closed port may reject; silently dropping is acceptable.
  }
}

function makeSession(t, options) {
  const session = new PreviewSession(options);
  t.after(() => session.close());
  return session;
}

test('normal: in-order annotations are retained and public number is readable', async (t) => {
  const session = makeSession(t);
  const producer = session.commit({ draftId: 'd1', publicNumber: 'pub-01' });

  producer.postMessage({ publicNumber: 'pub-01', seq: 0, kind: 'card', text: 'first' });
  producer.postMessage({ publicNumber: 'pub-01', seq: 1, kind: 'card', text: 'second' });
  assert.ok(await settle(() => session.annotations.length === 2), 'both annotations should arrive');

  assert.equal(session.publicNumber, 'pub-01');
  assert.deepEqual(session.annotations.map((a) => a.seq), [0, 1]);
  assert.deepEqual(session.annotations.map((a) => a.excerpt), ['first', 'second']);

  const preview = new PublicPreview(session);
  assert.deepEqual(preview.read(), { publicNumber: 'pub-01' });
});

test('normal: switching drops annotations queued on the old port', async (t) => {
  const session = makeSession(t);
  const oldProducer = session.commit({ draftId: 'd1', publicNumber: 'pub-01' });

  // Queue on the old port, then switch synchronously before delivery.
  send(oldProducer, { publicNumber: 'pub-01', seq: 0, kind: 'card', text: 'stale-1' });
  send(oldProducer, { publicNumber: 'pub-01', seq: 1, kind: 'card', text: 'stale-2' });

  const before = session.stats.staleRejected;
  const newProducer = session.commit({ draftId: 'd2', publicNumber: 'pub-02' });

  // Give any (incorrectly) surviving message ample time to arrive.
  await settle(() => false, 60);
  assert.equal(session.stats.staleRejected - before, 0, 'no stale message may reach the new handler');
  assert.equal(session.stats.staleArrivals, 0);
  assert.deepEqual(session.annotations, [], 'new draft starts with no annotations');
  assert.equal(session.publicNumber, 'pub-02');

  newProducer.postMessage({ publicNumber: 'pub-02', seq: 0, kind: 'card', text: 'fresh' });
  assert.ok(await settle(() => session.annotations.length === 1));
  assert.deepEqual(session.annotations.map((a) => a.excerpt), ['fresh']);
});

test('normal: old public number can no longer be read by the external preview', async (t) => {
  const session = makeSession(t);
  session.commit({ draftId: 'd1', publicNumber: 'pub-01' });
  const preview = new PublicPreview(session);

  assert.deepEqual(preview.read(), { publicNumber: 'pub-01' });
  session.commit({ draftId: 'd2', publicNumber: 'pub-02' });

  assert.deepEqual(preview.read(), { publicNumber: 'pub-02' });
  assert.equal(preview.readByPublicNumber('pub-01'), null);
  assert.equal(session.isRevoked('pub-01'), true);
  assert.equal(session.isRevoked('pub-02'), false);
});

test('normal: the right window receives 0..16 in order while the left switches', async (t) => {
  const right = new MessageChannel();
  t.after(() => { right.port1.close(); right.port2.close(); });
  const received = [];
  right.port1.onmessage = (e) => received.push(e.data);

  const left = makeSession(t, { label: 'left' });
  let producer = left.commit({ draftId: 'l0', publicNumber: 'l-0' });
  for (let i = 1; i <= 17; i += 1) {
    send(producer, { publicNumber: `l-${i - 1}`, seq: 0, kind: 'card', text: 'queued' });
    producer = left.commit({ draftId: `l${i}`, publicNumber: `l-${i}` });
    // Interleave the right window's traffic with left-window switches.
    right.port2.postMessage(i - 1);
  }
  assert.ok(await settle(() => received.length === 17), 'right window must receive all 17');

  assert.deepEqual(received, Array.from({ length: 17 }, (_, i) => i));

  // The final draft still accepts its own messages in order.
  producer.postMessage({ publicNumber: 'l-17', seq: 0, kind: 'card', text: 'final' });
  assert.ok(await settle(() => left.annotations.length === 1));
  assert.deepEqual(left.annotations.map((a) => a.excerpt), ['final']);
  assert.equal(left.stats.staleArrivals, 0);
});

test('boundary: 17 switches keep zero stale arrivals and deliver the final draft fully', async () => {
  const report = await runSwitches(17);
  assert.equal(report.staleArrivals, 0);
  assert.equal(report.orderErrors, 0);
  assert.deepEqual(report.finalSeqs, [0, 1, 2]);
  assert.equal(report.retainedDrafts, 1);
});

test('boundary: 37 switches keep zero stale arrivals and deliver the final draft fully', async () => {
  const report = await runSwitches(37);
  assert.equal(report.staleArrivals, 0);
  assert.equal(report.orderErrors, 0);
  assert.deepEqual(report.finalSeqs, [0, 1, 2]);
  assert.equal(report.retainedDrafts, 1);
});

async function runSwitches(count) {
  const session = new PreviewSession();
  try {
    let producer = null;
    let live = null;
    for (let i = 0; i < count; i += 1) {
      if (producer) {
        // Three stale annotations are queued on the outgoing port every time.
        for (let j = 0; j < 3; j += 1) {
          send(producer, { publicNumber: live.publicNumber, seq: j, kind: 'card', text: `stale-${i}-${j}` });
        }
      }
      live = { draftId: `d${i}`, publicNumber: `pub-${i}` };
      producer = session.commit(live);
      // Deliberately do not yield: the switch happens while the old queue is full.
    }
    await settle(() => false, 60); // allow any leaked message to be delivered

    for (let seq = 0; seq < 3; seq += 1) {
      producer.postMessage({ publicNumber: live.publicNumber, seq, kind: 'card', text: `final-${seq}` });
    }
    await settle(() => session.annotations.length === 3);

    return {
      staleArrivals: session.stats.staleArrivals,
      orderErrors: session.stats.orderErrors,
      finalSeqs: session.annotations.map((a) => a.seq),
      retainedDrafts: session.stats.retainedDrafts,
    };
  } finally {
    session.close();
  }
}

test('edge: out-of-order and duplicate sequence numbers are rejected', async (t) => {
  const session = makeSession(t);
  const producer = session.commit({ draftId: 'd1', publicNumber: 'pub-01' });

  producer.postMessage({ publicNumber: 'pub-01', seq: 1, kind: 'card', text: 'skip' });
  producer.postMessage({ publicNumber: 'pub-01', seq: 0, kind: 'card', text: 'ok' });
  producer.postMessage({ publicNumber: 'pub-01', seq: 0, kind: 'card', text: 'dup' });
  producer.postMessage({ publicNumber: 'pub-01', seq: 1, kind: 'card', text: 'ok2' });
  assert.ok(await settle(() => session.annotations.length === 2 && session.stats.orderErrors === 2));

  assert.deepEqual(session.annotations.map((a) => a.excerpt), ['ok', 'ok2']);
  assert.equal(session.stats.orderErrors, 2);
});

test('edge: malformed and non-object messages never crash delivery', async (t) => {
  const session = makeSession(t);
  const producer = session.commit({ draftId: 'd1', publicNumber: 'pub-01' });

  producer.postMessage(null);
  producer.postMessage('text');
  producer.postMessage([1, 2, 3]);
  producer.postMessage({ publicNumber: 'pub-01', seq: 0, kind: 42, text: { nested: true } });
  assert.ok(await settle(() => session.stats.nonObjectMessages === 3 && session.annotations.length === 1));

  assert.deepEqual(session.annotations, [{ seq: 0, kind: 'note', excerpt: '' }]);
});

test('edge: free-text annotations are truncated to a fixed bound', async (t) => {
  const session = makeSession(t);
  const producer = session.commit({ draftId: 'd1', publicNumber: 'pub-01' });
  producer.postMessage({ publicNumber: 'pub-01', seq: 0, kind: 'x'.repeat(100), text: 'y'.repeat(5000) });
  assert.ok(await settle(() => session.annotations.length === 1));

  assert.equal(session.annotations[0].excerpt.length, 80);
  assert.equal(session.annotations[0].kind.length, 16);
});

test('edge: reusing a revoked or duplicate public number is refused', async (t) => {
  const session = makeSession(t);
  session.commit({ draftId: 'd1', publicNumber: 'pub-01' });
  assert.throws(() => session.commit({ draftId: 'd2', publicNumber: 'pub-01' }), /already live/);

  session.commit({ draftId: 'd2', publicNumber: 'pub-02' });
  assert.throws(() => session.commit({ draftId: 'd3', publicNumber: 'pub-01' }), /revoked/);
  assert.equal(session.publicNumber, 'pub-02');
});

test('edge: empty or over-long identifiers are refused before any port is built', async (t) => {
  const session = makeSession(t);
  assert.throws(() => session.commit({ draftId: '', publicNumber: 'p' }), TypeError);
  assert.throws(() => session.commit({ draftId: 'd', publicNumber: 'p'.repeat(65) }), TypeError);
  assert.equal(session.stats.commits, 0);
});

test('negative control: a naive unguarded handler does receive stale messages', async () => {
  // Mirrors the faulty implementation this fix targets: the old port is never
  // retired, and no draft/epoch check exists. Proves the zero-stale assertions
  // above are meaningful rather than vacuous.
  const channel = new MessageChannel();
  const leaked = [];
  channel.port1.onmessage = (e) => leaked.push(e.data);
  channel.port2.postMessage({ publicNumber: 'pub-01', seq: 0, text: 'queued-before-switch' });
  channel.port2.postMessage({ publicNumber: 'pub-01', seq: 1, text: 'queued-before-switch' });
  // "Switch" without closing or guarding the old port.
  await settle(() => false, 60);
  channel.port1.close();
  channel.port2.close();
  assert.equal(leaked.length, 2, 'unguarded ports deliver queued messages after a switch');
});

test('the retirement path fires no handler at all, not merely a rejecting one', async (t) => {
  // Stronger than "staleArrivals === 0": after a switch, delta on every
  // rejection counter is zero, so the old listener never ran. The queued
  // annotations were dropped by the platform, not filtered in the handler.
  const session = makeSession(t);
  const producer = session.commit({ draftId: 'd1', publicNumber: 'pub-01' });
  for (let i = 0; i < 3; i += 1) {
    send(producer, { publicNumber: 'pub-01', seq: i, kind: 'card', text: `queued-${i}` });
  }
  const before = { ...session.stats };
  session.commit({ draftId: 'd2', publicNumber: 'pub-02' });
  await settle(() => false, 80);

  const delta = (k) => session.stats[k] - before[k];
  assert.equal(delta('staleRejected'), 0);
  assert.equal(delta('epochMismatch'), 0);
  assert.equal(delta('delivered'), 0);
});

test('defense in depth: a retired listener that is invoked anyway is rejected by epoch', async (t) => {
  // A hostile or buggy channel factory can hand back a port whose listener we
  // can still call after retirement. The epoch/draft guard must reject it even
  // though closing is the primary defence.
  let captured = null;
  const fakeChannel = () => {
    const port = {
      listeners: new Set(),
      addEventListener(_type, fn) { this.listeners.add(fn); captured = fn; },
      removeEventListener() {},
      start() {},
      close() {},
    };
    return { port1: port, port2: { close() {} } };
  };
  const session = makeSession(t, { channelFactory: fakeChannel });
  session.commit({ draftId: 'd1', publicNumber: 'pub-01' });
  const staleListener = captured;

  session.commit({ draftId: 'd2', publicNumber: 'pub-02' });
  const before = session.stats.epochMismatch;
  staleListener({ data: { publicNumber: 'pub-01', seq: 0, kind: 'card', text: 'late' } });

  assert.equal(session.stats.epochMismatch - before, 1);
  assert.deepEqual(session.annotations, []);
  assert.equal(session.stats.retainedDrafts, 1);
});

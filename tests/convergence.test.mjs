import { test } from 'node:test';
import assert from 'node:assert/strict';
import { SequenceMiddleware } from '../src/index.js';
import { buildOpLog, shuffled, mulberry32, visibleSignature, feedAll } from './helpers.mjs';

test('rich multi-author logs converge across replicas under independent random permutations', () => {
  const seeds = [1, 2, 3, 7, 42, 123, 2026];
  for (const seed of seeds) {
    const { log } = buildOpLog(seed, 80);
    assert.ok(log.length > 40, `seed ${seed}: scenario should contain many ops`);

    // Canonical reference: causal creation order.
    const reference = new SequenceMiddleware({ author: 'reference' });
    feedAll(reference, log);
    const expected = visibleSignature(reference);
    const expectedText = reference.getText();

    // Five replicas, each receiving the SAME complete log in its own random
    // permutation (the middleware buffers whatever is not yet dependency-ready).
    for (let replica = 0; replica < 5; replica += 1) {
      const doc = new SequenceMiddleware({ author: `r${seed}-${replica}` });
      const order = shuffled(log, mulberry32(seed * 1009 + replica * 7919 + 1));
      for (const op of order) {
        const result = doc.applyOp(op);
        assert.ok(
          ['applied', 'buffered', 'duplicate'].includes(result.status),
          `seed ${seed} r${replica}: unexpected status ${result.status}`,
        );
      }
      assert.equal(doc.getPendingCount(), 0, `seed ${seed} r${replica}: unresolved buffered ops`);
      assert.equal(
        visibleSignature(doc),
        expected,
        `seed ${seed} r${replica}: text or visible char numbering diverged (text="${doc.getText()}" vs expected="${expectedText}")`,
      );
    }
  }
});

test('strict reverse delivery of a generated log still reaches the canonical state', () => {
  for (const seed of [11, 22]) {
    const { log } = buildOpLog(seed, 60);
    const reference = new SequenceMiddleware({ author: 'ref' });
    feedAll(reference, log);

    const reversed = new SequenceMiddleware({ author: 'reverse' });
    let peakPending = 0;
    for (const op of [...log].reverse()) {
      reversed.applyOp(op);
      peakPending = Math.max(peakPending, reversed.getPendingCount());
    }
    assert.ok(peakPending > 0, 'reverse stream should exercise buffering');
    assert.equal(reversed.getPendingCount(), 0);
    assert.equal(visibleSignature(reversed), visibleSignature(reference));
  }
});

test('repeated delivery of the full log (duplicates) leaves state unchanged', () => {
  const { log } = buildOpLog(5, 40);
  const doc = new SequenceMiddleware({ author: 'dup-receiver' });
  feedAll(doc, log);
  const before = visibleSignature(doc);

  let duplicates = 0;
  for (const op of shuffled(log, mulberry32(777))) {
    const result = doc.applyOp(structuredClone(op));
    if (result.status === 'duplicate') duplicates += 1;
  }
  assert.equal(duplicates, log.length);
  assert.equal(doc.getPendingCount(), 0);
  assert.equal(visibleSignature(doc), before);
});

test('partial chunks delivered with gaps converge once the full log arrives', () => {
  const { log } = buildOpLog(31, 50);
  const reference = new SequenceMiddleware({ author: 'ref' });
  feedAll(reference, log);
  const expected = visibleSignature(reference);

  const doc = new SequenceMiddleware({ author: 'chunked' });
  const order = shuffled(log, mulberry32(31337));
  // Deliver in 7 chunks; between chunks, drain explicitly and observe counts.
  const chunkSize = Math.ceil(order.length / 7);
  let sawBuffering = false;
  for (let i = 0; i < order.length; i += chunkSize) {
    for (const op of order.slice(i, i + chunkSize)) doc.applyOp(op);
    doc.flush();
    sawBuffering = sawBuffering || doc.getPendingCount() > 0;
  }
  assert.ok(sawBuffering, 'chunked scrambled delivery should have buffered at some point');
  assert.equal(doc.getPendingCount(), 0);
  assert.equal(visibleSignature(doc), expected);
});

test('snapshot export/import preserves text, numbering and author sequence continuation', () => {
  const { docs } = buildOpLog(17, 45);
  const alice = docs.get('alice');
  const snapshot = alice.toJSON();
  assert.equal(snapshot.format, 'collab-sequence-middleware/v1');
  assert.ok(snapshot.ops.length > 0);

  const restored = SequenceMiddleware.fromSnapshot(snapshot);
  assert.equal(restored.author, 'alice');
  assert.equal(visibleSignature(restored), visibleSignature(alice));

  // Continuing as Alice must mint ids after the highest seq already in the log.
  const maxAliceSeq = Math.max(
    ...snapshot.ops.filter((op) => op.author === 'alice').map((op) => op.seq),
  );
  // append anchors at the current visible end, so the new char is last.
  const next = restored.append('Z');
  assert.ok(next.seq > maxAliceSeq, `next seq ${next.seq} must exceed ${maxAliceSeq}`);
  assert.equal(next.id, `alice:${next.seq}`);
  assert.equal(restored.getText().endsWith('Z'), true);
  assert.ok(restored.getVisibleChars().some((c) => c.id === `${next.id}#0` && c.value === 'Z'));

  // JSON round trip through a string works too.
  const viaString = SequenceMiddleware.fromSnapshot(JSON.stringify(snapshot));
  assert.equal(visibleSignature(viaString), visibleSignature(alice));
});

test('three-replica live-style interleaving: edits propagate with reordering and converge', () => {
  // Hand-scripted live session across alice/bob/carol with a delaying bus.
  const alice = new SequenceMiddleware({ author: 'alice' });
  const bob = new SequenceMiddleware({ author: 'bob' });
  const carol = new SequenceMiddleware({ author: 'carol' });
  const all = [alice, bob, carol];

  const aliceInsert1 = alice.insert('Hello'); // a1 root
  const a1 = aliceInsert1.id;
  // Deliver a1 to bob and carol out of order relative to later ops below.
  bob.applyOp(aliceInsert1);
  carol.applyOp(aliceInsert1);

  const bobInsert1 = bob.insert(' world', a1 + '#4'); // after 'o' of Hello -> "Hello world"
  const b1 = bobInsert1.id;
  // Carol concurrently anchors at the H (a1#0).
  const carolInsert1 = carol.insert('[' , `${a1}#0`);
  const c1 = carolInsert1.id;

  // Propagate b1 and c1 in crossed order to all replicas.
  alice.applyOp(carolInsert1); // alice gets carol's '[' first
  alice.applyOp(bobInsert1);
  bob.applyOp(carolInsert1);
  carol.applyOp(bobInsert1);

  // Alice undoes her original Hello insertion; her undo travels scrambled.
  const aliceUndo = alice.undo(a1); // a2
  bob.applyOp(aliceUndo); // bob gets undo now
  carol.applyOp(structuredClone(aliceUndo));

  // Bob undoes his space-world insertion... wait bobInsert1 text is ' world'
  // anchored at o; undo it.
  const bobUndo = bob.undo(b1); // b2
  alice.applyOp(bobUndo);
  carol.applyOp(bobUndo);

  // Carol restores nothing yet; she deletes her own '['? Instead: carol redos?
  // Carol's insert c1 '[' is still active and anchored at hidden H -> survives.
  const carolDeleteBracket = carol.delete(`${c1}#0`); // c2 deletes '['
  alice.applyOp(carolDeleteBracket);
  bob.applyOp(carolDeleteBracket);

  for (const doc of all) {
    doc.flush();
    assert.equal(doc.getPendingCount(), 0);
  }

  // Expected final state derivation:
  //  Tree: ROOT -> alice:1 block "Hello" (UNDONE by alice:2 -> all hidden)
  //          H node -> carol:1 '[' (deleted by active carol:2 -> hidden)
  //          o (alice:1#4) -> bob:1 ' world' (UNDONE by bob:2 -> hidden)
  //        No visible chars remain.
  for (const doc of all) {
    assert.equal(doc.getText(), '');
    assert.equal(visibleSignature(doc), visibleSignature(alice));
  }

  // Now Alice restores her Hello; Bob's world stays undone; Carol's bracket
  // stays deleted. Visible text = "Hello" only (with stable original numbers).
  const aliceRedo = alice.redo(a1); // a3
  for (const doc of [bob, carol]) doc.applyOp(aliceRedo);
  for (const doc of all) assert.equal(doc.getText(), 'Hello');
  assert.deepEqual(
    carol.getVisibleChars().map((c) => c.id),
    ['alice:1#0', 'alice:1#1', 'alice:1#2', 'alice:1#3', 'alice:1#4'],
  );
});

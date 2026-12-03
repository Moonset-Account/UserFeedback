import { test } from 'node:test';
import assert from 'node:assert/strict';
import { SequenceMiddleware } from '../src/index.js';
import { shuffled, mulberry32, visibleSignature } from './helpers.mjs';

function meta(kind, author, seq, target) {
  return { kind, id: `${author}:${seq}`, author, seq, target };
}

test('latest same-author meta sequence decides intent even when meta arrives out of order', () => {
  // Original insert alice:1 = "A". Alice's intent stream:
  //   seq2 undo -> seq3 redo -> seq4 undo (latest).
  const insert = { kind: 'insert', id: 'alice:1', author: 'alice', seq: 1, anchor: null, text: 'A' };
  const ops = [
    meta('redo', 'alice', 3, 'alice:1'), // arrives first
    meta('undo', 'alice', 2, 'alice:1'), // earlier intent arrives late
    insert,
    meta('undo', 'alice', 4, 'alice:1'),
  ];

  const doc = new SequenceMiddleware({ author: 'bob-replica' });
  const results = ops.map((op) => doc.applyOp(op));

  // Meta ops referencing alice:1 are buffered until the insert arrives.
  assert.ok(results.some((r) => r.status === 'buffered'));
  assert.equal(doc.getPendingCount(), 0);
  assert.equal(doc.getIntent('alice:1'), 'undo'); // seq4 is latest
  assert.equal(doc.getText(), '');

  // Delivering the same set in yet another permutation gives the same answer.
  const doc2 = new SequenceMiddleware({ author: 'bob-replica-2' });
  for (const op of shuffled(ops, mulberry32(2026))) doc2.applyOp(op);
  assert.equal(doc2.getPendingCount(), 0);
  assert.equal(visibleSignature(doc2), visibleSignature(doc));
});

test('undo then redo cycles resolve by highest seq, independent of fold order', () => {
  const doc = new SequenceMiddleware({ author: 'alice' });
  const ins = doc.insert('Z'); // alice:1
  const u1 = doc.undo(ins.id); // alice:2
  const r1 = doc.redo(ins.id); // alice:3
  const u2 = doc.undo(ins.id); // alice:4
  const r2 = doc.redo(ins.id); // alice:5

  assert.equal(doc.getText(), 'Z'); // latest r2 = redo
  assert.equal(doc.getIntent(ins.id), 'redo');

  // A fresh replica receiving the raw meta log in reverse-ish order converges.
  const remote = new SequenceMiddleware({ author: 'carol' });
  const stream = [ins, u1, r1, u2, r2].map((op) => structuredClone(op));
  for (const op of [stream[4], stream[3], stream[2], stream[1], stream[0]]) {
    remote.applyOp(op);
  }
  assert.equal(remote.getPendingCount(), 0);
  assert.equal(remote.getText(), 'Z');
  assert.equal(remote.getIntent(ins.id), 'redo');
});

test('insert with a missing anchor is buffered and drains when the anchor arrives', () => {
  const doc = new SequenceMiddleware({ author: 'receiver' });

  // Child insert anchored at the char created by the not-yet-arrived op.
  const child = {
    kind: 'insert',
    id: 'bob:1',
    author: 'bob',
    seq: 1,
    anchor: 'alice:1#0',
    text: 'B',
  };
  const childResult = doc.applyOp(child);
  assert.equal(childResult.status, 'buffered');
  assert.deepEqual(childResult.missing, ['anchor-char:alice:1#0']);
  assert.equal(doc.getPendingCount(), 1);
  assert.equal(doc.getText(), '');

  // Unrelated op applies immediately.
  const unrelated = { kind: 'insert', id: 'carol:1', author: 'carol', seq: 1, anchor: null, text: 'C' };
  assert.equal(doc.applyOp(unrelated).status, 'applied');
  assert.equal(doc.getText(), 'C');

  // Anchor insert arrives -> drain cascades the buffered child.
  const parent = { kind: 'insert', id: 'alice:1', author: 'alice', seq: 1, anchor: null, text: 'A' };
  const parentResult = doc.applyOp(parent);
  assert.equal(parentResult.status, 'applied');
  assert.equal(parentResult.drained, 1);
  assert.equal(doc.getPendingCount(), 0);

  // DFS: root children sorted by op id: alice:1(A) < bob:1(B-child of A) ...
  // wait: B is anchored at A so it is under A; carol:1(C) is root-level.
  // Root order: alice:1 block, carol:1 block (alice < carol). Under A: bob:1 B.
  // => A, B (descendant of A), C  =>  ABC
  assert.equal(doc.getText(), 'ABC');
});

test('a dependency chain delivered in full reverse order drains to the correct DFS text', () => {
  // alice:1 'A' -> bob:1 'B' anchored at A -> carol:1 'C' anchored at B
  const ops = [
    { kind: 'insert', id: 'alice:1', author: 'alice', seq: 1, anchor: null, text: 'A' },
    { kind: 'insert', id: 'bob:1', author: 'bob', seq: 1, anchor: 'alice:1#0', text: 'B' },
    { kind: 'insert', id: 'carol:1', author: 'carol', seq: 1, anchor: 'bob:1#0', text: 'C' },
    // Undo the root insert; the whole chain except the hidden A survives.
    { kind: 'undo', id: 'alice:2', author: 'alice', seq: 2, target: 'alice:1' },
  ];

  const doc = new SequenceMiddleware({ author: 'receiver' });
  let peakPending = 0;
  for (const op of [...ops].reverse()) {
    doc.applyOp(op);
    peakPending = Math.max(peakPending, doc.getPendingCount());
  }
  assert.ok(peakPending >= 3, 'reverse delivery should park the dependency chain');
  assert.equal(doc.getPendingCount(), 0);
  assert.equal(doc.getText(), 'BC');
  assert.deepEqual(doc.getVisibleChars().map((c) => c.id), ['bob:1#0', 'carol:1#0']);

  // Explicit flush on a partially fed buffer is a no-op once drained.
  assert.equal(doc.flush(), 0);
});

test('delete and meta dependencies are buffered on missing characters/ops', () => {
  const doc = new SequenceMiddleware({ author: 'receiver' });

  const deleteOp = {
    kind: 'delete',
    id: 'bob:2',
    author: 'bob',
    seq: 2,
    targets: ['alice:1#0'],
  };
  assert.equal(doc.applyOp(deleteOp).status, 'buffered');

  const undoOp = { kind: 'undo', id: 'alice:2', author: 'alice', seq: 2, target: 'alice:1' };
  assert.equal(doc.applyOp(undoOp).status, 'buffered');

  const insertOp = { kind: 'insert', id: 'alice:1', author: 'alice', seq: 1, anchor: null, text: 'A' };
  const res = doc.applyOp(insertOp);
  // Drain order may ingest the undo or delete first; both become ready.
  assert.equal(res.status, 'applied');
  assert.equal(doc.getPendingCount(), 0);

  // Alice's insert is undone AND its char deleted: nothing visible.
  assert.equal(doc.getText(), '');
  assert.equal(doc.getIntent('alice:1'), 'undo');
});

test('duplicate delivery is idempotent including while buffered', () => {
  const doc = new SequenceMiddleware({ author: 'receiver' });
  const child = {
    kind: 'insert',
    id: 'bob:1',
    author: 'bob',
    seq: 1,
    anchor: 'alice:1#0',
    text: 'B',
  };
  assert.equal(doc.applyOp(child).status, 'buffered');
  assert.equal(doc.applyOp(structuredClone(child)).status, 'duplicate');
  assert.equal(doc.getPendingCount(), 1);

  const parent = { kind: 'insert', id: 'alice:1', author: 'alice', seq: 1, anchor: null, text: 'A' };
  assert.equal(doc.applyOp(parent).status, 'applied');
  // Re-deliver applied ops.
  assert.equal(doc.applyOp(structuredClone(parent)).status, 'duplicate');
  assert.equal(doc.applyOp(structuredClone(child)).status, 'duplicate');
  assert.equal(doc.getText(), 'AB');
});

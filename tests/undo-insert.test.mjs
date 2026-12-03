import { test } from 'node:test';
import assert from 'node:assert/strict';
import { SequenceMiddleware } from '../src/index.js';

/**
 * Headline scenario from the spec:
 *   Alice inserts "AB" (op a1) and later a top-level "C" (op a2).
 *   Bob inserts "X" anchored at B (a1#1).
 *   Alice undoes her "AB" insertion: A and B become invisible, but X —
 *   anchored to B — must remain in the slot occupied by the AB block, i.e.
 *   before the top-level C. A naive cascade would drop X or move it after C.
 */
test('undoing an insertion hides its chars but keeps anchored descendants in place', () => {
  const alice = new SequenceMiddleware({ author: 'alice' });
  const insertAB = alice.insert('AB'); // alice:1
  const insertC = alice.insert('C'); // alice:2
  assert.equal(alice.getText(), 'ABC');

  // Bob has received Alice's log and inserts X after B.
  const bob = new SequenceMiddleware({ author: 'bob' });
  for (const op of alice.exportOps()) bob.applyOp(op);
  const insertX = bob.insert('X', `${insertAB.id}#1`); // anchor = B
  for (const op of bob.exportOps().filter((o) => o.author === 'bob')) {
    alice.applyOp(op);
  }
  // DFS: A, B -> X (child of B), C  =>  ABXC
  assert.equal(alice.getText(), 'ABXC');

  // Alice undoes her own AB insertion.
  const undoAB = alice.undo(insertAB.id); // alice:3
  assert.equal(undoAB.kind, 'undo');
  assert.equal(undoAB.id, 'alice:3');
  assert.equal(undoAB.target, insertAB.id);

  assert.equal(alice.getText(), 'XC');
  assert.deepEqual(
    alice.getVisibleChars().map((c) => [c.no, c.id, c.value]),
    [
      [1, insertX.id + '#0', 'X'], // bob:1#0 stays inside the old AB slot
      [2, insertC.id + '#0', 'C'], // alice:2#0 stays after it
    ],
  );

  // The undone characters still exist as stable nodes (anchors remain valid).
  const model = alice.render();
  assert.equal(model.visibility.get(`${insertAB.id}#0`), false); // A
  assert.equal(model.visibility.get(`${insertAB.id}#1`), false); // B
  assert.equal(model.nodes.get(`${insertAB.id}#1`).value, 'B');

  // The tree still contains the hidden characters with their descendant
  // subtrees. X was anchored at B (ab#1), so it hangs off the B node.
  const tree = alice.getTree();
  const nodeA = tree.find((n) => n.id === `${insertAB.id}#0`);
  const nodeB = tree.find((n) => n.id === `${insertAB.id}#1`);
  assert.ok(nodeA && nodeB, 'undone insertion characters remain in the tree');
  assert.equal(nodeA.visible, false);
  assert.equal(nodeB.visible, false);
  assert.equal(nodeB.value, 'B');
  assert.deepEqual(nodeB.children.map((n) => [n.id, n.visible, n.value]), [
    [`${insertX.id}#0`, true, 'X'],
  ]);
  assert.deepEqual(nodeA.children, []);
});

test('undo of a deep insertion chain leaves deep descendants visible and ordered', () => {
  const doc = new SequenceMiddleware({ author: 'alice' });
  const root = doc.insert('A'); // alice:1
  const mid = doc.insertAfter(`${root.id}#0`, 'B'); // alice:2 anchored at A
  const leaf = doc.insertAfter(`${mid.id}#0`, 'C'); // alice:3 anchored at B
  assert.equal(doc.getText(), 'ABC');

  doc.undo(root.id); // hide A only
  // A hidden; B is a child of A and C a child of B: both survive in order.
  assert.equal(doc.getText(), 'BC');
  assert.deepEqual(doc.getVisibleChars().map((c) => c.id), [
    `${mid.id}#0`,
    `${leaf.id}#0`,
  ]);
});

test('redo (restore) of an undone insertion restores the same stable char ids and numbers', () => {
  const doc = new SequenceMiddleware({ author: 'alice' });
  const op = doc.insert('Hello'); // alice:1
  assert.equal(doc.getText(), 'Hello');

  doc.undo(op.id); // alice:2
  assert.equal(doc.getText(), '');
  assert.equal(doc.getVisibleChars().length, 0);
  assert.equal(doc.getIntent(op.id), 'undo');

  const redo = doc.redo(op.id); // alice:3, references the ORIGINAL insert
  assert.equal(redo.kind, 'redo');
  assert.equal(redo.id, 'alice:3');
  assert.equal(redo.target, op.id);

  assert.equal(doc.getText(), 'Hello');
  assert.deepEqual(
    doc.getVisibleChars().map((c) => [c.no, c.id, c.value]),
    [
      [1, 'alice:1#0', 'H'],
      [2, 'alice:1#1', 'e'],
      [3, 'alice:1#2', 'l'],
      [4, 'alice:1#3', 'l'],
      [5, 'alice:1#4', 'o'],
    ],
  );
  assert.equal(doc.getIntent(op.id), 'redo');
});

test('undoing one insertion does not affect unrelated insertions or their order', () => {
  const doc = new SequenceMiddleware({ author: 'alice' });
  const first = doc.insert('First'); // alice:1
  const second = doc.insert('Second'); // alice:2
  assert.equal(doc.getText(), 'FirstSecond');

  doc.undo(first.id);
  assert.equal(doc.getText(), 'Second');
  assert.deepEqual(doc.getVisibleChars().map((c) => c.opId), Array(6).fill(second.id));

  doc.redo(first.id);
  assert.equal(doc.getText(), 'FirstSecond');
});

test('meta operations are themselves numbered in the same author sequence', () => {
  const doc = new SequenceMiddleware({ author: 'alice' });
  const i1 = doc.insert('A'); // seq 1
  const u1 = doc.undo(i1.id); // seq 2
  const r1 = doc.redo(i1.id); // seq 3
  const u2 = doc.undo(i1.id); // seq 4

  assert.deepEqual(
    [i1.id, u1.id, r1.id, u2.id],
    ['alice:1', 'alice:2', 'alice:3', 'alice:4'],
  );
  assert.deepEqual([u1.seq, r1.seq, u2.seq], [2, 3, 4]);
  assert.equal(u1.target, i1.id);
  assert.equal(r1.target, i1.id);
  assert.equal(u2.target, i1.id);
  assert.equal(doc.getText(), ''); // latest intent seq4 = undo
});

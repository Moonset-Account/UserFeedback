import { test } from 'node:test';
import assert from 'node:assert/strict';
import { SequenceMiddleware } from '../src/index.js';

test('delete hides targeted characters and undo restores exactly that delete effect', () => {
  const alice = new SequenceMiddleware({ author: 'alice' });
  const doc = alice.insert('ABCD'); // alice:1

  const deleteB = alice.delete(`${doc.id}#1`); // alice:2 targets B
  assert.equal(deleteB.kind, 'delete');
  assert.deepEqual(deleteB.targets, ['alice:1#1']);
  assert.equal(alice.getText(), 'ACD');

  const undoDelete = alice.undo(deleteB.id); // alice:3
  assert.equal(undoDelete.target, deleteB.id);
  assert.equal(alice.getText(), 'ABCD');

  // Redo the deletion via a new numbered meta-op referencing the delete.
  alice.redo(deleteB.id); // alice:4
  assert.equal(alice.getText(), 'ACD');
  assert.equal(alice.getIntent(deleteB.id), 'redo');

  // Undo again (alice:5) -> latest intent undo -> B returns.
  alice.undo(deleteB.id); // alice:5
  assert.equal(alice.getText(), 'ABCD');
  assert.equal(alice.getIntent(deleteB.id), 'undo');
});

test('multiple authors deleting the same character compose; undoing one only removes its effect', () => {
  // Alice's replica holds the shared document.
  const alice = new SequenceMiddleware({ author: 'alice' });
  const insertABCD = alice.insert('ABCD'); // alice:1
  const charB = `${insertABCD.id}#1`;

  // Alice deletes B (alice:2).
  const aliceDeleteB = alice.delete(charB);
  assert.equal(alice.getText(), 'ACD');

  // Bob has the log so far and concurrently deletes the same B (bob:1).
  const bob = new SequenceMiddleware({ author: 'bob' });
  for (const op of alice.exportOps()) bob.applyOp(op);
  const bobDeleteB = bob.delete(charB);
  assert.equal(bob.getText(), 'ACD');

  // Bob's delete replicates to Alice. Both active deletes cover B.
  alice.applyOp(bobDeleteB);
  assert.equal(alice.getText(), 'ACD');
  const bEntry = alice.render().deleteSources.get(charB);
  assert.deepEqual([...bEntry].sort(), [aliceDeleteB.id, bobDeleteB.id].sort());

  // Alice undoes HER delete only. Bob's delete still covers B -> stays hidden.
  alice.undo(aliceDeleteB.id);
  assert.equal(alice.getText(), 'ACD', 'Bob concurrent deletion must still hide B');

  // Alice's undo replicates to Bob; Bob's view agrees.
  const aliceUndo = alice.getOperations().find((o) => o.kind === 'undo');
  bob.applyOp(aliceUndo);
  assert.equal(bob.getText(), 'ACD');

  // Bob now undoes his own delete -> no active deletion covers B -> restored.
  bob.undo(bobDeleteB.id);
  assert.equal(bob.getText(), 'ABCD');

  // Propagate Bob's undo back to Alice -> convergence.
  const bobUndo = bob.getOperations().find((o) => o.kind === 'undo' && o.target === bobDeleteB.id);
  alice.applyOp(bobUndo);
  assert.equal(alice.getText(), 'ABCD');

  // Re-applying Alice's delete intent (redo) hides B again while Bob's stays undone.
  alice.redo(aliceDeleteB.id);
  assert.equal(alice.getText(), 'ACD');
});

test('one delete operation can target several characters; undo restores all of them', () => {
  const doc = new SequenceMiddleware({ author: 'alice' });
  const op = doc.insert('ABCDEF'); // alice:1
  const targets = [`${op.id}#1`, `${op.id}#3`, `${op.id}#5`]; // B, D, F
  const del = doc.delete(targets); // alice:2
  assert.equal(doc.getText(), 'ACE');
  assert.deepEqual(doc.getVisibleChars().map((c) => c.value), ['A', 'C', 'E']);

  doc.undo(del.id); // alice:3
  assert.equal(doc.getText(), 'ABCDEF');
  assert.deepEqual(doc.getVisibleChars().map((c) => c.no), [1, 2, 3, 4, 5, 6]);
});

test('undoing a delete does not revive characters hidden by an undone insertion', () => {
  const doc = new SequenceMiddleware({ author: 'alice' });
  const ins = doc.insert('XYZ'); // alice:1
  const del = doc.delete(`${ins.id}#0`); // alice:2 deletes X
  assert.equal(doc.getText(), 'YZ');

  // Undo the insertion XYZ entirely -> all three chars hidden.
  doc.undo(ins.id); // alice:3
  assert.equal(doc.getText(), '');

  // Undo the deletion too: insertion stays undone, so nothing returns.
  doc.undo(del.id); // alice:4
  assert.equal(doc.getText(), '');
  assert.equal(doc.getIntent(ins.id), 'undo');
  assert.equal(doc.getIntent(del.id), 'undo');

  // Restore the insertion; the still-active? deletion del was undone, so X returns.
  doc.redo(ins.id); // alice:5
  assert.equal(doc.getText(), 'XYZ');
});

test('deleting a character anchored as parent keeps descendant ordering stable', () => {
  const doc = new SequenceMiddleware({ author: 'alice' });
  const base = doc.insert('AB'); // alice:1 A,B at root
  const child = doc.insertAfter(`${base.id}#1`, 'X'); // alice:2 X child of B
  assert.equal(doc.getText(), 'ABX');

  // Delete B specifically: B hidden, but X (anchored to B) remains in slot.
  const delB = doc.delete(`${base.id}#1`); // alice:3
  assert.equal(doc.getText(), 'AX');
  assert.deepEqual(doc.getVisibleChars().map((c) => [c.no, c.id, c.value]), [
    [1, `${base.id}#0`, 'A'],
    [2, `${child.id}#0`, 'X'],
  ]);

  // Undo the delete -> B returns before X.
  doc.undo(delB.id);
  assert.equal(doc.getText(), 'ABX');
});

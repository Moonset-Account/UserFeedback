import { test } from 'node:test';
import assert from 'node:assert/strict';
import { SequenceMiddleware, normalizeOp, ROOT_ANCHOR } from '../src/index.js';

test('constructor rejects invalid author ids', () => {
  assert.throws(() => new SequenceMiddleware({ author: 'bad author!' }), /invalid author/);
  assert.throws(() => new SequenceMiddleware({ author: '' }), /invalid author/);
  assert.doesNotThrow(() => new SequenceMiddleware({ author: 'user_42-x' }));
  assert.equal(new SequenceMiddleware().author, 'local');
});

test('insert accepts both argument styles and rejects empty text / bad anchors', () => {
  const doc = new SequenceMiddleware({ author: 'alice' });
  const a = doc.insert('A');
  const b = doc.insert({ text: 'B', anchor: a.id + '#0' });
  assert.equal(doc.getText(), 'AB');

  assert.throws(() => doc.insert(''), /non-empty string/);
  assert.throws(() => doc.insert(123), /non-empty string/);
  assert.throws(() => doc.insert('X', 'alice:9#0'), /unknown parent anchor/);
  assert.throws(() => doc.insert('X', 42), /anchor must be/);
  assert.equal(b.anchor, 'alice:1#0');
});

test('delete accepts a single id or an array and rejects unknown/empty targets', () => {
  const doc = new SequenceMiddleware({ author: 'alice' });
  const op = doc.insert('ABC');
  assert.doesNotThrow(() => doc.delete(`${op.id}#0`));
  assert.equal(doc.getText(), 'BC');
  assert.doesNotThrow(() => doc.delete([`${op.id}#1`, `${op.id}#2`]));
  assert.equal(doc.getText(), '');

  assert.throws(() => doc.delete([]), /at least one/);
  assert.throws(() => doc.delete('nope:1#0'), /unknown target/);
  assert.throws(() => doc.delete([`${op.id}#0`, 42]), /character id string/);
});

test('undo/redo only target existing business ops owned by the local author', () => {
  const alice = new SequenceMiddleware({ author: 'alice' });
  const bob = new SequenceMiddleware({ author: 'bob' });
  const aliceInsert = alice.insert('A');
  const bobInsert = bob.insert('B');
  // Replicate each side's op so cross-author references are known.
  alice.applyOp(bobInsert);
  bob.applyOp(aliceInsert);

  assert.throws(() => alice.undo('alice:99'), /unknown referenced operation/);
  assert.throws(() => alice.undo(bobInsert.id), /only undo their own/);
  assert.throws(() => bob.redo(aliceInsert.id), /only redo their own/);

  // Meta targeting a meta op is rejected.
  const u = alice.undo(aliceInsert.id);
  assert.throws(() => alice.undo(u.id), /expected insert\/delete/);
});

test('applyOp validates wire shapes and rejects conflicting duplicate ids', () => {
  const doc = new SequenceMiddleware({ author: 'receiver' });
  assert.throws(() => doc.applyOp(null), /plain object/);
  assert.throws(() => doc.applyOp({ kind: 'frobnicate', id: 'a:1', author: 'a', seq: 1 }), /invalid operation kind/);
  assert.throws(() => doc.applyOp({ kind: 'insert', id: 'bad-id', author: 'a', seq: 1, text: 'X' }), /malformed op id/);
  assert.throws(
    () => doc.applyOp({ kind: 'insert', id: 'a:1', author: 'b', seq: 1, text: 'X' }),
    /does not match op\.author/,
  );
  assert.throws(
    () => doc.applyOp({ kind: 'insert', id: 'a:1', author: 'a', seq: 2, text: 'X' }),
    /seq must be a positive integer/,
  );
  assert.throws(
    () => doc.applyOp({ kind: 'insert', id: 'a:1', author: 'a', seq: 1, text: '' }),
    /non-empty string/,
  );
  assert.throws(
    () => doc.applyOp({ kind: 'delete', id: 'a:1', author: 'a', seq: 1, targets: [] }),
    /non-empty array/,
  );

  const op = { kind: 'insert', id: 'a:1', author: 'a', seq: 1, anchor: ROOT_ANCHOR, text: 'X' };
  assert.equal(doc.applyOp(op).status, 'applied');
  assert.throws(
    () => doc.applyOp({ ...op, text: 'Y' }),
    /conflicting payload/,
  );
});

test('normalizeOp returns detached canonical objects and dedupes delete targets', () => {
  const op = normalizeOp({
    kind: 'delete',
    id: 'a:1',
    author: 'a',
    seq: 1,
    targets: ['a:0#1', 'a:0#1', 'a:0#2'],
  });
  assert.deepEqual(op.targets, ['a:0#1', 'a:0#2']);
  op.targets.push('mutated');
  const again = normalizeOp({
    kind: 'delete',
    id: 'a:1',
    author: 'a',
    seq: 1,
    targets: ['a:0#1', 'a:0#2'],
  });
  assert.deepEqual(again.targets, ['a:0#1', 'a:0#2']);
});

test('append anchors at the last visible character and works on empty doc', () => {
  const doc = new SequenceMiddleware({ author: 'alice' });
  const first = doc.append('Hi'); // root -> "Hi"
  assert.equal(first.id, 'alice:1');
  const second = doc.append(' there'); // anchored at visible 'i' = alice:1#1
  assert.equal(second.anchor, 'alice:1#1');
  assert.equal(doc.getText(), 'Hi there');

  const empty = new SequenceMiddleware({ author: 'bob' });
  const only = empty.append('start');
  assert.equal(only.anchor, ROOT_ANCHOR);
  assert.equal(empty.getText(), 'start');
});

test('exported operations are clones that cannot corrupt internal state', () => {
  const doc = new SequenceMiddleware({ author: 'alice' });
  doc.insert('ABC');
  const ops = doc.exportOps();
  ops[0].text = 'MUTATED';
  ops.push({ fake: true });
  assert.equal(doc.getText(), 'ABC');
  assert.equal(doc.getOperations().length, 1);
});

test('getTree reports visibility flags for hidden and visible nodes', () => {
  const doc = new SequenceMiddleware({ author: 'alice' });
  const ins = doc.insert('AB'); // A = alice:1#0, B = alice:1#1, both root-anchored
  const x = doc.insertAfter(`${ins.id}#0`, 'X'); // X = alice:2#0, child of A
  doc.undo(ins.id); // hides A and B; X stays visible

  const tree = doc.getTree();
  // Every character is its own tree node; the insert's two chars are adjacent
  // root children ordered by (op id, index).
  assert.equal(tree.length, 2);
  const [nodeA, nodeB] = tree;
  assert.equal(nodeA.id, `${ins.id}#0`);
  assert.equal(nodeB.id, `${ins.id}#1`);
  assert.equal(nodeA.value, 'A');
  assert.equal(nodeB.value, 'B');
  assert.equal(nodeA.visible, false);
  assert.equal(nodeB.visible, false);
  assert.deepEqual(nodeA.children.map((n) => [n.id, n.value, n.visible]), [
    [`${x.id}#0`, 'X', true],
  ]);
  assert.deepEqual(nodeB.children, []);
});

test('ROOT_ANCHOR is exported and equals null', () => {
  assert.equal(ROOT_ANCHOR, null);
});

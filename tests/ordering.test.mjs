import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  SequenceMiddleware,
  compareOpId,
  makeOpId,
  makeCharId,
  parseCharId,
  ROOT_ANCHOR,
} from '../src/index.js';

/** Build a canonical-shaped insert op with an explicit (possibly remote) id. */
function insertOp(author, seq, text, anchor = ROOT_ANCHOR) {
  const id = makeOpId(author, seq);
  return { kind: 'insert', id, author, seq, anchor, text };
}

function applySequence(ops, author = 'tester') {
  const doc = new SequenceMiddleware({ author });
  for (const op of ops) doc.applyOp(op);
  assert.equal(doc.getPendingCount(), 0, 'all crafted dependencies should resolve');
  return doc;
}

test('compareOpId is a strict total order over <author>:<seq> ids', () => {
  assert.equal(compareOpId('alice:1', 'bob:1'), -1);
  assert.equal(compareOpId('bob:1', 'alice:1'), 1);
  assert.equal(compareOpId('alice:2', 'alice:1'), 1);
  assert.equal(compareOpId('alice:1', 'alice:2'), -1);
  assert.equal(compareOpId('alice:1', 'alice:1'), 0);

  const ids = ['bob:10', 'alice:2', 'alice:1', 'carol:1', 'alice:10'];
  assert.deepEqual([...ids].sort(compareOpId), [
    'alice:1',
    'alice:2',
    'alice:10',
    'bob:10',
    'carol:1',
  ]);

  assert.throws(() => compareOpId('not-an-id', 'alice:1'), /malformed/);
});

test('char ids encode op id and code-point index and parse back', () => {
  const id = makeCharId('alice:3', 2);
  assert.equal(id, 'alice:3#2');
  assert.deepEqual(parseCharId(id), { opId: 'alice:3', index: 2 });
  assert.throws(() => parseCharId('broken'), /malformed/);
});

test('single-author inserts assign stable char numbers and visible ordinals', () => {
  const doc = new SequenceMiddleware({ author: 'alice' });
  const op = doc.insert('Hi!');

  assert.equal(op.id, 'alice:1');
  assert.equal(doc.getText(), 'Hi!');
  assert.deepEqual(
    doc.getVisibleChars().map((c) => [c.no, c.id, c.value]),
    [
      [1, 'alice:1#0', 'H'],
      [2, 'alice:1#1', 'i'],
      [3, 'alice:1#2', '!'],
    ],
  );

  const numbering = doc.getVisibleNumbering();
  assert.equal(numbering.get('alice:1#1'), 2);
  assert.equal(doc.getChar('alice:1#2')?.value, '!');
  assert.equal(doc.getChar('alice:1#99'), undefined);
});

test('code-point-safe indexing keeps emoji as one stable character', () => {
  const doc = new SequenceMiddleware({ author: 'alice' });
  doc.insert('a😀b');
  assert.equal(doc.getText(), 'a😀b');
  assert.deepEqual(doc.getVisibleChars().map((c) => c.value), ['a', '😀', 'b']);
  assert.equal(doc.getVisibleChars()[1].id, 'alice:1#1');
});

test('same-anchor children expand in ascending operation number regardless of arrival', () => {
  // Deliberately feed the ops in descending id order.
  const ops = [
    insertOp('carol', 3, 'C'),
    insertOp('bob', 1, 'B'),
    insertOp('alice', 1, 'A'),
  ];
  const doc = applySequence(ops);

  // Comparator is (author lexicographic, then seq): alice < bob < carol.
  assert.equal(doc.getText(), 'ABC');
  assert.deepEqual(
    doc.getVisibleChars().map((c) => c.id),
    ['alice:1#0', 'bob:1#0', 'carol:3#0'],
  );

  // The same set in a different arrival order renders identically.
  const reordered = applySequence([ops[2], ops[0], ops[1]]);
  assert.equal(reordered.getText(), 'ABC');
  assert.deepEqual(
    reordered.getVisibleChars().map((c) => c.id),
    doc.getVisibleChars().map((c) => c.id),
  );
});

test('same-author sibling order follows numeric sequence, not insertion arrival', () => {
  const doc = applySequence([
    insertOp('alice', 2, 'Z'), // arrives first but has the larger number
    insertOp('alice', 1, 'A'),
  ]);
  assert.equal(doc.getText(), 'AZ'); // alice:1 block before alice:2 block
});

test('DFS pre-order expands nested anchor subtrees at each level', () => {
  const ops = [
    insertOp('a', 1, 'A', ROOT_ANCHOR),
    insertOp('b', 1, 'B', ROOT_ANCHOR),
    // Both anchored at character A (a:1#0). Sort key: a:2 < c:1 by author.
    insertOp('c', 1, 'C', makeCharId('a:1', 0)),
    insertOp('a', 2, 'D', makeCharId('a:1', 0)),
    // Deep descendant of C.
    insertOp('d', 1, 'E', makeCharId('c:1', 0)),
  ];
  const doc = applySequence(ops);

  // Expected DFS:
  //   ROOT children sorted: a:1(A-block), b:1(B)
  //   A node children sorted: a:2(D), c:1(C -> child d:1(E))
  //   => A, D, C, E, B
  assert.equal(doc.getText(), 'ADCEB');

  const tree = doc.getTree();
  assert.equal(tree.map((n) => n.value).join(''), 'AB');
  const nodeA = tree[0];
  assert.equal(nodeA.value, 'A');
  assert.deepEqual(nodeA.children.map((n) => n.value), ['D', 'C']);
  const nodeC = nodeA.children[1];
  assert.equal(nodeC.value, 'C');
  assert.deepEqual(nodeC.children.map((n) => n.value), ['E']);
});

test('a multi-character insert stays a contiguous index-ordered block at its anchor', () => {
  const doc = new SequenceMiddleware({ author: 'alice' });
  doc.insert('XY', ROOT_ANCHOR);
  // A later op anchored at the first char X must render between X and Y.
  const bob = new SequenceMiddleware({ author: 'bob' });
  bob.applyOp(doc.getOperations()[0]);
  bob.insert('Z', 'alice:1#0');
  for (const op of bob.exportOps().filter((o) => o.author === 'bob')) {
    doc.applyOp(op);
  }
  assert.equal(doc.getText(), 'XZY');
});

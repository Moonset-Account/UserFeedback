// Runnable end-to-end demonstration of the middleware semantics with local
// synthetic data. Run: npm run demo  (or node examples/narrative.mjs)
import { SequenceMiddleware } from '../src/index.js';

const line = (label, doc) => {
  const chars = doc.getVisibleChars().map((c) => `${c.no}:${c.value}(${c.id})`).join(' ');
  console.log(`  ${label.padEnd(34)} text=${JSON.stringify(doc.getText())}  [${chars}]`);
};

console.log('== 1. Parent-anchor DFS ordering across authors ==');
const alice = new SequenceMiddleware({ author: 'alice' });
const ab = alice.insert('AB'); // alice:1, root block A B
const c = alice.insert('C'); // alice:2, root block C
const bob = new SequenceMiddleware({ author: 'bob' });
for (const op of alice.exportOps()) bob.applyOp(op);
const x = bob.insert('X', `${ab.id}#1`); // anchored at B -> ABXC
for (const op of bob.exportOps().filter((o) => o.author === 'bob')) alice.applyOp(op);
line('before undo (alice replica)', alice);

console.log('\n== 2. Alice undoes her AB insertion; X anchored to B stays in slot ==');
alice.undo(ab.id); // alice:3 references alice:1
line('after undo alice:1', alice);
console.log('  tree:', JSON.stringify(alice.getTree(), null, 2));

console.log('\n== 3. Concurrent deletion of the same char; per-delete undo ==');
const da = new SequenceMiddleware({ author: 'alice' });
const doc4 = da.insert('ABCD'); // alice:1
const charB = `${doc4.id}#1`;
const aliceDelB = da.delete(charB); // alice:2
const db = new SequenceMiddleware({ author: 'bob' });
for (const op of da.exportOps()) db.applyOp(op);
const bobDelB = db.delete(charB); // bob:1 same char, concurrent delete
da.applyOp(bobDelB);
line('both deleted B (alice+bob)', da);
da.undo(aliceDelB.id); // alice:3 removes only Alice's deletion
line('Alice undoes her delete', da);
db.applyOp(da.getOperations().find((o) => o.kind === 'undo'));
db.undo(bobDelB.id); // bob:2 removes Bob's deletion
line('Bob undoes his delete (converged)', db);

console.log('\n== 4. Out-of-order delivery with dependency buffering ==');
const receiver = new SequenceMiddleware({ author: 'receiver' });
const ops = [
  { kind: 'insert', id: 'carol:1', author: 'carol', seq: 1, anchor: 'bob:1#0', text: 'C' },
  { kind: 'insert', id: 'bob:1', author: 'bob', seq: 1, anchor: 'alice:1#0', text: 'B' },
  { kind: 'undo', id: 'alice:2', author: 'alice', seq: 2, target: 'alice:1' },
  { kind: 'insert', id: 'alice:1', author: 'alice', seq: 1, anchor: null, text: 'A' },
];
for (const op of ops) {
  const r = receiver.applyOp(op);
  console.log(`  apply ${op.id.padEnd(10)} -> ${r.status}${r.missing ? ` missing=${r.missing.join(',')}` : ''}`);
}
line('final (A undone; B,C anchored chain survive)', receiver);

console.log('\nDemo complete.');

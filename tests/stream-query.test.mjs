import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  createStreamQuery,
  queryStream,
  ABSENT,
  StreamQueryError,
} from '../src/stream-query.mjs';

const open = (name, attrs) => ({ type: 'open', name, ...(attrs ? { attrs } : {}) });
const text = (value) => ({ type: 'text', value });
const close = (name) => ({ type: 'close', name });

// Sample document with BOTH nested matches and consecutive same-name siblings:
//
// root (id1, depth0)
//  item#1 (id2, depth1)
//    item#2 (id3, depth2)          nested same-name match
//      b (id4, depth3)
//    b (id5, depth2)
//  item#5 (id6, depth1)            consecutive same-name sibling of item#1
//    item#6 (id7, depth2)
//      b (id8, depth3)
//  item#8 (id9, depth1)            consecutive same-name sibling of item#5
//    b (id10, depth2)
const SAMPLE = [
  open('root'),
  open('item', { k: '1' }),
  open('item', { k: '2' }),
  open('b'),
  close('b'),
  close('item'),
  open('b'),
  close('b'),
  close('item'),
  open('item', { k: '5' }),
  open('item', { k: '6' }),
  open('b'),
  close('b'),
  close('item'),
  close('item'),
  open('item', { k: '8' }),
  open('b'),
  close('b'),
  close('item'),
  close('root'),
];

const ID = { root: 1, i1: 2, i2: 3, b4: 4, b5: 5, i5: 6, i6: 7, b8: 8, i8: 9, b10: 10 };

function ids(nodes) {
  return nodes.map((node) => node.id);
}

test('plain name selector returns nodes in stable document order', () => {
  const result = queryStream('item', SAMPLE);
  assert.deepEqual(ids(result), [ID.i1, ID.i2, ID.i5, ID.i6, ID.i8]);
  assert.ok(result.every((node) => node.name === 'item'));
  // ids are strictly increasing => document order
  assert.ok(result.every((node, i) => i === 0 || node.id > result[i - 1].id));
});

test('attrs shorthand and descriptor/function predicates', () => {
  const byAttrs = queryStream({ name: 'item', attrs: { k: '2' } }, SAMPLE);
  assert.deepEqual(ids(byAttrs), [ID.i2]);

  // b nodes at depth 2 are b5 (under item#1) and b10 (under item#8)
  const bySelf = queryStream(
    { self: (node) => node.name === 'b' && node.depth === 2 },
    SAMPLE,
  );
  assert.deepEqual(ids(bySelf), [ID.b5, ID.b10]);
});

test('ancestor condition walks the open ancestor chain', () => {
  const narrow = queryStream(
    { name: 'b', ancestor: { name: 'item', attrs: { k: '2' } } },
    SAMPLE,
  );
  assert.deepEqual(ids(narrow), [ID.b4]);

  // every b whose ancestry contains any item: all four b nodes
  const anyItem = queryStream({ name: 'b', ancestor: { name: 'item' } }, SAMPLE);
  assert.deepEqual(ids(anyItem), [ID.b4, ID.b5, ID.b8, ID.b10]);
});

test('prevSibling matches only the immediately preceding element sibling', () => {
  // b whose previous element sibling is an item: b5 (after item#2) and
  // b10 (after nothing? no — b10 is first child); only b5 qualifies.
  const afterItem = queryStream({ name: 'b', prevSibling: { name: 'item' } }, SAMPLE);
  assert.deepEqual(ids(afterItem), [ID.b5]);

  // first element child of its parent: b4, b8, b10
  const firstChildren = queryStream({ name: 'b', prevSibling: ABSENT }, SAMPLE);
  assert.deepEqual(ids(firstChildren), [ID.b4, ID.b8, ID.b10]);

  // ABSENT at top level: root has no preceding sibling
  const rootOnly = queryStream({ name: 'root', prevSibling: ABSENT }, SAMPLE);
  assert.deepEqual(ids(rootOnly), [ID.root]);

  // consecutive same-name siblings: item#5 and item#8 follow an item
  const secondItem = queryStream({ name: 'item', prevSibling: { name: 'item' } }, SAMPLE);
  assert.deepEqual(ids(secondItem), [ID.i5, ID.i8]);
});

test('text events do not count as siblings and do not disturb order', () => {
  const events = [
    open('root'),
    open('item'),
    text('leading text'),
    open('b'),
    close('b'),
    text('between'),
    open('b'),
    close('b'),
    close('item'),
    close('root'),
  ];
  // The second b still sees the first b as its immediate element sibling,
  // even though text events sit between them.
  const afterB = queryStream({ name: 'b', prevSibling: { name: 'b' } }, events);
  assert.deepEqual(ids(afterB), [4]);
  const first = queryStream({ name: 'b', prevSibling: ABSENT }, events);
  assert.deepEqual(ids(first), [3]);
});

test('hasChild is decided at close and combines with other conditions', () => {
  // items that directly contain a b: i1 (b5), i2 (b4), i6 (b8), i8 (b10)
  const withB = queryStream({ name: 'item', hasChild: { name: 'b' } }, SAMPLE);
  assert.deepEqual(ids(withB), [ID.i1, ID.i2, ID.i6, ID.i8]);

  // items that directly contain another item: i1 (i2) and i5 (i6)
  const nested = queryStream({ name: 'item', hasChild: { name: 'item' } }, SAMPLE);
  assert.deepEqual(ids(nested), [ID.i1, ID.i5]);

  // top-level items (ancestor root) that contain an item: i1 and i5
  const combined = queryStream(
    { name: 'item', ancestor: { name: 'root' }, hasChild: { name: 'item' } },
    SAMPLE,
  );
  assert.deepEqual(ids(combined), [ID.i1, ID.i5]);
});

test('pending node cannot be overtaken by a later decided hit', () => {
  // a needs a child => pending until it closes; inner b is decided at open but
  // must wait behind a in document order.
  const events = [
    open('a'),
    open('b'),
    close('b'),
    close('a'),
  ];
  const processor = createStreamQuery({ hasChild: { name: 'b' } });

  // opening a: pending head; opening b: b cannot satisfy hasChild (no child),
  // decided reject behind the still-pending a
  assert.deepEqual(ids(processor.process(events.slice(0, 2))), []);
  assert.equal(processor.state.pending, 2);

  // closing b does not decide a yet (a still open) — nothing emitted
  assert.deepEqual(ids(processor.process(events[2])), []);

  // closing a decides it (it has child b): a emits first, document order kept
  assert.deepEqual(ids(processor.process(events[3])), [1]);
});

test('a rejected pending head still releases the queue behind it in order', () => {
  // a requires a c child it never gets => rejected at close; inner b is a leaf
  // that also rejects (it cannot have a c child). Nothing matches, but the
  // pending head must not strand the entries behind it once decided.
  const events = [open('a'), open('b'), close('b'), close('a')];
  const processor = createStreamQuery({ hasChild: { name: 'c' } });
  assert.deepEqual(ids(processor.process(events.slice(0, 3))), []);
  assert.deepEqual(ids(processor.process(events[3])), []);
  assert.equal(processor.state.pending, 0);

  // Same shape, selector without child condition: every node is decided at
  // open, so the b hit is emitted immediately and is never blocked.
  const p2 = createStreamQuery('b');
  assert.deepEqual(ids(p2.process(events)), [2]);
});

test('decided inner hit cannot overtake an outer node that is still pending', () => {
  // With a child-existence selector every node stays pending until its own
  // close. Tree a > b > c: c (a leaf) closes and rejects first, then b closes
  // as a decided MATCH while its ancestor a is still open/pending. b must NOT
  // be emitted until a closes, and the final order is document order [a, b].
  const events = [
    open('a'),
    open('b'),
    open('c'),
    close('c'),
    close('b'), // b decided match here, but a is the pending queue head
    close('a'),
  ];
  const processor = createStreamQuery({ hasChild: () => true });

  assert.deepEqual(ids(processor.process(events.slice(0, 5))), []);
  assert.ok(processor.state.pending >= 2, 'a and b still retained pending');

  const emitted = processor.process(events[5]);
  assert.deepEqual(ids(emitted), [1, 2]); // a before b despite b deciding first
});

test('chunked processing at every split point equals one-shot processing', () => {
  const selectors = [
    'item',
    { name: 'b', ancestor: { name: 'item' } },
    { name: 'b', prevSibling: { name: 'item' } },
    { name: 'b', prevSibling: ABSENT },
    { name: 'item', hasChild: { name: 'b' } },
    { name: 'item', hasChild: { name: 'item' } },
    {
      name: 'item',
      ancestor: { name: 'root' },
      prevSibling: ABSENT,
      hasChild: { name: 'item' },
    },
  ];

  for (const selector of selectors) {
    const expected = ids(queryStream(selector, SAMPLE));

    // split after every event boundary (cursor may stop between any two events)
    for (let split = 1; split < SAMPLE.length; split++) {
      const processor = createStreamQuery(selector);
      const first = processor.process(SAMPLE.slice(0, split));
      const cursor = processor.save();

      // cursor must be plain JSON-serializable data
      assert.deepEqual(JSON.parse(JSON.stringify(cursor)), cursor);

      const resumed = createStreamQuery(selector);
      resumed.load(cursor);
      const second = resumed.process(SAMPLE.slice(split));
      assert.deepEqual(
        ids([...first, ...second]),
        expected,
        `selector ${JSON.stringify(selector)} split at ${split}`,
      );
    }

    // also verify feeding events one at a time
    const oneByOne = createStreamQuery(selector);
    const collected = [];
    for (const event of SAMPLE) collected.push(...oneByOne.process(event));
    assert.deepEqual(ids(collected), expected);
  }
});

test('cursor preserves pending state across multiple resume rounds', () => {
  const processor = createStreamQuery({ name: 'item', hasChild: { name: 'b' } });
  const collected = [];
  for (let i = 0; i < SAMPLE.length; i += 3) {
    collected.push(...processor.process(SAMPLE.slice(i, i + 3)));
    // round-trip the cursor through JSON after every batch
    const cursor = JSON.parse(JSON.stringify(processor.save()));
    processor.load(cursor);
  }
  assert.deepEqual(ids(collected), [ID.i1, ID.i2, ID.i6, ID.i8]);
});

test('random synthetic trees: arbitrary chunking always matches one-shot', () => {
  // Deterministic PRNG so the fuzz run is reproducible offline.
  let seed = 20261208;
  const rand = () => {
    seed = (seed * 1103515245 + 12345) & 0x7fffffff;
    return seed / 0x7fffffff;
  };
  const NAMES = ['a', 'b', 'item', 'c'];

  function randomEvents(maxDepth) {
    const events = [];
    const walk = (depth) => {
      const children = Math.floor(rand() * 4); // 0..3 children
      for (let i = 0; i < children; i += 1) {
        const name = NAMES[Math.floor(rand() * NAMES.length)];
        events.push(open(name, rand() < 0.5 ? { k: String(i) } : undefined));
        if (depth < maxDepth && rand() < 0.7) walk(depth + 1);
        if (rand() < 0.4) events.push(text('t'));
        events.push(close(name));
      }
    };
    events.push(open('root'));
    walk(1);
    events.push(close('root'));
    return events;
  }

  const selectors = [
    'b',
    { name: 'item', ancestor: { name: 'a' } },
    { name: 'b', prevSibling: ABSENT },
    { name: 'b', prevSibling: { name: 'item' } },
    { hasChild: { name: 'b' } },
    { name: 'item', hasChild: { name: 'item' }, prevSibling: ABSENT },
  ];

  for (let tree = 0; tree < 40; tree += 1) {
    const events = randomEvents(4);
    for (const selector of selectors) {
      const expected = ids(queryStream(selector, events));

      // random cut points, resume through JSON cursor at each cut
      const processor = createStreamQuery(selector);
      const collected = [];
      let cursor = 0;
      while (cursor < events.length) {
        const step = 1 + Math.floor(rand() * 4);
        const slice = events.slice(cursor, cursor + step);
        collected.push(...processor.process(slice));
        cursor += step;
        const saved = JSON.parse(JSON.stringify(processor.save()));
        processor.load(saved);
      }
      assert.deepEqual(ids(collected), expected,
        `fuzz tree ${tree} selector ${JSON.stringify(selector)}`);

      // emitted ids must always be strictly increasing (document order)
      assert.ok(collected.every((n, i) => i === 0 || n.id > collected[i - 1].id));
    }
  }
});

test('root close releases decided context; processor can take another tree', () => {
  const processor = createStreamQuery('b');
  processor.process(SAMPLE);
  assert.equal(processor.state.openDepth, 0);
  assert.equal(processor.state.pending, 0);

  const secondTree = [open('root'), open('b'), close('b'), close('root')];
  const result = processor.process(secondTree);
  // ids restart from 1 because the retained context was released
  assert.deepEqual(ids(result), [2]);
});

test('snapshot shape is stable', () => {
  const [node] = queryStream({ name: 'item', attrs: { k: '6' } }, SAMPLE);
  assert.deepEqual(node, { id: ID.i6, name: 'item', attrs: { k: '6' }, depth: 2 });
});

test('empty input and no-match input produce empty output', () => {
  const processor = createStreamQuery('nope');
  assert.deepEqual(processor.process([]), []);
  assert.deepEqual(ids(processor.process(SAMPLE)), []);
});

test('malformed events and unbalanced closes are rejected', () => {
  assert.throws(() => createStreamQuery(42), StreamQueryError);
  assert.throws(() => createStreamQuery('x').process({ type: 'bogus' }), StreamQueryError);
  assert.throws(() => createStreamQuery('x').process({ type: 'open' }), StreamQueryError);
  assert.throws(
    () => createStreamQuery('x').process({ type: 'open', name: 'a', attrs: 1 }),
    StreamQueryError,
  );
  assert.throws(() => createStreamQuery('x').process({ type: 'text', value: 1 }), StreamQueryError);
  assert.throws(() => createStreamQuery('x').process(close('a')), StreamQueryError);

  const mismatch = createStreamQuery('x');
  mismatch.process(open('a'));
  assert.throws(() => mismatch.process(close('b')), StreamQueryError);
});

test('invalid cursors are rejected', () => {
  const processor = createStreamQuery('x');
  assert.throws(() => processor.load({}), StreamQueryError);
  assert.throws(
    () => processor.load({ version: 1, frames: [], stack: [99], queue: [] }),
    StreamQueryError,
  );
  assert.throws(
    () =>
      processor.load({ version: 1, frames: [], stack: [], queue: [{ id: 1, state: 'bad' }] }),
    StreamQueryError,
  );
});

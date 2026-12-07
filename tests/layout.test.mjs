import { test } from 'node:test';
import assert from 'node:assert/strict';
import { computeLayout, createLayoutEngine, roundUp } from '../src/layout.mjs';

const B = {
  u8: { kind: 'basic', name: 'u8', size: 1, align: 1 },
  u16: { kind: 'basic', name: 'u16', size: 2, align: 2 },
  u32: { kind: 'basic', name: 'u32', size: 4, align: 4 },
  u64: { kind: 'basic', name: 'u64', size: 8, align: 8 },
};

test('basic types expose given size and alignment', () => {
  const layout = computeLayout(B.u32, {});
  assert.deepEqual(
    { size: layout.size, align: layout.align, kind: layout.kind },
    { size: 4, align: 4, kind: 'basic' },
  );
});

test('record inserts padding between fields and a trailing pad', () => {
  const rec = {
    kind: 'record',
    name: 'R',
    fields: [
      { name: 'a', type: B.u8, public: true },
      { name: 'b', type: B.u32, public: false },
      { name: 'c', type: B.u8, public: true },
    ],
  };
  const layout = computeLayout(rec, {});
  assert.equal(layout.fields[0].offset, 0);
  assert.equal(layout.fields[1].offset, 4);
  assert.equal(layout.fields[2].offset, 8);
  assert.equal(layout.size, 12);
  assert.equal(layout.align, 4);
});

test('roundUp helper follows alignment multiples', () => {
  assert.equal(roundUp(0, 4), 0);
  assert.equal(roundUp(1, 4), 4);
  assert.equal(roundUp(4, 4), 4);
  assert.equal(roundUp(5, 1), 5);
});

test('nested records align by their strongest member', () => {
  const inner = {
    kind: 'record',
    name: 'Inner',
    fields: [
      { name: 'x', type: B.u8, public: true },
      { name: 'y', type: B.u32, public: false },
    ],
  };
  const outer = {
    kind: 'record',
    name: 'Outer',
    fields: [
      { name: 'flag', type: B.u8, public: true },
      { name: 'inner', type: inner, public: false },
    ],
  };
  const layout = computeLayout(outer, {});
  assert.equal(layout.fields[0].offset, 0);
  assert.equal(layout.fields[1].offset, 4);
  assert.equal(layout.fields[1].layout.size, 8);
  assert.equal(layout.size, 12);
});

test('union overlays members at zero and sizes to the largest member', () => {
  const u = {
    kind: 'union',
    name: 'U',
    members: [
      { name: 'small', type: B.u8 },
      { name: 'big', type: B.u64 },
      { name: 'mid', type: B.u16 },
    ],
  };
  const layout = computeLayout(u, {});
  assert.ok(layout.members.every((m) => m.offset === 0));
  assert.equal(layout.size, 8);
  assert.equal(layout.align, 8);
});

test('union inside a record forces member alignment padding', () => {
  const u = { kind: 'union', name: 'U', members: [{ name: 'a', type: B.u32 }] };
  const rec = {
    kind: 'record',
    name: 'R',
    fields: [
      { name: 'head', type: B.u8, public: true },
      { name: 'body', type: u, public: false },
      { name: 'tail', type: B.u8, public: true },
    ],
  };
  const layout = computeLayout(rec, {});
  assert.equal(layout.fields[1].offset, 4);
  assert.equal(layout.fields[2].offset, 8);
  assert.equal(layout.size, 12);
});

test('fixed-length arrays stride by element size and keep element alignment', () => {
  const arr = { kind: 'array', element: B.u32, length: 3 };
  const layout = computeLayout(arr, {});
  assert.equal(layout.size, 12);
  assert.equal(layout.align, 4);
  assert.equal(layout.kind, 'array');

  const rec = {
    kind: 'record',
    name: 'R',
    fields: [
      { name: 'n', type: B.u8, public: true },
      { name: 'vec', type: arr, public: true },
    ],
  };
  const recLayout = computeLayout(rec, {});
  assert.equal(recLayout.fields[1].offset, 4);
  assert.equal(recLayout.size, 16);
});

test('arrays of records lay each element out contiguously after alignment', () => {
  const inner = {
    kind: 'record',
    name: 'Inner',
    fields: [{ name: 'v', type: B.u32, public: true }],
  };
  const arr = { kind: 'array', element: inner, length: 2 };
  const layout = computeLayout(arr, {});
  assert.equal(layout.size, 8);
  assert.equal(layout.element.size, 4);
});

test('empty records and unions have zero size with alignment one', () => {
  const emptyRec = computeLayout({ kind: 'record', fields: [] }, {});
  assert.deepEqual({ size: emptyRec.size, align: emptyRec.align }, { size: 0, align: 1 });
  const emptyUnion = computeLayout({ kind: 'union', members: [] }, {});
  assert.deepEqual({ size: emptyUnion.size, align: emptyUnion.align }, { size: 0, align: 1 });
});

test('zero-length arrays occupy no bytes but retain element alignment', () => {
  const layout = computeLayout({ kind: 'array', element: B.u64, length: 0 }, {});
  assert.equal(layout.size, 0);
  assert.equal(layout.align, 8);
  const rec = computeLayout(
    {
      kind: 'record',
      fields: [
        { name: 'a', type: B.u8, public: true },
        { name: 'none', type: { kind: 'array', element: B.u64, length: 0 }, public: true },
        { name: 'b', type: B.u8, public: true },
      ],
    },
    {},
  );
  // The empty array keeps element alignment: it is placed at the first
  // 8-aligned slot and occupies zero bytes there.
  assert.equal(rec.fields[1].offset, 8);
  assert.equal(rec.fields[1].layout.size, 0);
  assert.equal(rec.fields[2].offset, 8);
  assert.equal(rec.size, 16);
});

test('secret name resolves through the assignment and nowhere else', () => {
  const registry = {
    ...B,
    Holder: {
      kind: 'record',
      fields: [{ name: 'slot', type: 'Mystery', public: false }],
    },
  };
  const asU8 = createLayoutEngine(registry, { Mystery: B.u8 }).layoutOf('Holder');
  const asU64 = createLayoutEngine(registry, { Mystery: B.u64 }).layoutOf('Holder');
  assert.equal(asU8.size, 1);
  assert.equal(asU64.size, 8);
  assert.throws(
    () => createLayoutEngine(registry, {}).layoutOf('Holder'),
    /unknown type name: Mystery/,
  );
});

test('same secret name shared by two records resolves identically', () => {
  const registry = {
    ...B,
    A: { kind: 'record', fields: [{ name: 's', type: 'K', public: false }] },
    Z: { kind: 'record', fields: [{ name: 's', type: 'K', public: false }] },
  };
  const engine = createLayoutEngine(registry, { K: B.u32 });
  assert.equal(engine.layoutOf('A').fields[0].layout.size, 4);
  assert.equal(engine.layoutOf('Z').fields[0].layout.size, 4);
});

test('recursive type references are rejected', () => {
  const registry = {
    Node: {
      kind: 'record',
      fields: [{ name: 'next', type: 'Node', public: false }],
    },
  };
  assert.throws(
    () => createLayoutEngine(registry, {}).layoutOf('Node'),
    /recursive type reference/,
  );
});

test('basic type size must be a multiple of alignment', () => {
  assert.throws(
    () => computeLayout({ kind: 'basic', name: 'bad', size: 3, align: 2 }, {}),
    /multiple of alignment/,
  );
});

test('named registry references are resolved transitively', () => {
  const registry = {
    ...B,
    Pair: {
      kind: 'record',
      fields: [
        { name: 'lo', type: 'u16', public: true },
        { name: 'hi', type: 'u16', public: true },
      ],
    },
    Wrap: {
      kind: 'record',
      fields: [{ name: 'pair', type: 'Pair', public: true }],
    },
  };
  const layout = computeLayout('Wrap', registry);
  assert.equal(layout.size, 4);
  assert.equal(layout.fields[0].layout.fields[1].offset, 2);
});

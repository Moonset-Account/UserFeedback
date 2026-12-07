import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createLayoutEngine } from '../src/layout.mjs';
import {
  observeRecord,
  buildObservationMap,
  observationMatches,
} from '../src/observe.mjs';

const B = {
  u8: { kind: 'basic', name: 'u8', size: 1, align: 1 },
  u16: { kind: 'basic', name: 'u16', size: 2, align: 2 },
  u32: { kind: 'basic', name: 'u32', size: 4, align: 4 },
};

test('only public fields produce offset observations, plus total size', () => {
  const registry = {
    ...B,
    R: {
      kind: 'record',
      fields: [
        { name: 'pubA', type: 'u8', public: true },
        { name: 'secret', type: 'u32', public: false },
        { name: 'pubB', type: 'u16', public: true },
      ],
    },
  };
  const layout = createLayoutEngine(registry).layoutOf('R');
  const obs = observeRecord('R', layout);
  assert.equal(obs.record, 'R');
  // pubA@0, pad 1..3, secret@4..7, pubB@8..9, trailing pad to multiple of 4.
  assert.equal(obs.size, 12);
  assert.deepEqual(obs.offsets, [
    { path: 'pubA', offset: 0 },
    { path: 'pubB', offset: 8 },
  ]);
});

test('public sub-fields of nested private records remain visible by path', () => {
  const registry = {
    ...B,
    Inner: {
      kind: 'record',
      fields: [
        { name: 'hidden', type: 'u32', public: false },
        { name: 'visible', type: 'u8', public: true },
      ],
    },
    Outer: {
      kind: 'record',
      fields: [
        { name: 'head', type: 'u8', public: true },
        { name: 'inner', type: 'Inner', public: false },
      ],
    },
  };
  const obs = observeRecord('Outer', createLayoutEngine(registry).layoutOf('Outer'));
  assert.deepEqual(obs.offsets, [
    { path: 'head', offset: 0 },
    { path: 'inner.visible', offset: 8 },
  ]);
  assert.equal(obs.size, 12);
});

test('union members are namespaced in paths and share offset zero', () => {
  const registry = {
    ...B,
    One: {
      kind: 'record',
      fields: [{ name: 'flag', type: 'u8', public: true }],
    },
    U: {
      kind: 'union',
      members: [
        { name: 'one', type: 'One' },
        { name: 'four', type: 'u32' },
      ],
    },
    R: {
      kind: 'record',
      fields: [
        { name: 'tag', type: 'u8', public: true },
        { name: 'value', type: 'U', public: false },
      ],
    },
  };
  const obs = observeRecord('R', createLayoutEngine(registry).layoutOf('R'));
  assert.deepEqual(obs.offsets, [
    { path: 'tag', offset: 0 },
    { path: 'value.one.flag', offset: 4 },
  ]);
});

test('array element paths include indices and stride by element size', () => {
  const registry = {
    ...B,
    Cell: {
      kind: 'record',
      fields: [{ name: 'tick', type: 'u32', public: true }],
    },
    R: {
      kind: 'record',
      fields: [
        { name: 'n', type: 'u8', public: true },
        { name: 'cells', type: { kind: 'array', element: 'Cell', length: 2 }, public: false },
      ],
    },
  };
  const obs = observeRecord('R', createLayoutEngine(registry).layoutOf('R'));
  assert.deepEqual(obs.offsets, [
    { path: 'cells[0].tick', offset: 4 },
    { path: 'cells[1].tick', offset: 8 },
    { path: 'n', offset: 0 },
  ]);
});

test('record with no public fields only exposes its size', () => {
  const registry = {
    ...B,
    R: {
      kind: 'record',
      fields: [{ name: 'hidden', type: 'u32', public: false }],
    },
  };
  const obs = observeRecord('R', createLayoutEngine(registry).layoutOf('R'));
  assert.deepEqual(obs.offsets, []);
  assert.equal(obs.size, 4);
});

test('observationMatches compares size and the full offset list', () => {
  const registry = {
    ...B,
    R: {
      kind: 'record',
      fields: [
        { name: 'a', type: 'u8', public: true },
        { name: 'b', type: 'u32', public: true },
      ],
    },
  };
  const obs = observeRecord('R', createLayoutEngine(registry).layoutOf('R'));
  assert.equal(observationMatches(obs, { ...obs, offsets: [...obs.offsets] }), true);
  assert.equal(observationMatches(obs, { ...obs, size: obs.size + 1 }), false);
  assert.equal(
    observationMatches(obs, { ...obs, offsets: [{ path: 'a', offset: 1 }] }),
    false,
  );
  assert.equal(observationMatches(obs, { ...obs, record: 'Other' }), false);
});

test('buildObservationMap covers every requested root record', () => {
  const registry = {
    ...B,
    A: { kind: 'record', fields: [{ name: 'x', type: 'u8', public: true }] },
    B2: { kind: 'record', fields: [{ name: 'y', type: 'u16', public: true }] },
  };
  const map = buildObservationMap(createLayoutEngine(registry), ['A', 'B2']);
  assert.deepEqual([...map.keys()].sort(), ['A', 'B2']);
  assert.equal(map.get('B2').size, 2);
});

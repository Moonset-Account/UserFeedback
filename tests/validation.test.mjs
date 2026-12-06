import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createSymbolicationIndex } from '../src/index.js';
import { node, program, unit } from './helpers.mjs';

const MAIN = program('val-build', 'x86_64', [
  { name: '.text', fileStart: 0x1000, fileEnd: 0x3000, runtimeBase: 0x100000 },
]);

function fresh() {
  const idx = createSymbolicationIndex();
  idx.registerMainProgram(MAIN);
  return idx;
}

test('a unit with no ranges or no roots is rejected', () => {
  const idx = fresh();
  assert.throws(
    () => idx.registerDebugUnit(unit('no-ranges', 'val-build', 'x86_64', 'id', [], [node('f', 'a.c', 1, [0x1000, 0x2000])])),
    (err) => err.code === 'INVALID_INPUT',
  );
  assert.throws(
    () => idx.registerDebugUnit(unit('no-roots', 'val-build', 'x86_64', 'id', [[0x1000, 0x2000]], [])),
    (err) => err.code === 'INVALID_INPUT',
  );
  assert.equal(idx.listUnits().length, 0);
});

test('overlapping or empty declared unit ranges are rejected', () => {
  const idx = fresh();
  assert.throws(
    () =>
      idx.registerDebugUnit(
        unit('overlap', 'val-build', 'x86_64', 'id', [[0x1000, 0x1500], [0x1200, 0x1800]], [
          node('f', 'a.c', 1, [0x1000, 0x1500]),
        ]),
      ),
    (err) => err.code === 'INVALID_INPUT',
  );
  assert.throws(
    () =>
      idx.registerDebugUnit(
        unit('empty', 'val-build', 'x86_64', 'id', [[0x1000, 0x1000]], [node('f', 'a.c', 1, [0x1000, 0x1800])]),
      ),
    (err) => err.code === 'INVALID_INPUT',
  );
});

test('a node range outside the declared ranges is rejected', () => {
  const idx = fresh();
  assert.throws(
    () =>
      idx.registerDebugUnit(
        unit('outside', 'val-build', 'x86_64', 'id', [[0x1000, 0x2000]], [
          node('f', 'a.c', 1, [0x1800, 0x2500]),
        ]),
      ),
    (err) => err.code === 'INVALID_INPUT',
  );
});

test('sibling inline ranges must not overlap', () => {
  const idx = fresh();
  assert.throws(
    () =>
      idx.registerDebugUnit(
        unit('sibling-overlap', 'val-build', 'x86_64', 'id', [[0x1000, 0x3000]], [
          node('outer', 'o.c', 1, [0x1000, 0x3000], [
            node('a', 'a.c', 2, [0x1400, 0x1800]),
            node('b', 'b.c', 3, [0x1600, 0x1a00]),
          ]),
        ]),
      ),
    (err) => err.code === 'INVALID_INPUT',
  );
});

test('adjacent sibling inline ranges are accepted and each owns its half-open span', () => {
  const idx = fresh();
  idx.registerDebugUnit(
    unit('adjacent', 'val-build', 'x86_64', 'id', [[0x1000, 0x3000]], [
      node('outer', 'o.c', 1, [0x1000, 0x3000], [
        node('a', 'a.c', 2, [0x1400, 0x1600]),
        node('b', 'b.c', 3, [0x1600, 0x1800]),
      ]),
    ]),
  );
  const inA = idx.symbolicate({ buildId: 'val-build', arch: 'x86_64', address: 0x100000 + 0x500 });
  assert.deepEqual(inA.frames.map((f) => f.function), ['outer', 'a']);
  const inB = idx.symbolicate({ buildId: 'val-build', arch: 'x86_64', address: 0x100000 + 0x600 });
  assert.deepEqual(inB.frames.map((f) => f.function), ['outer', 'b']);
});

test('a child range equal to its parent is rejected as a degenerate inline frame', () => {
  const idx = fresh();
  assert.throws(
    () =>
      idx.registerDebugUnit(
        unit('degenerate', 'val-build', 'x86_64', 'id', [[0x1000, 0x3000]], [
          node('outer', 'o.c', 1, [0x1000, 0x2000], [node('same', 's.c', 2, [0x1000, 0x2000])]),
        ]),
      ),
    (err) => err.code === 'INVALID_INPUT',
  );
});

test('root function ranges must not overlap within one unit', () => {
  const idx = fresh();
  assert.throws(
    () =>
      idx.registerDebugUnit(
        unit('root-overlap', 'val-build', 'x86_64', 'id', [[0x1000, 0x3000]], [
          node('a', 'a.c', 1, [0x1000, 0x2000]),
          node('b', 'b.c', 2, [0x1800, 0x3000]),
        ]),
      ),
    (err) => err.code === 'INVALID_INPUT',
  );
});

test('node lines must be 1-based and columns may be zero or omitted', () => {
  const idx = fresh();
  assert.throws(
    () =>
      idx.registerDebugUnit(
        unit('line-zero', 'val-build', 'x86_64', 'id', [[0x1000, 0x2000]], [
          node('f', 'a.c', 0, [0x1000, 0x2000]),
        ]),
      ),
    (err) => err.code === 'INVALID_INPUT',
  );
  idx.registerDebugUnit(
    unit('col-zero', 'val-build', 'x86_64', 'id2', [[0x2000, 0x2200]], [
      node('f', 'a.c', 1, [0x2000, 0x2200], [], 0),
    ]),
  );
  assert.equal(idx.symbolicate({ buildId: 'val-build', arch: 'x86_64', address: 0x100000 + 0x1100 }).status, 'resolved');
});

test('an inline tree deeper than the limit is rejected', () => {
  const idx = fresh();
  let deepest = node('leaf', 'l.c', 1, [0x1500, 0x1600]);
  for (let i = 0; i < 70; i += 1) {
    deepest = node(`n${i}`, 'n.c', i + 1, [0x1400, 0x1800], [deepest]);
  }
  assert.throws(
    () => idx.registerDebugUnit(unit('deep', 'val-build', 'x86_64', 'id', [[0x1000, 0x3000]], [deepest])),
    (err) => err.code === 'INVALID_INPUT',
  );
});

test('address equal to the unit range end is outside that unit', () => {
  const idx = fresh();
  idx.registerDebugUnit(
    unit('half', 'val-build', 'x86_64', 'id', [[0x1400, 0x1600]], [
      node('f', 'f.c', 1, [0x1400, 0x1600]),
    ]),
  );
  const inside = idx.symbolicate({ buildId: 'val-build', arch: 'x86_64', address: 0x100000 + 0x500 });
  assert.equal(inside.status, 'resolved');
  const atEnd = idx.symbolicate({ buildId: 'val-build', arch: 'x86_64', address: 0x100000 + 0x600 });
  assert.equal(atEnd.status, 'unmapped');
  assert.equal(atEnd.reason, 'NO_DEBUG_INFO');
});

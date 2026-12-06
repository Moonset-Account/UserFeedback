import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createSymbolicationIndex, IndexError } from '../src/index.js';
import { node, program, textRuntime, unit } from './helpers.mjs';

const MAIN = program('amb-build', 'x86_64', [
  { name: '.text', fileStart: 0x1000, fileEnd: 0x3000, runtimeBase: 0x100000 },
]);

function chainSummary(result) {
  return result.interpretations.map((interp) => ({
    units: interp.units.map((u) => u.unitId),
    frames: interp.frames.map((f) => f.function),
  }));
}

test('two verified units with identical nested chains collapse to one resolution', () => {
  const idx = createSymbolicationIndex();
  idx.registerMainProgram(MAIN);
  idx.registerDebugUnit(
    unit('outer-file', 'amb-build', 'x86_64', 'sha256:outer', [[0x1000, 0x3000]], [
      node('f', 'f.c', 10, [0x1400, 0x1600]),
    ]),
  );
  idx.registerDebugUnit(
    unit('inner-file', 'amb-build', 'x86_64', 'sha256:inner', [[0x1400, 0x1600]], [
      node('f', 'f.c', 10, [0x1400, 0x1600], [node('g', 'g.c', 20, [0x1450, 0x1550])]),
    ]),
  );
  const result = idx.symbolicate({ buildId: 'amb-build', arch: 'x86_64', address: textRuntime(0x1500) });
  assert.equal(result.status, 'resolved');
  assert.equal(result.inline, true);
  assert.deepEqual(result.frames.map((f) => f.function), ['f', 'g']);
  assert.deepEqual(result.units.map((u) => u.unitId), ['outer-file', 'inner-file']);
});

test('two verified units with non-nestable interpretations are kept ambiguous', () => {
  const idx = createSymbolicationIndex();
  idx.registerMainProgram(MAIN);
  idx.registerDebugUnit(
    unit('first', 'amb-build', 'x86_64', 'sha256:first', [[0x1000, 0x3000]], [
      node('alpha', 'a.c', 11, [0x1400, 0x1600]),
    ]),
  );
  idx.registerDebugUnit(
    unit('second', 'amb-build', 'x86_64', 'sha256:second', [[0x1000, 0x3000]], [
      node('beta', 'b.c', 22, [0x1400, 0x1600]),
    ]),
  );
  const result = idx.symbolicate({ buildId: 'amb-build', arch: 'x86_64', address: textRuntime(0x1500) });
  assert.equal(result.status, 'ambiguous');
  assert.equal(result.reason, 'CONFLICTING_INTERPRETATIONS');
  assert.deepEqual(chainSummary(result), [
    { units: ['first'], frames: ['alpha'] },
    { units: ['second'], frames: ['beta'] },
  ]);
});

test('an earlier interpretation is never silently overwritten by a later file', () => {
  const idx = createSymbolicationIndex();
  idx.registerMainProgram(MAIN);
  idx.registerDebugUnit(
    unit('early', 'amb-build', 'x86_64', 'sha256:early', [[0x1000, 0x3000]], [
      node('earlyFn', 'early.c', 5, [0x1400, 0x1600]),
    ]),
  );
  const before = idx.symbolicate({ buildId: 'amb-build', arch: 'x86_64', address: textRuntime(0x1500) });
  assert.equal(before.status, 'resolved');
  assert.deepEqual(before.frames.map((f) => f.function), ['earlyFn']);

  idx.registerDebugUnit(
    unit('late', 'amb-build', 'x86_64', 'sha256:late', [[0x1000, 0x3000]], [
      node('lateFn', 'late.c', 6, [0x1400, 0x1600]),
    ]),
  );
  const after = idx.symbolicate({ buildId: 'amb-build', arch: 'x86_64', address: textRuntime(0x1500) });

  // Both readings survive, in registration order, and no "last writer wins".
  assert.equal(after.status, 'ambiguous');
  assert.deepEqual(chainSummary(after), [
    { units: ['early'], frames: ['earlyFn'] },
    { units: ['late'], frames: ['lateFn'] },
  ]);
});

test('an ambiguity that disagrees only in the middle of the chain is still ambiguity', () => {
  const idx = createSymbolicationIndex();
  idx.registerMainProgram(MAIN);
  idx.registerDebugUnit(
    unit('u1', 'amb-build', 'x86_64', 'sha256:u1', [[0x1000, 0x3000]], [
      node('root', 'r.c', 1, [0x1400, 0x1600], [node('midA', 'm.c', 2, [0x1450, 0x1550])]),
    ]),
  );
  idx.registerDebugUnit(
    unit('u2', 'amb-build', 'x86_64', 'sha256:u2', [[0x1000, 0x3000]], [
      node('root', 'r.c', 1, [0x1400, 0x1600], [node('midB', 'm.c', 3, [0x1450, 0x1550])]),
    ]),
  );
  const result = idx.symbolicate({ buildId: 'amb-build', arch: 'x86_64', address: textRuntime(0x1500) });
  assert.equal(result.status, 'ambiguous');
  assert.deepEqual(result.interpretations.map((i) => i.frames.length), [2, 2]);
});

test('a nested prefix is a subset of a longer nested chain, not an ambiguity', () => {
  const idx = createSymbolicationIndex();
  idx.registerMainProgram(MAIN);
  idx.registerDebugUnit(
    unit('short', 'amb-build', 'x86_64', 'sha256:short', [[0x1000, 0x3000]], [
      node('fn', 'f.c', 10, [0x1400, 0x1600]),
      node('otherRoot', 'o.c', 1, [0x1000, 0x1400]),
    ]),
  );
  idx.registerDebugUnit(
    unit('long', 'amb-build', 'x86_64', 'sha256:long', [[0x1000, 0x3000]], [
      node('fn', 'f.c', 10, [0x1400, 0x1600], [node('callee', 'c.c', 30, [0x1450, 0x1550])]),
      node('otherRoot2', 'o.c', 1, [0x1000, 0x1400]),
    ]),
  );
  const result = idx.symbolicate({ buildId: 'amb-build', arch: 'x86_64', address: textRuntime(0x1500) });
  assert.equal(result.status, 'resolved');
  assert.deepEqual(result.frames.map((f) => f.function), ['fn', 'callee']);
});

test('ambiguity also survives a supplement re-query of an earlier recorded crash', () => {
  const idx = createSymbolicationIndex();
  idx.registerMainProgram(MAIN);
  idx.registerDebugUnit(
    unit('recorded', 'amb-build', 'x86_64', 'sha256:rec', [[0x1000, 0x3000]], [
      node('recordedFn', 'rec.c', 1, [0x1400, 0x1600]),
    ]),
  );
  const rec = idx.recordCrash({
    crashId: 'amb',
    buildId: 'amb-build',
    arch: 'x86_64',
    address: textRuntime(0x1500),
  });
  assert.equal(rec.result.status, 'resolved');

  idx.registerDebugUnit(
    unit('conflict', 'amb-build', 'x86_64', 'sha256:conflict', [[0x1000, 0x3000]], [
      node('conflictFn', 'c.c', 2, [0x1400, 0x1600]),
    ]),
  );
  const after = idx.resolveRecord('amb');
  assert.equal(after.status, 'ambiguous');
  assert.deepEqual(chainSummary(after), [
    { units: ['recorded'], frames: ['recordedFn'] },
    { units: ['conflict'], frames: ['conflictFn'] },
  ]);
});

test('two units covering an address but only one having a matching root chain resolves from the covering one', () => {
  const idx = createSymbolicationIndex();
  idx.registerMainProgram(MAIN);
  idx.registerDebugUnit(
    unit('has-root', 'amb-build', 'x86_64', 'sha256:root', [[0x1400, 0x1600]], [
      node('realFn', 'r.c', 1, [0x1400, 0x1600]),
    ]),
  );
  idx.registerDebugUnit(
    unit('no-root', 'amb-build', 'x86_64', 'sha256:noroot', [[0x1000, 0x3000]], [
      node('elsewhere', 'e.c', 1, [0x2000, 0x3000]),
    ]),
  );
  const result = idx.symbolicate({ buildId: 'amb-build', arch: 'x86_64', address: textRuntime(0x1500) });
  assert.equal(result.status, 'resolved');
  assert.deepEqual(result.frames.map((f) => f.function), ['realFn']);
});

test('re-registering a unit id with different content is rejected rather than overwriting', () => {
  const idx = createSymbolicationIndex();
  idx.registerMainProgram(MAIN);
  idx.registerDebugUnit(
    unit('stable-id', 'amb-build', 'x86_64', 'sha256:x', [[0x1400, 0x1600]], [
      node('firstFn', 'f.c', 1, [0x1400, 0x1600]),
    ]),
  );
  assert.throws(
    () =>
      idx.registerDebugUnit(
        unit('stable-id', 'amb-build', 'x86_64', 'sha256:x', [[0x1400, 0x1600]], [
          node('secondFn', 'f.c', 2, [0x1400, 0x1600]),
        ]),
      ),
    (err) => err instanceof IndexError && err.code === 'UNIT_CONTENT_MISMATCH',
  );
  // The original still resolves.
  const result = idx.symbolicate({ buildId: 'amb-build', arch: 'x86_64', address: textRuntime(0x1500) });
  assert.deepEqual(result.frames.map((f) => f.function), ['firstFn']);
});

test('an identical re-registration is idempotent', () => {
  const idx = createSymbolicationIndex();
  idx.registerMainProgram(MAIN);
  const u = unit('idem', 'amb-build', 'x86_64', 'sha256:idem', [[0x1400, 0x1600]], [
    node('f', 'f.c', 1, [0x1400, 0x1600]),
  ]);
  const first = idx.registerDebugUnit(u);
  const second = idx.registerDebugUnit(u);
  assert.deepEqual(first, second);
  assert.equal(idx.listUnits().length, 1);
});

test('a unit id reused across build id or arch is rejected', () => {
  const idx = createSymbolicationIndex();
  idx.registerMainProgram(MAIN);
  idx.registerDebugUnit(
    unit('reuse', 'amb-build', 'x86_64', 'sha256:a', [[0x1400, 0x1600]], [
      node('f', 'f.c', 1, [0x1400, 0x1600]),
    ]),
  );
  assert.throws(
    () =>
      idx.registerDebugUnit(
        unit('reuse', 'amb-build', 'arm64', 'sha256:a', [[0x1400, 0x1600]], [
          node('f', 'f.c', 1, [0x1400, 0x1600]),
        ]),
      ),
    (err) => err.code === 'UNIT_ID_CONFLICT',
  );
});

import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createSymbolicationIndex, IndexError } from '../src/index.js';
import { node, program, textRuntime, unit } from './helpers.mjs';

const MAIN = program('late-build', 'x86_64', [
  { name: '.text', fileStart: 0x1000, fileEnd: 0x3000, runtimeBase: 0x100000 },
]);

test('a crash recorded before its companion arrives re-resolves after the supplement', () => {
  const idx = createSymbolicationIndex();
  idx.registerMainProgram(MAIN);

  const recorded = idx.recordCrash({
    crashId: 'c1',
    buildId: 'late-build',
    arch: 'x86_64',
    address: textRuntime(0x1500),
  });
  assert.equal(recorded.result.status, 'unmapped');
  assert.equal(recorded.result.reason, 'NO_DEBUG_INFO');

  // Nothing else resolves yet: re-querying before the supplement stays unmapped.
  const stillMissing = idx.resolveRecord('c1');
  assert.equal(stillMissing.status, 'unmapped');
  assert.equal(stillMissing.reason, 'NO_DEBUG_INFO');

  idx.registerDebugUnit(
    unit('late-supplement', 'late-build', 'x86_64', 'sha256:late', [[0x1000, 0x3000]], [
      node('late_fn', 'late.c', 123, [0x1400, 0x1600]),
    ]),
  );

  const after = idx.resolveRecord('c1');
  assert.equal(after.status, 'resolved');
  assert.equal(after.fileAddress, '0x1500');
  assert.deepEqual(after.frames.map((f) => f.function), ['late_fn']);
  assert.deepEqual(after.units.map((u) => u.unitId), ['late-supplement']);
});

test('resolveRecord carries the record identity through the result', () => {
  const idx = createSymbolicationIndex();
  idx.registerMainProgram(MAIN);
  idx.recordCrash({ crashId: 'c2', buildId: 'late-build', arch: 'x86_64', address: textRuntime(0x2000) });
  const result = idx.resolveRecord('c2');
  assert.equal(result.recordId, 'c2');
  assert.equal(result.buildId, 'late-build');
  assert.equal(result.arch, 'x86_64');
  assert.equal(result.address, '0x101000');
});

test('auto-assigned crash ids are distinct and listable', () => {
  const idx = createSymbolicationIndex();
  idx.registerMainProgram(MAIN);
  const a = idx.recordCrash({ buildId: 'late-build', arch: 'x86_64', address: textRuntime(0x1100) });
  const b = idx.recordCrash({ buildId: 'late-build', arch: 'x86_64', address: textRuntime(0x1200) });
  assert.notEqual(a.recordId, b.recordId);
  const listed = idx.listRecords();
  assert.deepEqual(listed.map((r) => r.recordId), [a.recordId, b.recordId]);
});

test('duplicate crash ids and unknown record lookups are rejected', () => {
  const idx = createSymbolicationIndex();
  idx.registerMainProgram(MAIN);
  idx.recordCrash({ crashId: 'dup', buildId: 'late-build', arch: 'x86_64', address: textRuntime(0x1100) });
  assert.throws(
    () =>
      idx.recordCrash({
        crashId: 'dup',
        buildId: 'late-build',
        arch: 'x86_64',
        address: textRuntime(0x1200),
      }),
    (err) => err instanceof IndexError && err.code === 'DUPLICATE_RECORD',
  );
  assert.throws(
    () => idx.resolveRecord('missing'),
    (err) => err.code === 'UNKNOWN_RECORD',
  );
});

test('a main program arriving after the crash record also re-enables resolution', () => {
  const idx = createSymbolicationIndex();
  idx.registerDebugUnit(
    unit('early', 'late-build', 'x86_64', 'id-early', [[0x1400, 0x1600]], [
      node('fn', 'f.c', 1, [0x1400, 0x1600]),
    ]),
  );
  const rec = idx.recordCrash({
    crashId: 'no-program-yet',
    buildId: 'late-build',
    arch: 'x86_64',
    address: textRuntime(0x1500),
  });
  assert.equal(rec.result.status, 'unmapped');
  assert.equal(rec.result.reason, 'NO_PROGRAM');

  idx.registerMainProgram(MAIN);
  const after = idx.resolveRecord('no-program-yet');
  assert.equal(after.status, 'resolved');
  assert.deepEqual(after.frames.map((f) => f.function), ['fn']);
});

test('re-querying a record twice is stable and does not mutate the original query result', () => {
  const idx = createSymbolicationIndex();
  idx.registerMainProgram(MAIN);
  idx.registerDebugUnit(
    unit('s1', 'late-build', 'x86_64', 'id1', [[0x1000, 0x3000]], [
      node('fn', 'f.c', 7, [0x1000, 0x3000]),
    ]),
  );
  const recorded = idx.recordCrash({
    crashId: 'stable',
    buildId: 'late-build',
    arch: 'x86_64',
    address: textRuntime(0x1500),
  });

  idx.registerDebugUnit(
    unit('s2', 'late-build', 'x86_64', 'id2', [[0x1000, 0x3000]], [
      node('fn', 'f.c', 7, [0x1200, 0x1800]),
      node('other', 'g.c', 9, [0x1000, 0x1200], [], undefined),
    ]),
  );

  const first = idx.resolveRecord('stable');
  const second = idx.resolveRecord('stable');
  assert.deepEqual(first, second);
  // The result captured at record time is an independent snapshot.
  assert.notDeepEqual(recorded.result, first);
  assert.equal(recorded.result.status, 'resolved');
});

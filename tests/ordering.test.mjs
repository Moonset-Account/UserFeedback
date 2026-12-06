import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createSymbolicationIndex, IndexError } from '../src/index.js';
import { node, program, textRuntime, unit } from './helpers.mjs';

const MAIN = program('order-build', 'x86_64', [
  { name: '.text', fileStart: 0x1000, fileEnd: 0x3000, runtimeBase: 0x100000 },
]);

test('a companion may arrive before the main program and resolves once both exist', () => {
  const idx = createSymbolicationIndex();
  idx.registerDebugUnit(
    unit('early-unit', 'order-build', 'x86_64', 'sha256:early', [[0x1400, 0x1600]], [
      node('fn', 'f.c', 4, [0x1400, 0x1600]),
    ]),
  );
  const before = idx.symbolicate({ buildId: 'order-build', arch: 'x86_64', address: textRuntime(0x1500) });
  assert.equal(before.status, 'unmapped');
  assert.equal(before.reason, 'NO_PROGRAM');

  idx.registerMainProgram(MAIN);
  const after = idx.symbolicate({ buildId: 'order-build', arch: 'x86_64', address: textRuntime(0x1500) });
  assert.equal(after.status, 'resolved');
  assert.deepEqual(after.units.map((u) => u.unitId), ['early-unit']);
});

test('two units with byte-identical content both appear as agreeing sources', () => {
  const idx = createSymbolicationIndex();
  idx.registerMainProgram(MAIN);
  for (const id of ['copy-a', 'copy-b']) {
    idx.registerDebugUnit(
      unit(id, 'order-build', 'x86_64', `sha256:${id}`, [[0x1400, 0x1600]], [
        node('fn', 'f.c', 4, [0x1400, 0x1600]),
      ]),
    );
  }
  const result = idx.symbolicate({ buildId: 'order-build', arch: 'x86_64', address: textRuntime(0x1500) });
  assert.equal(result.status, 'resolved');
  assert.deepEqual(result.units.map((u) => u.unitId), ['copy-a', 'copy-b']);
  assert.equal(result.frames.length, 1);
});

test('listUnits filters by build and arch and reflects registration order', () => {
  const idx = createSymbolicationIndex();
  idx.registerMainProgram(MAIN);
  idx.registerMainProgram(program('order-build', 'arm64', [
    { fileStart: 0x1000, fileEnd: 0x3000, runtimeBase: 0x100000 },
  ]));
  idx.registerDebugUnit(unit('a1', 'order-build', 'x86_64', 'i1', [[0x1000, 0x1100]], [node('a', 'a.c', 1, [0x1000, 0x1100])]));
  idx.registerDebugUnit(unit('a2', 'order-build', 'arm64', 'i2', [[0x1000, 0x1100]], [node('b', 'b.c', 2, [0x1000, 0x1100])]));
  idx.registerDebugUnit(unit('a3', 'other-build', 'x86_64', 'i3', [[0x1000, 0x1100]], [node('c', 'c.c', 3, [0x1000, 0x1100])]));

  assert.deepEqual(idx.listUnits().map((u) => u.unitId), ['a1', 'a2', 'a3']);
  assert.deepEqual(idx.listUnits({ buildId: 'order-build' }).map((u) => u.unitId), ['a1', 'a2']);
  assert.deepEqual(idx.listUnits({ arch: 'x86_64' }).map((u) => u.unitId), ['a1', 'a3']);
  assert.deepEqual(
    idx.listUnits({ buildId: 'order-build', arch: 'arm64' }).map((u) => u.unitId),
    ['a2'],
  );
  assert.equal(idx.getUnit('a1').rootCount, 1);
  assert.equal(idx.getUnit('missing'), null);
});

test('IndexError exposes a stable name, code and optional details', () => {
  const idx = createSymbolicationIndex();
  idx.registerMainProgram(MAIN);
  try {
    idx.registerMainProgram(MAIN);
    assert.fail('expected duplicate program');
  } catch (err) {
    assert.ok(err instanceof IndexError);
    assert.equal(err.name, 'IndexError');
    assert.equal(err.code, 'DUPLICATE_PROGRAM');
    assert.equal(err.details.buildId, 'order-build');
    assert.equal(err.details.arch, 'x86_64');
  }
});

test('every public result is JSON-serializable with no bigint leakage', () => {
  const idx = createSymbolicationIndex();
  idx.registerMainProgram(MAIN);
  idx.registerDebugUnit(
    unit('json', 'order-build', 'x86_64', 'sha256:json', [[0x1400, 0x1600]], [
      node('fn', 'f.c', 4, [0x1400, 0x1600], [], 2),
    ]),
  );
  const outputs = [
    idx.symbolicate({ buildId: 'order-build', arch: 'x86_64', address: textRuntime(0x1500) }),
    idx.recordCrash({ buildId: 'order-build', arch: 'x86_64', address: textRuntime(0x1500) }),
    idx.getProgram('order-build', 'x86_64'),
    idx.getUnit('json'),
    idx.listUnits(),
    idx.listRecords(),
  ];
  for (const output of outputs) {
    assert.doesNotThrow(() => JSON.parse(JSON.stringify(output)));
  }
});

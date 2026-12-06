import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createSymbolicationIndex } from '../src/index.js';
import { node, program, textRuntime, unit } from './helpers.mjs';

function registerOneEach(idx) {
  idx.registerMainProgram(program('shared-build', 'x86_64', [
    { name: '.text', fileStart: 0x1000, fileEnd: 0x3000, runtimeBase: 0x100000 },
  ]));
  idx.registerMainProgram(program('shared-build', 'arm64', [
    { name: '.text', fileStart: 0x1000, fileEnd: 0x3000, runtimeBase: 0x100000 },
  ]));
}

test('a companion for another build id is never associated', () => {
  const idx = createSymbolicationIndex();
  registerOneEach(idx);
  idx.registerDebugUnit(
    unit('foreign-build', 'other-build', 'x86_64', 'id-foreign', [[0x1000, 0x3000]], [
      node('wrong::fn', 'wrong.c', 999, [0x1000, 0x3000]),
    ]),
  );
  const result = idx.symbolicate({ buildId: 'shared-build', arch: 'x86_64', address: textRuntime(0x1500) });
  assert.equal(result.status, 'unmapped');
  assert.equal(result.reason, 'NO_DEBUG_INFO');
});

test('a companion for the right build id but wrong arch is never associated', () => {
  const idx = createSymbolicationIndex();
  registerOneEach(idx);
  idx.registerDebugUnit(
    unit('arm-unit', 'shared-build', 'arm64', 'id-arm64', [[0x1000, 0x3000]], [
      node('arm::fn', 'arm.c', 1, [0x1000, 0x3000]),
    ]),
  );
  const x86 = idx.symbolicate({ buildId: 'shared-build', arch: 'x86_64', address: textRuntime(0x1500) });
  assert.equal(x86.status, 'unmapped');
  assert.equal(x86.reason, 'NO_DEBUG_INFO');

  const arm = idx.symbolicate({ buildId: 'shared-build', arch: 'arm64', address: textRuntime(0x1500) });
  assert.equal(arm.status, 'resolved');
  assert.deepEqual(arm.units.map((u) => u.unitId), ['arm-unit']);
});

test('a build id / arch pair without a program reports NO_PROGRAM', () => {
  const idx = createSymbolicationIndex();
  registerOneEach(idx);
  idx.registerDebugUnit(
    unit('x86-unit', 'shared-build', 'x86_64', 'id-x86', [[0x1000, 0x3000]], [
      node('x86::fn', 'x.c', 2, [0x1000, 0x3000]),
    ]),
  );
  for (const [buildId, arch] of [
    ['shared-build', 'riscv64'],
    ['other-build', 'x86_64'],
  ]) {
    const result = idx.symbolicate({ buildId, arch, address: textRuntime(0x1500) });
    assert.equal(result.status, 'unmapped');
    assert.equal(result.reason, 'NO_PROGRAM');
  }
});

test('a companion cannot be attached to an arch that has no program even if both match it', () => {
  const idx = createSymbolicationIndex();
  idx.registerMainProgram(program('only-build', 'x86_64', [
    { fileStart: 0x1000, fileEnd: 0x3000, runtimeBase: 0x100000 },
  ]));
  idx.registerDebugUnit(
    unit('lonely', 'only-build', 'arm64', 'id-arm64', [[0x1000, 0x3000]], [
      node('arm::fn', 'arm.c', 1, [0x1000, 0x3000]),
    ]),
  );
  const result = idx.symbolicate({ buildId: 'only-build', arch: 'arm64', address: textRuntime(0x1500) });
  assert.equal(result.status, 'unmapped');
  assert.equal(result.reason, 'NO_PROGRAM');
});

test('units with the same build and arch but disjoint ranges do not both cover an address', () => {
  const idx = createSymbolicationIndex();
  registerOneEach(idx);
  idx.registerDebugUnit(
    unit('low', 'shared-build', 'x86_64', 'id-low', [[0x1000, 0x1800]], [
      node('low::fn', 'l.c', 10, [0x1000, 0x1800]),
    ]),
  );
  idx.registerDebugUnit(
    unit('high', 'shared-build', 'x86_64', 'id-high', [[0x2000, 0x2800]], [
      node('high::fn', 'h.c', 20, [0x2000, 0x2800]),
    ]),
  );
  const low = idx.symbolicate({ buildId: 'shared-build', arch: 'x86_64', address: textRuntime(0x1200) });
  assert.deepEqual(low.units.map((u) => u.unitId), ['low']);
  const high = idx.symbolicate({ buildId: 'shared-build', arch: 'x86_64', address: textRuntime(0x2200) });
  assert.deepEqual(high.units.map((u) => u.unitId), ['high']);
});

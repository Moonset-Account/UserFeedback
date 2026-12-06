import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createSymbolicationIndex } from '../src/index.js';
import { node, program, unit } from './helpers.mjs';

test('64-bit addresses near the top of the address space translate exactly', () => {
  const idx = createSymbolicationIndex();
  idx.registerMainProgram(
    program('wide', 'x86_64', [
      {
        fileStart: 0x7fff_fff0_0000n,
        fileEnd: 0x7fff_fff1_0000n,
        runtimeBase: 2n ** 64n - 0x1_0000n,
      },
    ]),
  );
  idx.registerDebugUnit(
    unit('wide-u', 'wide', 'x86_64', 'sha256:wide', [[0x7fff_fff0_0000n, 0x7fff_fff1_0000n]], [
      node('topFn', 'top.c', 1, [0x7fff_fff0_0000n, 0x7fff_fff1_0000n], [], 4),
    ]),
  );
  const addr = 2n ** 64n - 0x8000n;
  const result = idx.symbolicate({ buildId: 'wide', arch: 'x86_64', address: addr });
  assert.equal(result.status, 'resolved');
  assert.equal(result.fileAddress, `0x${(0x7fff_fff0_8000n).toString(16)}`);
  assert.equal(result.frames[0].function, 'topFn');
  const top = idx.symbolicate({ buildId: 'wide', arch: 'x86_64', address: 2n ** 64n - 1n });
  assert.equal(top.status, 'resolved');
});

test('end-to-end: multi-arch split debug with supplements and a cross-segment gap', () => {
  const idx = createSymbolicationIndex();

  // One build id, two architectures, each with distinct segment layouts.
  idx.registerMainProgram(
    program('ship-1.2.3', 'x86_64', [
      { name: 'text', fileStart: 0x1000, fileEnd: 0x4000, runtimeBase: 0x100000 },
      { name: 'rodata', fileStart: 0x9000, fileEnd: 0xa000, runtimeBase: 0x300000 },
    ]),
  );
  idx.registerMainProgram(
    program('ship-1.2.3', 'arm64', [
      { name: 'text', fileStart: 0x1000, fileEnd: 0x4000, runtimeBase: 0x400000 },
    ]),
  );

  // An x86_64 companion for the text segment, with nested inlines.
  idx.registerDebugUnit(
    unit('core-x86', 'ship-1.2.3', 'x86_64', 'sha256:core-x86', [[0x1000, 0x4000]], [
      node('worker_main', 'worker.c', 210, [0x2000, 0x2800], [
        node('parse_packet', 'packet.c', 55, [0x2100, 0x2300], [
          node('decode_field', 'packet.c', 92, [0x2180, 0x21c0]),
        ]),
        node('flush_queue', 'queue.c', 140, [0x2300, 0x2500]),
      ]),
    ]),
  );
  // An arm64 companion with the same ranges but a different symbolization.
  idx.registerDebugUnit(
    unit('core-arm', 'ship-1.2.3', 'arm64', 'sha256:core-arm', [[0x1000, 0x4000]], [
      node('worker_main_arm', 'worker_arm.c', 200, [0x2000, 0x2800], [
        node('decode_arm', 'packet_arm.c', 77, [0x2100, 0x2300]),
      ]),
    ]),
  );

  const crashX86 = idx.recordCrash({
    crashId: 'x86-crash',
    buildId: 'ship-1.2.3',
    arch: 'x86_64',
    address: 0x100000 + (0x21a0 - 0x1000),
  });
  const crashArm = idx.recordCrash({
    crashId: 'arm-crash',
    buildId: 'ship-1.2.3',
    arch: 'arm64',
    address: 0x400000 + (0x21a0 - 0x1000),
  });

  assert.equal(crashX86.result.status, 'resolved');
  assert.deepEqual(crashX86.result.frames.map((f) => f.function), [
    'worker_main',
    'parse_packet',
    'decode_field',
  ]);
  assert.equal(crashX86.result.frames[2].line, 92);
  assert.equal(crashArm.result.status, 'resolved');
  assert.deepEqual(crashArm.result.frames.map((f) => f.function), [
    'worker_main_arm',
    'decode_arm',
  ]);
  // Each result only cites companions of its own architecture.
  assert.deepEqual(crashX86.result.units.map((u) => u.unitId), ['core-x86']);
  assert.deepEqual(crashArm.result.units.map((u) => u.unitId), ['core-arm']);

  // A crash between the text and rodata segments is a cross-segment hole.
  const hole = idx.symbolicate({ buildId: 'ship-1.2.3', arch: 'x86_64', address: 0x200000 });
  assert.equal(hole.status, 'unmapped');
  assert.equal(hole.reason, 'NO_SEGMENT');

  // The rodata segment awaits its own debug supplement.
  const rodataMissing = idx.recordCrash({
    crashId: 'rodata-crash',
    buildId: 'ship-1.2.3',
    arch: 'x86_64',
    address: 0x300000 + 0x234,
  });
  assert.equal(rodataMissing.result.status, 'unmapped');
  assert.equal(rodataMissing.result.reason, 'NO_DEBUG_INFO');

  idx.registerDebugUnit(
    unit('rodata-supplement', 'ship-1.2.3', 'x86_64', 'sha256:rodata', [[0x9000, 0xa000]], [
      node('lookup_table_init', 'table.c', 33, [0x9000, 0x9800]),
    ]),
  );
  const after = idx.resolveRecord('rodata-crash');
  assert.equal(after.status, 'resolved');
  assert.equal(after.fileAddress, '0x9234');
  assert.equal(after.frames[0].function, 'lookup_table_init');
});

test('the same crash address in two arches resolves independently to different source', () => {
  const idx = createSymbolicationIndex();
  const segs = [{ fileStart: 0x1000, fileEnd: 0x2000, runtimeBase: 0x100000 }];
  idx.registerMainProgram(program('dual', 'x86_64', segs));
  idx.registerMainProgram(program('dual', 'arm64', segs));
  idx.registerDebugUnit(
    unit('x', 'dual', 'x86_64', 'sha256:x', [[0x1000, 0x2000]], [
      node('x86_fn', 'x.c', 1, [0x1000, 0x2000]),
    ]),
  );
  idx.registerDebugUnit(
    unit('a', 'dual', 'arm64', 'sha256:a', [[0x1000, 0x2000]], [
      node('arm_fn', 'a.c', 2, [0x1000, 0x2000]),
    ]),
  );
  const addr = 0x100000 + 0x40;
  const x86 = idx.symbolicate({ buildId: 'dual', arch: 'x86_64', address: addr });
  const arm = idx.symbolicate({ buildId: 'dual', arch: 'arm64', address: addr });
  assert.equal(x86.frames[0].function, 'x86_fn');
  assert.equal(arm.frames[0].function, 'arm_fn');
});

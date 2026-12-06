import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  createSymbolicationIndex,
  IndexError,
} from '../src/index.js';
import { dataRuntime, node, stdProgram, textRuntime, unit } from './helpers.mjs';

test('a covering unit resolves function, file, line and column', () => {
  const idx = createSymbolicationIndex();
  idx.registerMainProgram(stdProgram());
  idx.registerDebugUnit(
    unit('lib-a', 'build-a', 'x86_64', 'sha256:aaa', [[0x1000, 0x3000]], [
      node('std::process', 'src/main.rs', 42, [0x1000, 0x2000], [], 3),
    ]),
  );

  const result = idx.symbolicate({
    buildId: 'build-a',
    arch: 'x86_64',
    address: textRuntime(0x1450),
  });
  assert.equal(result.status, 'resolved');
  assert.equal(result.inline, false);
  assert.equal(result.fileAddress, '0x1450');
  assert.deepEqual(result.frames, [
    {
      function: 'std::process',
      file: 'src/main.rs',
      line: 42,
      column: 3,
      range: { start: '0x1000', end: '0x2000' },
    },
  ]);
  assert.deepEqual(result.units, [{ unitId: 'lib-a', identity: 'sha256:aaa' }]);
});

test('addresses exactly at the runtime base resolve; just before it are unmapped', () => {
  const idx = createSymbolicationIndex();
  idx.registerMainProgram(stdProgram());
  idx.registerDebugUnit(
    unit('lib-a', 'build-a', 'x86_64', 'id', [[0x1000, 0x3000]], [
      node('f', 'a.c', 1, [0x1000, 0x3000]),
    ]),
  );
  assert.equal(idx.symbolicate({ buildId: 'build-a', arch: 'x86_64', address: 0x100000 }).status, 'resolved');
  assert.equal(
    idx.symbolicate({ buildId: 'build-a', arch: 'x86_64', address: 0x0fffff }).status,
    'unmapped',
  );
});

test('inclusive end addresses are unmapped because segments are half-open', () => {
  const idx = createSymbolicationIndex();
  idx.registerMainProgram(stdProgram());
  idx.registerDebugUnit(
    unit('lib-a', 'build-a', 'x86_64', 'id', [[0x1000, 0x3000]], [
      node('f', 'a.c', 1, [0x1000, 0x3000]),
    ]),
  );
  // runtimeEnd of .text is 0x102000; the last covered address is 0x101fff.
  const last = idx.symbolicate({ buildId: 'build-a', arch: 'x86_64', address: 0x101fff });
  assert.equal(last.status, 'resolved');
  assert.equal(last.fileAddress, '0x2fff');
  const end = idx.symbolicate({ buildId: 'build-a', arch: 'x86_64', address: 0x102000 });
  assert.equal(end.status, 'unmapped');
  assert.equal(end.reason, 'NO_SEGMENT');
});

test('a runtime address in the gap between two segments is unmapped with NO_SEGMENT', () => {
  const idx = createSymbolicationIndex();
  idx.registerMainProgram(stdProgram());
  const result = idx.symbolicate({ buildId: 'build-a', arch: 'x86_64', address: 0x150000 });
  assert.equal(result.status, 'unmapped');
  assert.equal(result.reason, 'NO_SEGMENT');
  assert.equal(result.segments.length, 2);
});

test('each segment translates to its own file range', () => {
  const idx = createSymbolicationIndex();
  idx.registerMainProgram(stdProgram());
  idx.registerDebugUnit(
    unit('lib-a', 'build-a', 'x86_64', 'id', [[0x1000, 0x3000], [0x8000, 0x9000]], [
      node('codeFn', 'code.c', 11, [0x1000, 0x3000]),
      node('dataFn', 'data.c', 99, [0x8000, 0x9000]),
    ]),
  );
  const data = idx.symbolicate({
    buildId: 'build-a',
    arch: 'x86_64',
    address: dataRuntime(0x8123),
  });
  assert.equal(data.status, 'resolved');
  assert.equal(data.fileAddress, '0x8123');
  assert.equal(data.frames[0].function, 'dataFn');
});

test('address inside a segment but outside any unit range reports NO_DEBUG_INFO', () => {
  const idx = createSymbolicationIndex();
  idx.registerMainProgram(stdProgram());
  idx.registerDebugUnit(
    unit('lib-a', 'build-a', 'x86_64', 'id', [[0x1000, 0x2000]], [
      node('f', 'a.c', 1, [0x1000, 0x2000]),
    ]),
  );
  const result = idx.symbolicate({
    buildId: 'build-a',
    arch: 'x86_64',
    address: textRuntime(0x2800),
  });
  assert.equal(result.status, 'unmapped');
  assert.equal(result.reason, 'NO_DEBUG_INFO');
  assert.equal(result.fileAddress, '0x2800');
});

test('without a registered program the result is NO_PROGRAM', () => {
  const idx = createSymbolicationIndex();
  const result = idx.symbolicate({ buildId: 'nope', arch: 'x86_64', address: 0x1234 });
  assert.equal(result.status, 'unmapped');
  assert.equal(result.reason, 'NO_PROGRAM');
});

test('unit lookup accepts bigint, number and decimal string addresses alike', () => {
  const idx = createSymbolicationIndex();
  idx.registerMainProgram(stdProgram());
  idx.registerDebugUnit(
    unit('lib-a', 'build-a', 'x86_64', 'id', [[0x1000, 0x3000]], [
      node('f', 'a.c', 5, [0x1000, 0x3000]),
    ]),
  );
  const a = idx.symbolicate({ buildId: 'build-a', arch: 'x86_64', address: textRuntime(0x1500) });
  const b = idx.symbolicate({
    buildId: 'build-a',
    arch: 'x86_64',
    address: textRuntime(0x1500).toString(10),
  });
  assert.deepEqual(a.frames, b.frames);
});

test('deep inline nesting produces an outermost-first inline chain', () => {
  const idx = createSymbolicationIndex();
  idx.registerMainProgram(stdProgram());
  idx.registerDebugUnit(
    unit('lib-a', 'build-a', 'x86_64', 'id', [[0x1000, 0x3000]], [
      node('c::outer', 'o.rs', 10, [0x1000, 0x3000], [
        node('c::middle', 'o.rs', 20, [0x1100, 0x1200], [
          node('c::inner', 'o.rs', 30, [0x1110, 0x1180], [], 7),
        ]),
      ]),
    ]),
  );
  const result = idx.symbolicate({ buildId: 'build-a', arch: 'x86_64', address: textRuntime(0x1150) });
  assert.equal(result.status, 'resolved');
  assert.equal(result.inline, true);
  assert.deepEqual(
    result.frames.map((f) => [f.function, f.line]),
    [
      ['c::outer', 10],
      ['c::middle', 20],
      ['c::inner', 30],
    ],
  );
});

test('an address in the inline parent but outside its child stops at the parent', () => {
  const idx = createSymbolicationIndex();
  idx.registerMainProgram(stdProgram());
  idx.registerDebugUnit(
    unit('lib-a', 'build-a', 'x86_64', 'id', [[0x1000, 0x3000]], [
      node('c::outer', 'o.rs', 10, [0x1000, 0x3000], [
        node('c::inner', 'o.rs', 30, [0x1110, 0x1180]),
      ]),
    ]),
  );
  const result = idx.symbolicate({ buildId: 'build-a', arch: 'x86_64', address: textRuntime(0x1a00) });
  assert.equal(result.status, 'resolved');
  assert.equal(result.inline, false);
  assert.deepEqual(result.frames.map((f) => f.function), ['c::outer']);
});

test('inline child boundaries are half-open', () => {
  const idx = createSymbolicationIndex();
  idx.registerMainProgram(stdProgram());
  idx.registerDebugUnit(
    unit('lib-a', 'build-a', 'x86_64', 'id', [[0x1000, 0x3000]], [
      node('c::outer', 'o.rs', 10, [0x1000, 0x3000], [
        node('c::inner', 'o.rs', 30, [0x1110, 0x1180]),
      ]),
    ]),
  );
  const atStart = idx.symbolicate({ buildId: 'build-a', arch: 'x86_64', address: textRuntime(0x1110) });
  assert.equal(atStart.frames.length, 2);
  const atEnd = idx.symbolicate({ buildId: 'build-a', arch: 'x86_64', address: textRuntime(0x1180) });
  assert.equal(atEnd.frames.length, 1);
});

test('segments may start at runtime 0 and at file 0', () => {
  const idx = createSymbolicationIndex();
  idx.registerMainProgram({
    buildId: 'zero',
    arch: 'x',
    segments: [{ fileStart: 0x0, fileEnd: 0x10, runtimeBase: 0x0 }],
  });
  idx.registerDebugUnit(unit('u', 'zero', 'x', 'id', [[0x0, 0x10]], [node('f', 'a.c', 1, [0x0, 0x10])]));
  assert.equal(idx.symbolicate({ buildId: 'zero', arch: 'x', address: 0x5 }).status, 'resolved');
});

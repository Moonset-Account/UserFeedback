import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createSymbolicationIndex, IndexError } from '../src/index.js';

test('registerMainProgram returns canonical summary and is idempotent only once', () => {
  const idx = createSymbolicationIndex();
  const summary = idx.registerMainProgram({
    buildId: 'b1',
    arch: 'arm64',
    segments: [{ fileStart: 0x100, fileEnd: 0x200, runtimeBase: 0x400000 }],
  });
  assert.equal(summary.buildId, 'b1');
  assert.equal(summary.arch, 'arm64');
  assert.deepEqual(summary.segments, [
    {
      fileStart: '0x100',
      fileEnd: '0x200',
      runtimeBase: '0x400000',
      runtimeEnd: '0x400100',
    },
  ]);

  assert.throws(() => {
    idx.registerMainProgram({
      buildId: 'b1',
      arch: 'arm64',
      segments: [{ fileStart: 0x0, fileEnd: 0x10, runtimeBase: 0x1 }],
    });
  }, (err) => err instanceof IndexError && err.code === 'DUPLICATE_PROGRAM');
});

test('same buildId on different arch is an independent program, not a duplicate', () => {
  const idx = createSymbolicationIndex();
  idx.registerMainProgram({
    buildId: 'multi',
    arch: 'x86_64',
    segments: [{ fileStart: 0x0, fileEnd: 0x100, runtimeBase: 0x100000 }],
  });
  const other = idx.registerMainProgram({
    buildId: 'multi',
    arch: 'arm64',
    segments: [{ fileStart: 0x0, fileEnd: 0x100, runtimeBase: 0x200000 }],
  });
  assert.equal(other.arch, 'arm64');
  assert.notEqual(idx.getProgram('multi', 'x86_64'), null);
});

test('main program rejects overlapping file or runtime segments', () => {
  const idx = createSymbolicationIndex();
  assert.throws(
    () =>
      idx.registerMainProgram({
        buildId: 'b',
        arch: 'x',
        segments: [
          { fileStart: 0x0, fileEnd: 0x100, runtimeBase: 0x1000 },
          { fileStart: 0x80, fileEnd: 0x200, runtimeBase: 0x3000 },
        ],
      }),
    (err) => err.code === 'INVALID_INPUT',
  );
  assert.throws(
    () =>
      idx.registerMainProgram({
        buildId: 'b2',
        arch: 'x',
        segments: [
          { fileStart: 0x0, fileEnd: 0x100, runtimeBase: 0x1000 },
          { fileStart: 0x200, fileEnd: 0x300, runtimeBase: 0x1080 },
        ],
      }),
    (err) => err.code === 'INVALID_INPUT',
  );
});

test('adjacent segments that share a boundary are allowed', () => {
  const idx = createSymbolicationIndex();
  const summary = idx.registerMainProgram({
    buildId: 'b',
    arch: 'x',
    segments: [
      { fileStart: 0x0, fileEnd: 0x100, runtimeBase: 0x1000 },
      { fileStart: 0x100, fileEnd: 0x200, runtimeBase: 0x1100 },
    ],
  });
  assert.equal(summary.segments.length, 2);
});

test('segment validation rejects empty and overflow ranges', () => {
  const idx = createSymbolicationIndex();
  assert.throws(
    () =>
      idx.registerMainProgram({
        buildId: 'bad-empty',
        arch: 'x',
        segments: [{ fileStart: 0x100, fileEnd: 0x100, runtimeBase: 0x1000 }],
      }),
    (err) => err.code === 'INVALID_INPUT',
  );
  assert.throws(
    () =>
      idx.registerMainProgram({
        buildId: 'bad-overflow',
        arch: 'x',
        segments: [{ fileStart: 0x0, fileEnd: 0x10, runtimeBase: 2n ** 64n - 0x8n }],
      }),
    (err) => err.code === 'INVALID_INPUT',
  );
});

test('addresses accept bigint, safe integer and canonical decimal string identically', () => {
  const idx = createSymbolicationIndex();
  idx.registerMainProgram({
    buildId: 'b',
    arch: 'x',
    segments: [{ fileStart: 0x1000, fileEnd: 0x2000, runtimeBase: 0x100000 }],
  });
  const fromNumber = idx.symbolicate({ buildId: 'b', arch: 'x', address: 0x100008 });
  const fromBigInt = idx.symbolicate({ buildId: 'b', arch: 'x', address: 0x100008n });
  const fromString = idx.symbolicate({
    buildId: 'b',
    arch: 'x',
    address: (0x100008n).toString(10),
  });
  assert.equal(fromNumber.address, '0x100008');
  assert.equal(fromBigInt.address, fromNumber.address);
  assert.equal(fromString.fileAddress, fromNumber.fileAddress);
});

test('non-canonical or fractional addresses are rejected', () => {
  const idx = createSymbolicationIndex();
  for (const bad of ['0x1234', '01', '1e3', '-1', 1.5, NaN, undefined, null, {}]) {
    assert.throws(
      () => idx.symbolicate({ buildId: 'b', arch: 'x', address: bad }),
      (err) => err.code === 'INVALID_INPUT',
      `address ${String(bad)} should be rejected`,
    );
  }
});

test('missing or malformed identifiers are rejected', () => {
  const idx = createSymbolicationIndex();
  assert.throws(
    () => idx.symbolicate({ arch: 'x', address: 1 }),
    (err) => err.code === 'INVALID_INPUT',
  );
  assert.throws(
    () => idx.symbolicate({ buildId: 'b', arch: 'has space', address: 1 }),
    (err) => err.code === 'INVALID_INPUT',
  );
  assert.throws(
    () => idx.symbolicate({ buildId: '', arch: 'x', address: 1 }),
    (err) => err.code === 'INVALID_INPUT',
  );
});

import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import {
  normalize,
  union,
  isSubset,
  subtract,
  maxEnd,
  quietFrom,
  clip,
} from '../src/intervals.js';

describe('interval normalization', () => {
  test('sorts, merges overlapping and touching half-open intervals', () => {
    assert.deepEqual(
      normalize([{ lo: 10, hi: 20 }, { lo: 5, hi: 11 }, { lo: 20, hi: 25 }]),
      [{ lo: 5, hi: 25 }],
    );
  });

  test('drops empty intervals and returns a fresh array', () => {
    const input = [{ lo: 3, hi: 3 }, { lo: 7, hi: 9 }];
    const out = normalize(input);
    assert.deepEqual(out, [{ lo: 7, hi: 9 }]);
    assert.notEqual(out, input);
  });

  test('rejects malformed frames', () => {
    assert.throws(() => normalize([{ lo: -1, hi: 4 }]), TypeError);
    assert.throws(() => normalize([{ lo: 5, hi: 4 }]), RangeError);
    assert.throws(() => normalize([{ lo: 1.5, hi: 4 }]), TypeError);
    assert.throws(() => normalize([{ lo: 0, hi: -2 }]), TypeError);
  });

  test('open-ended intervals absorb everything after them', () => {
    assert.deepEqual(
      normalize([{ lo: 3, hi: 8 }, { lo: 7, hi: null }, { lo: 20, hi: 30 }]),
      [{ lo: 3, hi: null }],
    );
    assert.deepEqual(
      normalize([{ lo: 0, hi: 3 }, { lo: 5, hi: null }]),
      [{ lo: 0, hi: 3 }, { lo: 5, hi: null }],
    );
  });
});

describe('union / subset', () => {
  test('union merges two lists', () => {
    assert.deepEqual(
      union([{ lo: 0, hi: 4 }], [{ lo: 4, hi: 9 }]),
      [{ lo: 0, hi: 9 }],
    );
  });

  test('isSubset requires full coverage including open tails', () => {
    assert.equal(isSubset([{ lo: 2, hi: 5 }], [{ lo: 0, hi: 10 }]), true);
    assert.equal(isSubset([{ lo: 2, hi: 5 }, { lo: 8, hi: 9 }], [{ lo: 0, hi: 10 }]), true);
    assert.equal(isSubset([{ lo: 0, hi: 10 }], [{ lo: 0, hi: 9 }]), false);
    assert.equal(isSubset([{ lo: 0, hi: null }], [{ lo: 0, hi: 9 }]), false);
    assert.equal(isSubset([{ lo: 0, hi: 5 }], [{ lo: 0, hi: null }]), true);
    assert.equal(isSubset([], [{ lo: 0, hi: 1 }]), true);
  });
});

describe('subtract', () => {
  test('removes covered middle frames', () => {
    assert.deepEqual(
      subtract([{ lo: 0, hi: 10 }], [{ lo: 3, hi: 7 }]),
      [{ lo: 0, hi: 3 }, { lo: 7, hi: 10 }],
    );
  });

  test('cut at the edges and partial overlaps', () => {
    assert.deepEqual(subtract([{ lo: 0, hi: 10 }], [{ lo: 0, hi: 3 }]), [{ lo: 3, hi: 10 }]);
    assert.deepEqual(subtract([{ lo: 0, hi: 10 }], [{ lo: 7, hi: 10 }]), [{ lo: 0, hi: 7 }]);
    assert.deepEqual(subtract([{ lo: 0, hi: 10 }], [{ lo: 0, hi: 10 }]), []);
  });

  test('open-ended operand handling', () => {
    assert.deepEqual(subtract([{ lo: 0, hi: null }], [{ lo: 5, hi: 9 }]), [
      { lo: 0, hi: 5 },
      { lo: 9, hi: null },
    ]);
    assert.deepEqual(subtract([{ lo: 0, hi: 9 }], [{ lo: 5, hi: null }]), [{ lo: 0, hi: 5 }]);
    assert.deepEqual(subtract([{ lo: 0, hi: null }], [{ lo: 0, hi: null }]), []);
  });

  test('disjoint cut leaves the original', () => {
    assert.deepEqual(subtract([{ lo: 10, hi: 20 }], [{ lo: 0, hi: 5 }]), [{ lo: 10, hi: 20 }]);
  });
});

describe('maxEnd / quietFrom / clip', () => {
  test('maxEnd returns null for open or empty coverage', () => {
    assert.equal(maxEnd([{ lo: 0, hi: 4 }, { lo: 8, hi: 9 }]), 9);
    assert.equal(maxEnd([{ lo: 8, hi: null }]), null);
    assert.equal(maxEnd([]), null);
  });

  test('quietFrom needs a contiguous open-ended tail', () => {
    assert.equal(quietFrom([{ lo: 0, hi: 5 }, { lo: 5, hi: null }]), 0);
    assert.equal(quietFrom([{ lo: 3, hi: null }]), 3);
    assert.equal(quietFrom([{ lo: 0, hi: 5 }, { lo: 7, hi: null }]), null);
    assert.equal(quietFrom([{ lo: 0, hi: 5 }]), null);
    assert.equal(quietFrom([]), null);
  });

  test('clip bounds the coverage from below and above', () => {
    assert.deepEqual(
      clip([{ lo: 0, hi: 10 }, { lo: 12, hi: null }], 5, 20),
      [{ lo: 5, hi: 10 }, { lo: 12, hi: 20 }],
    );
    assert.deepEqual(
      clip([{ lo: 0, hi: null }], 8, null),
      [{ lo: 8, hi: null }],
    );
    assert.deepEqual(clip([{ lo: 0, hi: 3 }], 5, 10), []);
  });
});

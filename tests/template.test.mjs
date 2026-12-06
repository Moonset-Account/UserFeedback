import { test, describe } from 'node:test';
import assert from 'node:assert/strict';

import {
  normalizeTemplate,
  TemplateValidationError,
  mergeCandidates,
  commonRatio,
  judgeObservation,
  scaleDomain,
} from '../index.js';

const base = () => ({
  intervals: [100, 200],
  rateRange: [0.9, 1.1],
  allowRepeat: false,
});

describe('normalizeTemplate validation boundaries', () => {
  test('accepts valid specs and normalises rates to exact fractions', () => {
    const t = normalizeTemplate(base());
    assert.equal(t.normalized, true);
    assert.deepEqual(t.intervals.map((v) => Number(v)), [100, 200]);
    assert.equal(t.gcd.toString(), '100');
    assert.deepEqual(t.primitive.map((v) => Number(v)), [1, 2]);
    assert.deepEqual([t.rateLo.n, t.rateLo.d], [9n, 10n]);
    assert.deepEqual([t.rateHi.n, t.rateHi.d], [11n, 10n]);
  });

  test('rejects non-object input', () => {
    assert.throws(() => normalizeTemplate(null), TemplateValidationError);
    assert.throws(() => normalizeTemplate([]), TemplateValidationError);
    assert.throws(() => normalizeTemplate('rhythm'), TemplateValidationError);
  });

  test('rejects missing or empty interval arrays', () => {
    assert.throws(() => normalizeTemplate({ ...base(), intervals: undefined }), TemplateValidationError);
    assert.throws(() => normalizeTemplate({ ...base(), intervals: [] }), TemplateValidationError);
  });

  test('rejects non-integer, zero, negative and oversized intervals', () => {
    for (const bad of [[1.5, 2], [100, 0], [100, -3], [NaN, 2], [Infinity, 2], ['100', 2]]) {
      assert.throws(
        () => normalizeTemplate({ ...base(), intervals: bad }),
        TemplateValidationError,
        `expected rejection for ${JSON.stringify(bad)}`,
      );
    }
  });

  test('rejects malformed or inverted rate ranges and non-positive rates', () => {
    assert.throws(() => normalizeTemplate({ ...base(), rateRange: [1] }), TemplateValidationError);
    assert.throws(() => normalizeTemplate({ ...base(), rateRange: [2, 1] }), TemplateValidationError);
    assert.throws(() => normalizeTemplate({ ...base(), rateRange: [0, 1] }), TemplateValidationError);
    assert.throws(() => normalizeTemplate({ ...base(), rateRange: [-1, 1] }), TemplateValidationError);
    assert.throws(() => normalizeTemplate({ ...base(), rateRange: ['nope', 1] }), TemplateValidationError);
  });

  test('rejects non-boolean allowRepeat', () => {
    assert.throws(() => normalizeTemplate({ ...base(), allowRepeat: 'yes' }), TemplateValidationError);
    assert.throws(() => normalizeTemplate({ ...base(), allowRepeat: null }), TemplateValidationError);
  });

  test('rejects blank or control-character ids and owners', () => {
    assert.throws(() => normalizeTemplate({ ...base(), id: '   ' }), TemplateValidationError);
    assert.throws(() => normalizeTemplate({ ...base(), id: 'bad\nid' }), TemplateValidationError);
    assert.throws(() => normalizeTemplate({ ...base(), owner: '' }), TemplateValidationError);
  });

  test('single-interval templates are valid (two taps)', () => {
    const t = normalizeTemplate({ intervals: [42], rateRange: [1, 1], allowRepeat: false });
    assert.equal(t.length, 1);
    assert.deepEqual(t.primitive.map(Number), [1]);
  });
});

describe('matcher mechanics', () => {
  test('merge candidates: no-merge always present; one pair merge only when allowed', () => {
    const noRepeat = normalizeTemplate(base());
    const obs = [10, 20, 30];
    const c0 = mergeCandidates(obs, noRepeat);
    assert.equal(c0.length, 1);
    assert.equal(c0[0].mergeAt, null);
    assert.deepEqual(c0[0].sequence.map(Number), [10, 20, 30]);

    const repeat = normalizeTemplate({ ...base(), allowRepeat: true });
    const c1 = mergeCandidates(obs, repeat);
    assert.equal(c1.length, 3); // no-merge + merge at 0 + merge at 1
    assert.deepEqual(c1.map((c) => c.mergeAt), [null, 0, 1]);
    assert.deepEqual(c1[1].sequence.map(Number), [30, 30]); // 10+20, 30
    assert.deepEqual(c1[2].sequence.map(Number), [10, 50]); // 10, 20+30
  });

  test('commonRatio enforces one ratio across every interval', () => {
    const t = normalizeTemplate(base()); // [100,200]
    assert.deepEqual(commonRatio([50n, 100n], t) && [commonRatio([50n, 100n], t).n, commonRatio([50n, 100n], t).d], [1n, 2n]);
    assert.equal(commonRatio([50n, 99n], t), null); // ratios disagree
    assert.equal(commonRatio([50n], t), null); // length mismatch
    assert.equal(commonRatio([0n, 100n], t), null); // non-positive
  });

  test('judgeObservation respects inclusive bounds and reports the rate/merge', () => {
    const t = normalizeTemplate({ intervals: [100, 200], rateRange: ['0.8', '1.2'], allowRepeat: true });
    const atLow = judgeObservation(t, [80, 160]);
    assert.equal(atLow.accepted, true);
    assert.deepEqual([atLow.rate.n, atLow.rate.d], [4n, 5n]);
    assert.equal(atLow.mergeAt, null);

    const merged = judgeObservation(t, [30, 50, 160]); // merge pair 0 -> [80,160]
    assert.equal(merged.accepted, true);
    assert.equal(merged.mergeAt, 0);

    const tooFast = judgeObservation(t, [79, 158]);
    assert.equal(tooFast.accepted, false);
  });

  test('a rate band containing no integer scale for the primitive shape accepts nothing', () => {
    // intervals [1] with r fixed at 1/10 would require a 0.1 ms observation.
    const t = normalizeTemplate({ intervals: [1], rateRange: ['0.1', '0.1'], allowRepeat: false });
    const dom = scaleDomain(t);
    assert.ok(dom.min > dom.max, 'scale domain should be empty');
    assert.equal(judgeObservation(t, [1]).accepted, false);
  });
});

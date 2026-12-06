import { test, describe } from 'node:test';
import assert from 'node:assert/strict';

import {
  findConflictWitness,
  templatesConflict,
  judgeConflict,
  acceptsObservation,
  judgeObservation,
  normalizeTemplate,
  parseRate,
  ratCmp,
} from '../index.js';
import {
  mulberry32,
  randomSpec,
  oracleConflict,
  witnessCrossCheck,
} from './helpers.mjs';

// ---------------------------------------------------------------------------
// Hand-crafted semantic cases (synthetic data only)
// ---------------------------------------------------------------------------

describe('conflict judgement: core semantics', () => {
  test('identical templates conflict and the exact-rate witness is the template itself', () => {
    const t = { intervals: [120, 240, 360], rateRange: [1, 1], allowRepeat: false };
    assert.equal(templatesConflict(t, { ...t }), true);
    const w = findConflictWitness(t, { ...t });
    assert.ok(w, 'expected a witness');
    assert.deepEqual(w.witness.map((v) => Number(v)), [120, 240, 360]);
    assert.equal(acceptsObservation(normalizeTemplate(t), w.witness), true);
  });

  test('identical templates with a rate band return the minimal boundary witness', () => {
    // [120,240,360] has gcd 120 and primitive [1,2,3]; range [0.9,1.1]
    // admits integer scales s in [108,132]. The deterministic solver picks
    // k=kLo -> s=108 -> O = [108,216,324] at the inclusive lower rate 0.9.
    const t = { intervals: [120, 240, 360], rateRange: [0.9, 1.1], allowRepeat: false };
    const w = findConflictWitness(t, { ...t });
    assert.ok(w);
    assert.deepEqual(w.witness.map((v) => Number(v)), [108, 216, 324]);
    assert.equal(acceptsObservation(normalizeTemplate(t), w.witness), true);
    const judged = judgeObservation(normalizeTemplate(t), w.witness);
    assert.equal(judged.accepted, true);
    assert.deepEqual([judged.rate.n, judged.rate.d], [9n, 10n]);
  });

  test('same primitive shape, overlapping inclusive scale domains conflict at boundary rates', () => {
    // T1 base [100,200], g=100, rate exactly 1/2 -> integer scale s=50 -> O=[50,100]
    const a = { intervals: [100, 200], rateRange: ['0.5', '0.5'], allowRepeat: false };
    // T2 records the scaled observation directly, rate exactly 1.
    const b = { intervals: [50, 100], rateRange: [1, 1], allowRepeat: false };
    const w = findConflictWitness(a, b);
    assert.ok(w);
    assert.deepEqual(w.witness.map(Number), [50, 100]);
    assert.equal(w.modeA, 0);
    assert.equal(w.modeB, 0);
  });

  test('same shape but disjoint exact scale domains do not conflict', () => {
    const a = { intervals: [100, 200], rateRange: ['0.5', '0.5'], allowRepeat: true };
    const b = { intervals: [100, 200], rateRange: ['0.6', '0.6'], allowRepeat: true };
    assert.equal(templatesConflict(a, b), false);
    assert.equal(findConflictWitness(a, b), null);
  });

  test('inclusive range endpoints are accepted (decimal and fraction spelling)', () => {
    const t = normalizeTemplate({ intervals: [100, 200], rateRange: ['0.8', '1.25'], allowRepeat: false });
    // r = 0.8 = 4/5 -> merged O = [80,160]
    assert.equal(acceptsObservation(t, [80n, 160n]), true);
    // r = 1.25 = 5/4 -> O = [125,250]
    assert.equal(acceptsObservation(t, [125, 250]), true);
    // just outside the lower bound
    assert.equal(acceptsObservation(t, [79, 158]), false); // ratio 79/100 = 0.79
    // parseRate exactness
    assert.deepEqual([parseRate('0.8').n, parseRate('0.8').d], [4n, 5n]);
    assert.deepEqual([parseRate(0.8).n, parseRate(0.8).d], [4n, 5n]);
    assert.deepEqual([parseRate('1/3').n, parseRate('1/3').d], [1n, 3n]);
    assert.equal(ratCmp(parseRate('1.25'), parseRate('5/4')), 0);
  });

  test('uniform multiplier is required across the whole sequence', () => {
    // Two templates whose intervals are NOT proportional as primitive vectors;
    // no single r can scale one onto the other for any shared observation.
    const a = { intervals: [100, 200], rateRange: [0.5, 2], allowRepeat: false };
    const b = { intervals: [100, 199], rateRange: [0.5, 2], allowRepeat: false };
    assert.equal(templatesConflict(a, b), false);
  });

  test('one merge on the shorter-count template creates cross-length ambiguity', () => {
    // A has 2 canonical intervals and permits one repeat merge.
    // Choose O=[37,63,200]; A merges pair 0 -> [100,200] at r=1.
    // B has 3 intervals equal to O's primitive shape and accepts at r=1.
    const a = { id: 'A', intervals: [100, 200], rateRange: [1, 1], allowRepeat: true };
    const b = { id: 'B', intervals: [37, 63, 200], rateRange: [0.8, 1.2], allowRepeat: false };
    const w = findConflictWitness(a, b);
    assert.ok(w, 'merge-aware conflict should be found');
    assert.deepEqual(w.witness.map(Number), [37, 63, 200]);
    assert.equal(w.modeA, 1);
    assert.equal(w.mergeAtA, 0);
    assert.equal(w.modeB, 0);
    const cross = witnessCrossCheck(a, b, w);
    assert.ok(cross.ok, `witness must pass both matchers and the oracle: ${JSON.stringify(cross)}`);

    // Same pair but A does NOT allow repeats: length counts can never align.
    const aNoRepeat = { ...a, allowRepeat: false };
    assert.equal(templatesConflict(aNoRepeat, b), false);
  });

  test('merge at the second pair position is also handled', () => {
    // A=[100,200,300] allows merge at j=1: O=[100, 40, 60, 300]
    // merge pair (40+60)=100 -> [100,100,300]? wait canonical is [100,200,300]:
    // merge j=1 collapses O[1]+O[2] into canonical index 1 = 200.
    // Construct O so merged = [100,200,300] at r=1: O=[100, 70, 130, 300].
    const a = { intervals: [100, 200, 300], rateRange: [1, 1], allowRepeat: true };
    const O = [100, 70, 130, 300];
    assert.equal(acceptsObservation(normalizeTemplate(a), O), true);
    // B is the 4-interval raw shape (no repeat): identical to O.
    const b = { intervals: O, rateRange: [1, 1], allowRepeat: false };
    const w = findConflictWitness(a, b);
    assert.ok(w);
    assert.deepEqual(w.witness.map(Number), O);
    assert.equal(w.mergeAtA, 1);
    assert.ok(witnessCrossCheck(a, b, w).ok);
  });

  test('both templates merge with overlapping pairs yields a positive witness or is rejected', () => {
    // Construct a feasible overlap config directly:
    // A n=2 p=[1,2], merge j=0 (pair coords 0,1; fixed coord2 = 2 sA)
    // B n=2 p=[1,2], merge k=1 (pair coords 1,2; fixed coord0 = sB)
    // Relations force 3 sA = 3 sB and shared coord O1 = sA - sB = 0 -> illegal.
    // So this exact pair must NOT conflict through that overlap; check the
    // solver returns no witness for the disjoint-domain variant below.
    const a = { intervals: [100, 200], rateRange: [1, 1], allowRepeat: true };
    const b = { intervals: [100, 200], rateRange: [1, 1], allowRepeat: true };
    // They DO conflict via the no-merge shape O=[100,200] (mode 0/0), so the
    // overall answer is conflict; the first returned witness uses mode 0/0.
    const w = findConflictWitness(a, b);
    assert.ok(w);
    assert.equal(w.modeA, 0);
    assert.equal(w.modeB, 0);
    assert.deepEqual(w.witness.map(Number), [100, 200]);
  });

  test('a feasible overlapping-pair configuration is found and verified', () => {
    // Build overlap geometry with positive shared coordinate:
    // Choose L=3, A merge j=0 with primitive pA=[pa0, pa1] (qA=pa0, fixed O2=sA*pa1)
    // B merge k=1 with primitive pB=[pb0, pb1] (qB=pb1 at merge index1, fixed O0=sB*pb0)
    // Shared coord r=1: O1 = sA*pa0 - sB*pb0 = sB*pb1 - sA*pa1
    // Choose scales sA=1, sB=1 and pick pA=[5,10] (aA=g*pA with g=1 -> intervals [5,10])
    // and pB=[2,3] (intervals [2,3]):
    //   O0 = sB*pb0 = 2
    //   O2 = sA*pa1 = 10
    //   O1 from A sum: sA*pa0 - O0 = 5 - 2 = 3
    //   Check B sum: O1 + O2 = 3 + 10 = 13 = sB*pb1? pb1=3 -> 3. NOT equal.
    // Solve the consistency equation instead: sB(pb0+pb1) = sA(pa0+pa1)
    // with sA=sB=1 requires pb0+pb1 = pa0+pa1 = 15.
    // Pick pA=[5,10] sum 15; pB=[6,9] sum 15.
    //   O0 = sB*pb0 = 6 (B fixed coord0 = pB[0])
    //   O2 = sA*pa1 = 10 (A fixed coord2 = pA[1])
    //   O1 = sA*pa0 - O0 = 5 - 6 = -1 -> negative! Choose ordering/values so D>0:
    // Need pa0 > pb0 (for O1 = pa0 - pb0 > 0) AND pa1 > pb1? From equality
    // pa0+pa1 = pb0+pb1, pa0>pb0 implies pa1<pb1; the other expression
    // O1 = pb1 - pa1 > 0 consistent. Pick pA=[9,6] (sum15), pB=[4,11] (sum15):
    //   O0 = pb0 = 4; O2 = pa1 = 6; O1 = pa0 - O0 = 9-4 = 5 (also pb1-pa1=11-6=5).
    const a = { intervals: [9, 6], rateRange: [1, 1], allowRepeat: true }; // primitive [9,6], gcd 3 -> [3,2]!
    // NOTE normalize reduces by gcd; use coprime values to keep the derived
    // primitive exactly as designed: [9, 4]? redesign below in code via direct check.
    //
    // Use coprime design: pA=[9, 4] sum 13; pB=[6, 7] sum 13 (gcds are 1).
    // Geometry A merge j=0 (qA=pA0=9, fixed O2=sA*pA1=4).
    //        B merge k=1 (qB=pB1=7, fixed O0=sB*pB0=6).
    // With sA=sB=1: O0=6, O2=4, O1 = 9-6 = 3 = 7-4. Witness O=[6,3,4].
    const A = { intervals: [9, 4], rateRange: [1, 1], allowRepeat: true };
    const B = { intervals: [6, 7], rateRange: [1, 1], allowRepeat: true };
    // Direct acceptance of the designed observation under the intended merges:
    assert.equal(acceptsObservation(normalizeTemplate(A), [6, 3, 4]), true);
    assert.equal(acceptsObservation(normalizeTemplate(B), [6, 3, 4]), true);
    const w = findConflictWitness(A, B);
    assert.ok(w);
    assert.deepEqual(w.witness.map(Number), [6, 3, 4]);
    // The solver may return another feasible config first, but the witness it
    // returns must still be universally valid.
    assert.ok(witnessCrossCheck(A, B, w).ok);
  });

  test('disjoint merge pairs with all coordinates pinned are solved', () => {
    // n=3, L=4: A merge j=0 pair {0,1}; B merge k=2 pair {2,3} (disjoint).
    // Design O first, then derive templates whose primitive shapes match the
    // pinned-coordinate relations at r=1 with scale 1.
    // Let O=[2,3,5,7].
    // A merges pair 0 -> XA=[5, O2=5?, ...] wait A canonical length 3:
    // merge j=0: XA = [O0+O1, O2, O3] = [5,5,7] -> A intervals [5,5,7]
    // (primitive gcd1 -> [5,5,7]), rate [1,1].
    // B merges j=2: XB = [O0, O1, O2+O3] = [2,3,12] -> B intervals [2,3,12].
    const O = [2, 3, 5, 7];
    const A = { intervals: [5, 5, 7], rateRange: [1, 1], allowRepeat: true };
    const B = { intervals: [2, 3, 12], rateRange: [1, 1], allowRepeat: true };
    assert.equal(acceptsObservation(normalizeTemplate(A), O), true);
    assert.equal(acceptsObservation(normalizeTemplate(B), O), true);
    const w = findConflictWitness(A, B);
    assert.ok(w);
    assert.ok(witnessCrossCheck(A, B, w).ok);
  });

  test('large exact-integer witness with fractional rates stays exact', () => {
    // A: [1000,2000], g=1000, rate fixed at 1/4 -> only integer shape scale
    // sA = 250, so the shared observation is O = [250,500].
    const A = { intervals: [1000, 2000], rateRange: ['1/4', '1/4'], allowRepeat: false };
    // B: [500,1000], g=500, rate fixed at 1/2 -> sB = 250 -> same O.
    const B = { intervals: [500, 1000], rateRange: ['1/2', '1/2'], allowRepeat: false };
    const w = findConflictWitness(A, B);
    assert.ok(w);
    assert.deepEqual(w.witness.map(Number), [250, 500]);
    assert.equal(w.scaleA.toString(), '250');
    assert.equal(w.scaleB.toString(), '250');
    // A rate just outside its fixed bound cannot share that observation.
    const C = { intervals: [1000, 2000], rateRange: ['1/5', '1/5'], allowRepeat: false };
    assert.equal(templatesConflict(C, B), false);
  });
});

// ---------------------------------------------------------------------------
// Judgement interface shape
// ---------------------------------------------------------------------------

describe('judgeConflict interface', () => {
  test('returns exactly { conflict, templateIds }', () => {
    const candidate = { intervals: [100, 200], rateRange: [1, 1], allowRepeat: false };
    const corpus = [
      { id: 'T-1', intervals: [100, 200], rateRange: [1, 1], allowRepeat: false },
      { id: 'T-2', intervals: [999, 888], rateRange: [0.1, 9], allowRepeat: false },
    ];
    const j = judgeConflict(candidate, corpus);
    assert.deepEqual(Object.keys(j).sort(), ['conflict', 'templateIds']);
    assert.equal(j.conflict, true);
    assert.deepEqual(j.templateIds, ['T-1']);
    assert.ok(Object.isFrozen(j));
    assert.ok(Object.isFrozen(j.templateIds));
  });

  test('no conflict yields empty ids', () => {
    const j = judgeConflict(
      { intervals: [1, 2, 3], rateRange: [1, 1], allowRepeat: false },
      [{ id: 'X', intervals: [4, 5, 6], rateRange: [1, 1], allowRepeat: false }],
    );
    assert.deepEqual(j, { conflict: false, templateIds: [] });
  });

  test('corpus entries may be normalized records { id, tpl }', () => {
    const tpl = normalizeTemplate({ intervals: [7, 14], rateRange: [1, 1], allowRepeat: false });
    const j = judgeConflict({ intervals: [7, 14], rateRange: [1, 1], allowRepeat: false }, [{ id: 'N1', tpl }]);
    assert.deepEqual(j.templateIds, ['N1']);
  });
});

// ---------------------------------------------------------------------------
// Differential testing against an independent bounded exhaustive oracle
// ---------------------------------------------------------------------------

describe('differential vs exhaustive integer observation oracle', () => {
  test('90 seeded random small templates agree with brute force', () => {
    const seed = 20261207;
    const rng = mulberry32(seed);
    let conflicts = 0;
    for (let i = 0; i < 90; i += 1) {
      const a = randomSpec(rng);
      const b = randomSpec(rng);
      const got = templatesConflict(a, b);
      const expected = oracleConflict(a, b, { maxLen: 4, bound: 10 });
      assert.equal(
        got,
        expected.conflict,
        `pair #${i} seed=${seed} a=${JSON.stringify(a)} b=${JSON.stringify(b)} ` +
          `solver=${got} oracle=${expected.conflict} obs=${JSON.stringify(expected.observation)}`,
      );
      if (got) {
        conflicts += 1;
        const w = findConflictWitness(a, b);
        assert.ok(w, `solver reported conflict but no witness for pair #${i}`);
        const cross = witnessCrossCheck(a, b, w);
        assert.ok(cross.ok, `witness cross-check failed pair #${i}: ${JSON.stringify(cross)}`);
      }
    }
    // Sanity: the random pool must actually exercise conflicts.
    assert.ok(conflicts > 0, `differential pool produced no conflicts (${conflicts})`);
  });

  test('60 exact-rate random templates agree with a tighter brute-force box', () => {
    const rng = mulberry32(424242);
    let conflicts = 0;
    for (let i = 0; i < 60; i += 1) {
      const nA = 1 + Math.floor(rng() * 4);
      const nB = 1 + Math.floor(rng() * 4);
      const a = {
        intervals: Array.from({ length: nA }, () => 1 + Math.floor(rng() * 5)),
        rateRange: [1, 1],
        allowRepeat: rng() < 0.5,
      };
      const b = {
        intervals: Array.from({ length: nB }, () => 1 + Math.floor(rng() * 5)),
        rateRange: [1, 1],
        allowRepeat: rng() < 0.5,
      };
      const got = templatesConflict(a, b);
      // Exact r=1: every witness coordinate is bounded by max interval (5)
      // plus merge sums that are themselves template intervals.
      const expected = oracleConflict(a, b, { maxLen: 5, bound: 6 });
      assert.equal(
        got,
        expected.conflict,
        `exact-rate pair #${i} a=${JSON.stringify(a)} b=${JSON.stringify(b)}`,
      );
      if (got) {
        conflicts += 1;
        const w = findConflictWitness(a, b);
        assert.ok(w);
        assert.ok(witnessCrossCheck(a, b, w).ok);
      }
    }
    assert.ok(conflicts > 0);
  });
});

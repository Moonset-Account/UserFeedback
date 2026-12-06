import { test, describe } from 'node:test';
import assert from 'node:assert/strict';

import { templatesConflict, findConflictWitness } from '../index.js';
import { oracleAccepts, witnessCrossCheck } from './helpers.mjs';

/**
 * Exhaustive finite-matrix verification.
 *
 * For a small closed universe of synthetic templates we precompute, with the
 * independent plain-number oracle, the set of bounded integer observations
 * each template accepts.  The box is provably complete for the universe:
 * intervals <= maxInterval and rate hi <= maxHi imply every coordinate of
 * any accepted observation is <= maxInterval*maxHi and length <= maxLen+1.
 * Every ordered template pair is then compared solver-vs-oracle.
 */

const RATE_PAIRS = [
  ['1/2', '1/2'],
  ['1/2', '1'],
  ['1/2', '2'],
  ['1', '1'],
  ['1', '2'],
  ['2', '2'],
];

function buildUniverse({ values, maxLen }) {
  const shapes = [];
  for (let len = 1; len <= maxLen; len += 1) {
    const total = values.length ** len;
    for (let code = 0; code < total; code += 1) {
      const intervals = new Array(len);
      let c = code;
      for (let i = 0; i < len; i += 1) {
        intervals[i] = values[c % values.length];
        c = Math.floor(c / values.length);
      }
      shapes.push(intervals);
    }
  }
  const universe = [];
  for (const intervals of shapes) {
    for (const rateRange of RATE_PAIRS) {
      for (const allowRepeat of [false, true]) {
        universe.push({ intervals: intervals.slice(), rateRange: rateRange.slice(), allowRepeat });
      }
    }
  }
  return universe;
}

function observationBox({ maxLen, bound }) {
  const out = [];
  for (let len = 1; len <= maxLen; len += 1) {
    const count = bound ** len;
    for (let code = 0; code < count; code += 1) {
      const obs = new Array(len);
      let c = code;
      for (let i = 0; i < len; i += 1) {
        obs[i] = 1 + (c % bound);
        c = Math.floor(c / bound);
      }
      out.push(obs);
    }
  }
  return out;
}

function acceptedKeySet(spec, observations) {
  const set = new Set();
  for (const obs of observations) {
    if (oracleAccepts(spec, obs)) set.add(obs.join(','));
  }
  return set;
}

function oraclePairConflict(setA, setB) {
  const [small, large] = setA.size <= setB.size ? [setA, setB] : [setB, setA];
  for (const key of small) if (large.has(key)) return true;
  return false;
}

function runMatrix(name, { values, maxLen, bound }) {
  test(`exhaustive matrix ${name}: solver agrees with oracle for every pair`, () => {
    const universe = buildUniverse({ values, maxLen });
    const observations = observationBox({ maxLen: maxLen + 1, bound });
    const sets = universe.map((spec) => acceptedKeySet(spec, observations));

    let solverConflicts = 0;
    let oracleConflicts = 0;
    let witnessChecks = 0;

    for (let i = 0; i < universe.length; i += 1) {
      for (let j = 0; j < universe.length; j += 1) {
        const a = universe[i];
        const b = universe[j];
        const solver = templatesConflict(a, b);
        const oracle = oraclePairConflict(sets[i], sets[j]);
        if (solver) solverConflicts += 1;
        if (oracle) oracleConflicts += 1;
        assert.equal(
          solver,
          oracle,
          `mismatch pair #${i}/#${j}\n A=${JSON.stringify(a)}\n B=${JSON.stringify(b)}\n solver=${solver} oracle=${oracle}`,
        );
        if (solver) {
          const w = findConflictWitness(a, b);
          assert.ok(w, `solver true but no witness pair #${i}/#${j}`);
          const cross = witnessCrossCheck(a, b, w);
          assert.ok(cross.ok, `witness invalid pair #${i}/#${j}: ${JSON.stringify(cross)}`);
          witnessChecks += 1;
        }
      }
    }

    // The matrix must contain real conflicts and real non-conflicts, and the
    // solver must have produced verifiable witnesses for every positive pair.
    assert.ok(solverConflicts > 0, 'matrix produced no solver conflicts');
    assert.ok(solverConflicts < universe.length ** 2, 'every pair conflicts; matrix is too weak');
    assert.equal(solverConflicts, oracleConflicts);
    assert.equal(witnessChecks, solverConflicts);
  });
}

describe('exhaustive small-template verification', () => {
  // 14 shapes * 6 ranges * 2 repeat flags = 168 templates -> 28,224 pairs.
  runMatrix('values{1,2} lengths1..3', { values: [1, 2], maxLen: 3, bound: 4 });
  // 12 shapes * 6 * 2 = 144 templates -> 20,736 pairs, slightly wider values.
  runMatrix('values{1,2,3} lengths1..2', { values: [1, 2, 3], maxLen: 2, bound: 6 });
});

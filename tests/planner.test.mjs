// Functional tests for the adaptive prefix enumeration planner.
// Run: node --test tests/*.test.mjs
// All data here is local synthetic binary address tables; no network or
// real device/account is involved.

import { describe, test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

import {
  planEnumeration,
  solveEnumeration,
  verifySolved,
  buildPrefixContext,
  observationForMask,
  filterBeliefByObservation,
  enumerateLegalMasks,
  sharedBitCount,
  trieDistance,
  createTrieDistanceCost,
  createFlatRoundCost,
  createSuffixResendCost,
  buildSequentialTree,
  evaluateTreeOnMasks,
  PlannerError,
} from '../src/index.js';
import { oracleOptimalWorst, GOLDEN_A4, CAP_TABLE } from './oracle.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const workspaceRoot = path.resolve(here, '..');

function tracesOf(options) {
  const solved = solveEnumeration(options);
  const verification = verifySolved(solved);
  return { solved, verification, traces: verification.traces };
}

function findTrace(traces, addresses) {
  const want = [...addresses].sort().join(',');
  const trace = traces.find((t) => [...t.onlineAddresses].sort().join(',') === want);
  assert.ok(trace, `trace for instance [${want}] should exist`);
  return trace;
}

describe('observation model and single-address exclusion', () => {
  const ctx = buildPrefixContext(GOLDEN_A4);

  test('prefix universe contains root and every table prefix', () => {
    assert.deepEqual(ctx.prefixes, ['', '0', '1', '00', '01', '10', '11']);
    assert.equal(ctx.prefixId.get('0'), 1);
    assert.deepEqual(ctx.rangeMask[ctx.prefixId.get('0')], 0b0011);
    assert.deepEqual(ctx.rangeMask[ctx.prefixId.get('1')], 0b1100);
  });

  test('three observation kinds on a synthetic {00,10} instance', () => {
    const mask = (1 << 0) | (1 << 2); // addresses 00 and 10 online
    assert.equal(observationForMask(mask, ctx.prefixId.get(''), ctx).type, 'collision');
    const at0 = observationForMask(mask, ctx.prefixId.get('0'), ctx);
    assert.equal(at0.type, 'single');
    assert.equal(at0.address, '00');
    assert.equal(at0.addressIndex, 0);
    const at1 = observationForMask(mask, ctx.prefixId.get('1'), ctx);
    assert.equal(at1.type, 'single');
    assert.equal(at1.address, '10');
    assert.equal(observationForMask(mask, ctx.prefixId.get('01'), ctx).type, 'empty');
    assert.equal(observationForMask(mask, ctx.prefixId.get('11'), ctx).type, 'empty');
    assert.equal(
      observationForMask(mask, ctx.prefixId.get('00'), ctx).address,
      '00',
    );
  });

  test('a single reply at prefix 0 excludes the other address in range', () => {
    const pid0 = ctx.prefixId.get('0');
    // Instance with only address 00 online; the reply is single(00) at prefix 0.
    const obs = observationForMask(1 << 0, pid0, ctx);
    assert.equal(obs.key, `S:${pid0}:0`);
    const allMasks = Array.from({ length: 1 << ctx.n }, (_, m) => m);
    const filtered = filterBeliefByObservation(allMasks, obs, pid0, ctx);
    // Masks whose intersection with range('0') is exactly {00}: bit0=1, bit1=0,
    // bits for 10/11 free -> [1, 5, 9, 13].  Address 01 is excluded.
    assert.deepEqual(filtered.sort((a, b) => a - b), [1, 5, 9, 13]);
    for (const m of filtered) {
      assert.equal(m & (1 << 1), 0, 'address 01 must be offline');
      assert.equal(m & (1 << 0), 1, 'address 00 must be online');
    }
  });
});

describe('hand-computed golden tree (A4, bounds 1..2, default cost)', () => {
  const options = { addresses: GOLDEN_A4, minDevices: 1, maxDevices: 2 };
  const plan = planEnumeration(options);

  test('DP optimum and exhaustive execution agree on exact value 5', () => {
    assert.equal(plan.optimalWorstCost, 5);
    assert.equal(plan.tree.query, '0');
    assert.equal(plan.verification.legalInstanceCount, 10);
    assert.equal(plan.verification.exhaustiveMaxCost, 5);
    assert.equal(plan.verification.optimalMatchesExhaustive, true);
    assert.equal(plan.verification.slowestInstanceCount, 6);
  });

  test('slowest instance is the singleton {00} with the predicted two-round trace', () => {
    assert.deepEqual(plan.slowest.instance.addresses, ['00']);
    assert.equal(plan.slowest.instance.mask, 1);
    assert.equal(plan.slowest.totalCost, 5);
    assert.equal(plan.slowest.rounds.length, 2);

    const [r1, r2] = plan.slowest.rounds;
    assert.deepEqual(
      {
        round: r1.round,
        prefix: r1.prefix,
        previousPrefix: r1.previousPrefix,
        sharedBits: r1.sharedBits,
        switchCost: r1.switchCost,
        windowCost: r1.windowCost,
        roundCost: r1.roundCost,
        observation: r1.observation,
        cumulativeCost: r1.cumulativeCost,
      },
      {
        round: 1,
        prefix: '0',
        previousPrefix: null,
        sharedBits: 0,
        switchCost: 1,
        windowCost: 1,
        roundCost: 2,
        observation: { type: 'single', address: '00' },
        cumulativeCost: 2,
      },
    );
    assert.deepEqual(
      {
        prefix: r2.prefix,
        previousPrefix: r2.previousPrefix,
        sharedBits: r2.sharedBits,
        switchCost: r2.switchCost,
        windowCost: r2.windowCost,
        roundCost: r2.roundCost,
        observation: r2.observation,
        cumulativeCost: r2.cumulativeCost,
      },
      {
        prefix: '1',
        previousPrefix: '0',
        sharedBits: 0,
        switchCost: 2,
        windowCost: 1,
        roundCost: 3,
        observation: { type: 'empty', address: null },
        cumulativeCost: 5,
      },
    );
  });

  test('all ten legal instances are identified correctly and costs match', () => {
    const { traces } = tracesOf(options);
    assert.equal(traces.length, 10);
    for (const trace of traces) {
      assert.equal(trace.identifiedMask, trace.mask);
      assert.deepEqual(trace.identifiedAddresses, trace.onlineAddresses);
      assert.ok(trace.totalCost <= 5);
    }
  });

  test('collision at prefix 0 plus upper bound 2 stops after one round for {00,01}', () => {
    const { traces } = tracesOf(options);
    const trace = findTrace(traces, ['00', '01']);
    assert.equal(trace.rounds.length, 1);
    assert.equal(trace.rounds[0].prefix, '0');
    assert.equal(trace.rounds[0].observation.type, 'collision');
    assert.equal(trace.totalCost, 2);
    assert.equal(trace.termination.reason, 'upper-count-bound');
    assert.equal(trace.termination.upperBoundDecisive, true);
    assert.equal(trace.termination.observationOnlyCandidateCount, 4);
  });

  test('plan is deterministic across runs', () => {
    const a = planEnumeration(options);
    const b = planEnumeration(options);
    assert.equal(JSON.stringify(a.tree), JSON.stringify(b.tree));
    assert.deepEqual(a.slowest, b.slowest);
  });

  test('oracle reference agrees on the golden optimum', () => {
    assert.equal(oracleOptimalWorst(options), 5);
  });
});

describe('boundary cases required by the problem', () => {
  test('single address table with default bounds includes the empty instance', () => {
    const plan = planEnumeration({ addresses: ['0'] });
    assert.equal(plan.optimalWorstCost, 1);
    assert.equal(plan.tree.query, '');
    assert.equal(plan.verification.legalInstanceCount, 2); // empty + {0}
    assert.equal(plan.verification.slowestInstanceCount, 2);
    // Mask 0 is the first legal mask and is the first slowest trace.
    assert.deepEqual(plan.slowest.instance.addresses, []);
    assert.equal(plan.slowest.rounds[0].observation.type, 'empty');
    assert.equal(plan.slowest.totalCost, 1);
  });

  test('bounds pinning the exact set costs zero queries', () => {
    const pinned = planEnumeration({ addresses: ['0', '1'], minDevices: 2, maxDevices: 2 });
    assert.equal(pinned.optimalWorstCost, 0);
    assert.equal(pinned.tree.leaf, true);
    assert.equal(pinned.slowest.rounds.length, 0);
    assert.deepEqual(pinned.slowest.instance.addresses, ['0', '1']);

    const emptyPinned = planEnumeration({ addresses: ['0', '1'], minDevices: 0, maxDevices: 0 });
    assert.equal(emptyPinned.optimalWorstCost, 0);
    assert.deepEqual(emptyPinned.slowest.instance.addresses, []);
  });

  test('exactly-one-device bound makes the root single reply sufficient', () => {
    const plan = planEnumeration({ addresses: GOLDEN_A4, minDevices: 1, maxDevices: 1 });
    assert.equal(plan.optimalWorstCost, 1);
    assert.equal(plan.tree.query, '');
    assert.equal(plan.verification.slowestInstanceCount, 4);
    for (const trace of plan.slowestTraces) {
      assert.equal(trace.rounds.length, 1);
      assert.equal(trace.rounds[0].observation.type, 'single');
      assert.equal(trace.totalCost, 1);
    }
  });

  test('all-empty instance under full bounds yields only empty observations', () => {
    const { traces } = tracesOf({ addresses: GOLDEN_A4, minDevices: 0, maxDevices: 4 });
    const empty = findTrace(traces, []);
    assert.ok(empty.rounds.length >= 1);
    for (const row of empty.rounds) assert.equal(row.observation.type, 'empty');
    assert.equal(empty.identifiedMask, 0);
  });

  test('upper count bound removes the last query and improves the optimum', () => {
    const capped = planEnumeration({ addresses: CAP_TABLE, minDevices: 1, maxDevices: 2 });
    const uncapped = planEnumeration({ addresses: CAP_TABLE, minDevices: 1, maxDevices: 4 });
    // Exact values cross-checked by the independent oracle in the other file.
    assert.equal(capped.optimalWorstCost, 4);
    assert.equal(uncapped.optimalWorstCost, 9);
    assert.ok(capped.optimalWorstCost < uncapped.optimalWorstCost);
    const { traces } = tracesOf({ addresses: CAP_TABLE, minDevices: 1, maxDevices: 2 });
    const capStopped = traces.filter((t) => t.termination.upperBoundDecisive);
    assert.ok(capStopped.length >= 1, 'at least one path must finish via the upper bound');
    for (const t of capStopped) {
      assert.equal(t.onlineAddresses.length, 2);
      assert.ok(t.rounds.length <= 2);
    }
  });

  test('non-identifiable nested variable-length table is rejected clearly', () => {
    const nested = ['011', '1011', '1010', '001', '1001', '0010', '00', '101'];
    assert.throws(
      () => planEnumeration({ addresses: nested, minDevices: 2, maxDevices: 6 }),
      /not identifiable/,
    );
  });

  test('invalid inputs raise PlannerError', () => {
    assert.throws(() => planEnumeration({ addresses: [] }), PlannerError);
    assert.throws(() => planEnumeration({ addresses: [''] }), PlannerError);
    assert.throws(() => planEnumeration({ addresses: ['0', '2'] }), PlannerError);
    assert.throws(() => planEnumeration({ addresses: ['0', '0'] }), /duplicate/);
    assert.throws(
      () => planEnumeration({ addresses: ['0'], minDevices: 2, maxDevices: 2 }),
      /within \[0, 1\]/,
    );
    assert.throws(
      () => planEnumeration({ addresses: ['0'], minDevices: 2, maxDevices: 1 }),
      /minDevices \(2\) > maxDevices \(1\)/,
    );
    assert.throws(() => planEnumeration({ addresses: ['0'], cost: { model: 'nope' } }), /unknown cost model/);
  });
});

describe('switching-cost model and prefix locality', () => {
  test('shared-bit and trie-distance helpers', () => {
    assert.equal(sharedBitCount('010', '011'), 2);
    assert.equal(sharedBitCount('0', null), 0);
    assert.equal(trieDistance('0', '1'), 2);
    assert.equal(trieDistance('00', '0'), 1);
    assert.equal(trieDistance('010', '011'), 2);
    const cost = createTrieDistanceCost({ windowCost: 1, bitCost: 1 });
    assert.equal(cost('00', null), 3); // window 1 + two prefix edges
    assert.equal(cost('01', '00'), 3); // window 1 + distance 2
    const suffix = createSuffixResendCost();
    assert.equal(suffix('011', '01'), 2); // window 1 + one new suffix bit
    const flat = createFlatRoundCost({ windowCost: 7 });
    assert.equal(flat('000', '111'), 7);
  });

  test('flat cost minimises round count and weighted optimum is never smaller', () => {
    const weighted = planEnumeration({ addresses: GOLDEN_A4, minDevices: 1, maxDevices: 2 });
    const flat = planEnumeration({
      addresses: GOLDEN_A4,
      minDevices: 1,
      maxDevices: 2,
      cost: { model: 'flat', windowCost: 1 },
    });
    assert.equal(flat.optimalWorstCost, oracleOptimalWorst({
      addresses: GOLDEN_A4, minDevices: 1, maxDevices: 2, cost: { model: 'flat' },
    }));
    assert.ok(weighted.optimalWorstCost >= flat.optimalWorstCost);
    assert.equal(flat.verification.optimalMatchesExhaustive, true);
    // With unit flat cost every trace total equals its number of rounds.
    for (const trace of flat.slowestTraces) {
      assert.equal(trace.totalCost, trace.rounds.length);
    }
  });

  test('suffix-resend model is optimised and verified', () => {
    const plan = planEnumeration({
      addresses: ['000', '001', '010', '100'],
      minDevices: 1,
      maxDevices: 3,
      cost: { model: 'suffix-resend', windowCost: 1, bitCost: 2 },
    });
    const oracle = oracleOptimalWorst({
      addresses: ['000', '001', '010', '100'],
      minDevices: 1,
      maxDevices: 3,
      cost: { model: 'suffix-resend', windowCost: 1, bitCost: 2 },
    });
    assert.equal(plan.optimalWorstCost, oracle);
    assert.equal(plan.verification.optimalMatchesExhaustive, true);
    for (const row of plan.slowest.rounds) {
      assert.ok(row.switchCost !== null && row.switchCost >= 0);
    }
  });

  test('custom additive cost function is honoured end to end', () => {
    const costFn = (prefix) => 2 + prefix.length; // cost grows with queried prefix length
    const plan = planEnumeration({ addresses: GOLDEN_A4, minDevices: 0, maxDevices: 4, cost: costFn });
    assert.equal(plan.verification.optimalMatchesExhaustive, true);
    assert.ok(plan.optimalWorstCost > 0);
    assert.ok(plan.slowest.rounds.length > 0);
  });

  test('cost-aware planner beats the naive sequential full-address chain (interleaving locality)', () => {
    const addresses = ['000', '001', '010', '111']; // tight 00/01 cluster + distant 111
    const options = { addresses, minDevices: 1, maxDevices: 4, cost: { model: 'trie-distance' } };
    const plan = planEnumeration(options);
    const baseline = buildSequentialTree(addresses, { model: 'trie-distance' });
    const masks = enumerateLegalFor(addresses, 1, 4);
    const evaluated = evaluateTreeOnMasks(
      baseline.tree,
      baseline.ctx,
      baseline.costFn,
      masks,
      { minDevices: 1, maxDevices: 4 },
    );
    for (const trace of evaluated.traces) assert.equal(trace.identifiedMask, trace.mask);
    assert.ok(plan.optimalWorstCost < evaluated.maxCost, {
      message: `planner ${plan.optimalWorstCost} should beat sequential baseline ${evaluated.maxCost}`,
    });
    // The planner's slowest trace is a real interleaved prefix walk with costs
    // computed from shared bits; every row carries the shared-bit count.
    for (const row of plan.slowest.rounds) {
      assert.equal(typeof row.sharedBits, 'number');
      assert.ok(row.sharedBits >= 0);
    }
  });
});

describe('README and CLI evidence', () => {
  test('README documents API, run command and validation scope', async () => {
    const readme = await readFile(path.join(workspaceRoot, 'README.md'), 'utf8');
    for (const needle of [
      'planEnumeration',
      'node --test tests/*.test.mjs',
      'npm test',
      'slowest',
      '验证',
    ]) {
      assert.ok(readme.includes(needle), `README should mention ${JSON.stringify(needle)}`);
    }
  });
});

// Local helper for the baseline dominance test.
function enumerateLegalFor(addresses, min, max) {
  const ctx = buildPrefixContext(addresses);
  return enumerateLegalMasks(ctx.n, min, max);
}

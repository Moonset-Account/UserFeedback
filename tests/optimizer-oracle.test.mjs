// Optimality cross-check: the src planner's reported optimum must equal the
// independent reference minimax oracle in tests/oracle.mjs on every synthetic
// case.  The returned tree is additionally executed exhaustively by
// planEnumeration itself (verification block).  We also check the planner is
// never worse than the sequential full-address baseline.

import { describe, test } from 'node:test';
import assert from 'node:assert/strict';

import { planEnumeration, evaluateSequentialBaseline } from '../src/index.js';
import {
  oracleOptimalWorst,
  randomFixedTable,
  GOLDEN_A4,
  CAP_TABLE,
} from './oracle.mjs';

const EXPLICIT_CASES = [
  {
    name: 'single address, all subsets',
    addresses: ['0'],
    minDevices: 0,
    maxDevices: 1,
    cost: { model: 'trie-distance' },
    oracleCost: { model: 'trie-distance' },
  },
  {
    name: 'two addresses, exactly one device',
    addresses: ['0', '1'],
    minDevices: 1,
    maxDevices: 1,
    cost: { model: 'trie-distance' },
    oracleCost: { model: 'trie-distance' },
  },
  {
    name: 'golden A4 bounds 1..2',
    addresses: GOLDEN_A4,
    minDevices: 1,
    maxDevices: 2,
    cost: { model: 'trie-distance' },
    oracleCost: { model: 'trie-distance' },
    expected: 5,
  },
  {
    name: 'golden A4 all subsets',
    addresses: GOLDEN_A4,
    minDevices: 0,
    maxDevices: 4,
    cost: { model: 'trie-distance' },
    oracleCost: { model: 'trie-distance' },
  },
  {
    name: 'cap table bounds 1..2',
    addresses: CAP_TABLE,
    minDevices: 1,
    maxDevices: 2,
    cost: { model: 'trie-distance' },
    oracleCost: { model: 'trie-distance' },
    expected: 4,
  },
  {
    name: 'cap table uncapped',
    addresses: CAP_TABLE,
    minDevices: 1,
    maxDevices: 4,
    cost: { model: 'trie-distance' },
    oracleCost: { model: 'trie-distance' },
    expected: 9,
  },
  {
    name: 'cluster plus distant address',
    addresses: ['000', '001', '010', '111'],
    minDevices: 1,
    maxDevices: 4,
    cost: { model: 'trie-distance' },
    oracleCost: { model: 'trie-distance' },
  },
  {
    name: 'benign mixed-length table',
    addresses: ['0', '01', '10'],
    minDevices: 0,
    maxDevices: 3,
    cost: { model: 'trie-distance' },
    oracleCost: { model: 'trie-distance' },
  },
  {
    name: 'golden A4 flat round cost',
    addresses: GOLDEN_A4,
    minDevices: 1,
    maxDevices: 2,
    cost: { model: 'flat', windowCost: 1 },
    oracleCost: { model: 'flat', windowCost: 1 },
  },
  {
    name: 'cap table suffix-resend weighted',
    addresses: CAP_TABLE,
    minDevices: 1,
    maxDevices: 3,
    cost: { model: 'suffix-resend', windowCost: 1, bitCost: 2 },
    oracleCost: { model: 'suffix-resend', windowCost: 1, bitCost: 2 },
  },
  {
    name: 'cluster flat',
    addresses: ['000', '001', '010', '111'],
    minDevices: 1,
    maxDevices: 4,
    cost: { model: 'flat' },
    oracleCost: { model: 'flat' },
  },
];

describe('explicit synthetic matrix vs independent oracle', () => {
  for (const c of EXPLICIT_CASES) {
    test(c.name, () => {
      const plan = planEnumeration({
        addresses: c.addresses,
        minDevices: c.minDevices,
        maxDevices: c.maxDevices,
        cost: c.cost,
      });
      const expected = oracleOptimalWorst({
        addresses: c.addresses,
        minDevices: c.minDevices,
        maxDevices: c.maxDevices,
        cost: c.oracleCost,
      });
      assert.equal(plan.optimalWorstCost, expected, `oracle=${expected} planner=${plan.optimalWorstCost}`);
      if (c.expected !== undefined) assert.equal(plan.optimalWorstCost, c.expected);
      assert.equal(plan.verification.optimalMatchesExhaustive, true);

      // The exact planner must dominate the feasible sequential chain baseline.
      // The chain queries each full address as an isolation query; that is a
      // correct complete plan only for prefix-free (equal-length) tables.  For
      // prefix-nested mixed-length tables a collision on a short prefix can
      // hide the short table entry, so the chain is only a cost reference.
      const prefixFree = c.addresses.every((a) => a.length === c.addresses[0].length);
      if (prefixFree) {
        const baseline = evaluateSequentialBaseline({
          addresses: c.addresses,
          minDevices: c.minDevices,
          maxDevices: c.maxDevices,
          cost: c.cost,
        });
        assert.ok(
          plan.optimalWorstCost <= baseline.maxCost + 1e-9,
          `planner ${plan.optimalWorstCost} must be <= sequential baseline ${baseline.maxCost}`,
        );
        for (const trace of baseline.traces) assert.equal(trace.identifiedMask, trace.mask);
      }
    });
  }
});

describe('seeded random fixed-length tables vs oracle', () => {
  const randomCases = [];
  // Deterministic synthetic sweep: small n so the independent oracle stays fast.
  const seeds = [101, 202, 303, 404, 505, 606];
  seeds.forEach((seed, i) => {
    const n = 2 + (i % 5); // 2..6
    const length = Math.max(2, Math.ceil(Math.log2(n)) + 1); // 3..? enough slots
    const addresses = randomFixedTable(n, length, seed);
    const minDevices = i % 3 === 0 ? 0 : 1;
    const maxDevices = i % 4 === 0 ? n : Math.max(minDevices, Math.min(n, 2 + (i % 3)));
    const model = i % 3 === 0 ? 'flat' : i % 3 === 1 ? 'trie-distance' : 'suffix-resend';
    randomCases.push({ seed, addresses, minDevices, maxDevices, model });
  });

  for (const c of randomCases) {
    test(`random n=${c.addresses.length} L=${c.addresses[0].length} seed=${c.seed} model=${c.model} bounds=[${c.minDevices},${c.maxDevices}]`, () => {
      const cost = { model: c.model, windowCost: 1, bitCost: 1 };
      const plan = planEnumeration({
        addresses: c.addresses,
        minDevices: c.minDevices,
        maxDevices: c.maxDevices,
        cost,
      });
      const expected = oracleOptimalWorst({
        addresses: c.addresses,
        minDevices: c.minDevices,
        maxDevices: c.maxDevices,
        cost,
      });
      assert.equal(plan.optimalWorstCost, expected);
      assert.equal(plan.verification.optimalMatchesExhaustive, true);
      // Every slowest trace must carry a non-empty round list unless pinned.
      assert.ok(Array.isArray(plan.slowest.rounds));
      // Reported slowest cost equals the verified exhaustive maximum.
      assert.equal(plan.slowest.totalCost, plan.verification.exhaustiveMaxCost);
    });
  }

  test('one larger n=7 smoke case stays exact and finishes', () => {
    const addresses = randomFixedTable(7, 3, 777); // 7 of 8 three-bit addresses
    const options = { addresses, minDevices: 2, maxDevices: 5, cost: { model: 'trie-distance' } };
    const plan = planEnumeration(options);
    const expected = oracleOptimalWorst(options);
    assert.equal(plan.optimalWorstCost, expected);
    assert.equal(plan.verification.legalInstanceCount, 112); // C(7,2..5)
    assert.equal(plan.verification.optimalMatchesExhaustive, true);
  });

  test('n=8 fixed 4-bit table (238 legal sets) matches the oracle at scale', () => {
    // Deterministic 8-of-16 four-bit address table; bounds give
    // C(8,2)+...+C(8,6) = 238 legal online sets.
    const addresses = randomFixedTable(8, 4, 50);
    assert.equal(addresses.length, 8);
    const options = { addresses, minDevices: 2, maxDevices: 6, cost: { model: 'trie-distance' } };
    const plan = planEnumeration(options);
    assert.equal(plan.verification.legalInstanceCount, 238);
    assert.equal(plan.verification.optimalMatchesExhaustive, true);
    const expected = oracleOptimalWorst(options);
    assert.equal(plan.optimalWorstCost, expected);
    assert.equal(plan.slowest.totalCost, plan.optimalWorstCost);
  });
});

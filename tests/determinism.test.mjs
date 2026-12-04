'use strict';

import test from 'node:test';
import assert from 'node:assert/strict';

import { PreferenceMerger } from '../lib/preference-merger.mjs';

// Deterministic PRNG (mulberry32) so the fuzz run is reproducible.
function mulberry32(seed) {
  let a = seed >>> 0;
  return function rand() {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function shuffle(arr, rand) {
  const out = [...arr];
  for (let i = out.length - 1; i > 0; i -= 1) {
    const j = Math.floor(rand() * (i + 1));
    [out[i], out[j]] = [out[j], out[i]];
  }
  return out;
}

/**
 * Build a synthetic multi-device, multi-account history that exercises:
 *  - gaps and out-of-order delivery (vector clocks reference later seqs),
 *  - causally parallel allow/deny pairs,
 *  - synced allows that dominate every deny,
 *  - a purpose split with inherited denies,
 *  - duplicate events.
 */
function buildScenario() {
  const events = [];
  const push = (e) => events.push(e);

  // Account A, purpose "telemetry" (later split into crash/usage).
  // phone seq 1..4
  push({ account: 'A', purpose: 'telemetry', decision: 'allow', device: 'phone', seq: 1, seen: {} });
  push({ account: 'A', purpose: 'telemetry', decision: 'allow', device: 'phone', seq: 2, seen: { phone: 1 } });
  push({ account: 'A', purpose: 'telemetry', decision: 'allow', device: 'phone', seq: 3, seen: { phone: 2, tablet: 2 } });
  push({ account: 'A', purpose: 'telemetry', decision: 'allow', device: 'phone', seq: 4, seen: { phone: 3, tablet: 2, watch: 1 } });
  // tablet seq 1..3: a parallel deny, then more history.
  push({ account: 'A', purpose: 'telemetry', decision: 'deny', device: 'tablet', seq: 1, seen: {} });
  push({ account: 'A', purpose: 'telemetry', decision: 'deny', device: 'tablet', seq: 2, seen: { tablet: 1 } });
  push({ account: 'A', purpose: 'telemetry', decision: 'allow', device: 'tablet', seq: 3, seen: { tablet: 2, phone: 2 } });
  // watch: a late parallel deny.
  push({ account: 'A', purpose: 'telemetry', decision: 'deny', device: 'watch', seq: 1, seen: {} });

  // Account B, independent history on the same device ids.
  push({ account: 'B', purpose: 'telemetry', decision: 'deny', device: 'phone', seq: 1, seen: {} });
  push({ account: 'B', purpose: 'telemetry', decision: 'allow', device: 'phone', seq: 2, seen: { phone: 1 } });
  push({ account: 'B', purpose: 'telemetry', decision: 'allow', device: 'tablet', seq: 1, seen: {} });

  // Post-upgrade events on the split-out purpose "crash".
  push({ account: 'A', purpose: 'crash', decision: 'allow', device: 'phone', seq: 5, seen: { phone: 4, tablet: 3, watch: 1 } });
  push({ account: 'A', purpose: 'crash', decision: 'deny', device: 'tablet', seq: 4, seen: { tablet: 3, phone: 4, watch: 1 } });

  return events;
}

const INHERITANCE = { telemetry: ['crash', 'usage'] };
const ACCOUNTS = ['A', 'B'];
const PURPOSES = ['telemetry', 'crash', 'usage'];

function fullSnapshot(merger) {
  return ACCOUNTS.flatMap((account) => {
    const states = PURPOSES.map((purpose) => merger.getState(account, purpose));
    return [states, merger.getSuspended(account), merger.listPurposes(account)];
  });
}

test('fuzz: shuffled / batched / duplicated input yields identical state and basis', () => {
  const rand = mulberry32(20261204);
  const scenario = buildScenario();

  // Reference: everything, in causal order, one ingest per event.
  const reference = new PreferenceMerger({ inheritance: INHERITANCE });
  for (const e of scenario) reference.ingest({ ...e, seen: { ...e.seen } });
  const expected = fullSnapshot(reference);

  // Sanity-check the reference resolution itself.
  const aTelemetry = reference.getState('A', 'telemetry');
  // phone#4 saw watch#1 and every tablet deny, so it dominates them all.
  assert.equal(aTelemetry.enabled, true);
  assert.equal(aTelemetry.winner, 'A\u0000phone\u00004');
  // tablet#3 is an allow parallel to watch#1 and is never a winner.
  assert.equal(reference.getState('A', 'crash').enabled, false, 'tablet#4 deny is parallel to phone#5 allow');
  assert.equal(reference.getState('A', 'usage').enabled, false);
  assert.equal(reference.getState('B', 'telemetry').enabled, true);
  assert.equal(reference.getState('A', 'crash').inheritedDenies.length, 3, 'three telemetry denies inherit');
  assert.equal(reference.getSuspended('A').length, 0);
  assert.equal(reference.getSuspended('B').length, 0);

  for (let round = 0; round < 40; round += 1) {
    const merger = new PreferenceMerger({ inheritance: INHERITANCE });

    // Randomly duplicate ~30% of events, then shuffle the whole stream.
    let stream = scenario.flatMap((e) => (
      rand() < 0.3 ? [e, { ...e, seen: { ...e.seen } }] : [e]
    ));
    stream = shuffle(stream, rand);

    if (round % 3 === 0) {
      // Arbitrary batch cuts.
      while (stream.length > 0) {
        const size = 1 + Math.floor(rand() * 4);
        merger.ingestBatch(stream.splice(0, size));
      }
    } else {
      for (const e of stream) merger.ingest(e);
    }

    assert.deepEqual(fullSnapshot(merger), expected, `mismatch in fuzz round ${round}`);
    assert.equal(merger.getSuspended('A').length, 0);
    assert.equal(merger.getSuspended('B').length, 0);
  }
});

test('fuzz: partial prefixes converge with the reference as gaps close', () => {
  const rand = mulberry32(777);
  const scenario = shuffle(buildScenario(), rand);

  const prefix = new PreferenceMerger({ inheritance: INHERITANCE });
  const full = new PreferenceMerger({ inheritance: INHERITANCE });

  // Deliver a random prefix; suspended events must never affect switches.
  const cut = 4 + Math.floor(rand() * 4);
  prefix.ingestBatch(scenario.slice(0, cut));
  full.ingestBatch(scenario);

  for (const account of ACCOUNTS) {
    for (const purpose of PURPOSES) {
      const partial = prefix.getState(account, purpose);
      // Every basis event in the partial view must also appear in the final
      // basis: partial knowledge can only ever mean "off" or the same result.
      for (const id of partial.basis) {
        assert.ok(
          full.getState(account, purpose).basis.includes(id),
          `partial basis event ${id} vanished after full delivery`,
        );
      }
      if (partial.enabled) {
        assert.equal(
          full.getState(account, purpose).enabled,
          true,
          'an enabled switch must stay enabled when more already-causal events arrive',
        );
      }
    }
  }

  // Finish the stream and require exact convergence.
  prefix.ingestBatch(scenario.slice(cut));
  assert.deepEqual(fullSnapshot(prefix), fullSnapshot(full));
});

test('fuzz: an unresolvable gap keeps deterministic suspended state under reshuffles', () => {
  const rand = mulberry32(99);
  const scenario = buildScenario();
  // Drop watch#1 for account A: phone#4, phone#5 and tablet#4 reference it.
  const gappy = scenario.filter(
    (e) => !(e.account === 'A' && e.device === 'watch' && e.seq === 1),
  );

  const run = (order) => {
    const merger = new PreferenceMerger({ inheritance: INHERITANCE });
    merger.ingestBatch(order);
    return {
      suspended: merger.getSuspended('A').map((s) => `${s.device}#${s.seq}`),
      states: ACCOUNTS.flatMap((account) => PURPOSES.map((p) => merger.getState(account, p))),
    };
  };

  const first = run(shuffle(gappy, rand));
  assert.ok(first.suspended.includes('phone#4'));
  assert.ok(first.suspended.includes('phone#5'));
  assert.ok(first.suspended.includes('tablet#4'));
  for (let i = 0; i < 10; i += 1) {
    assert.deepEqual(run(shuffle(gappy, rand)), first);
  }
});

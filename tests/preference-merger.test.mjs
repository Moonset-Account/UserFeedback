'use strict';

import test from 'node:test';
import assert from 'node:assert/strict';

import {
  PreferenceMerger,
  compareClocks,
  clockLE,
  effectiveClock,
  buildInheritanceClosure,
  eventKey,
} from '../lib/preference-merger.mjs';

const ACC = 'acct-1';
const P = 'telemetry';

// Shorthand event builder.
function ev(device, seq, decision, purpose = P, seen = {}, account = ACC) {
  return { account, purpose, decision, device, seq, seen: { ...seen } };
}

const key = (device, seq) => `${ACC}\u0000${device}\u0000${seq}`;

// ---------------------------------------------------------------------------
// Pure helpers
// ---------------------------------------------------------------------------

test('compareClocks: ordering, equality and parallel clocks', () => {
  assert.equal(compareClocks({ d1: 1 }, { d1: 2 }), -1);
  assert.equal(compareClocks({ d1: 2 }, { d1: 1 }), 1);
  assert.equal(compareClocks({ d1: 1, d2: 1 }, { d1: 1, d2: 1 }), 0);
  // Parallel: each has something the other lacks.
  assert.equal(compareClocks({ d1: 1 }, { d2: 1 }), 0);
  assert.equal(clockLE({ d1: 1 }, { d1: 1, d2: 3 }), true);
  assert.equal(clockLE({ d1: 2 }, { d1: 1 }), false);
});

test('buildInheritanceClosure: direct, transitive and cyclic tables', () => {
  const closure = buildInheritanceClosure({
    analytics: ['crash', 'usage'],
    crash: ['crashV2'],
  });
  assert.deepEqual(closure.get('analytics'), ['crash', 'crashV2', 'usage']);
  assert.deepEqual(closure.get('crash'), ['crashV2']);
  assert.deepEqual(closure.get('usage'), []);

  const cyclic = buildInheritanceClosure({ a: ['b'], b: ['a'] });
  assert.deepEqual(cyclic.get('a'), ['b']);
  assert.deepEqual(cyclic.get('b'), ['a']);
});

// ---------------------------------------------------------------------------
// Explicit opt-in: nothing is collected without an allow
// ---------------------------------------------------------------------------

test('default state: collection disabled with an empty basis', () => {
  const m = new PreferenceMerger();
  const state = m.getState(ACC, P);
  assert.equal(state.enabled, false);
  assert.equal(state.winner, null);
  assert.deepEqual(state.basis, []);
  assert.deepEqual(m.listPurposes(ACC), []);
  assert.equal(state.suspendedCount, 0);
});

test('a deny alone never enables collection', () => {
  const m = new PreferenceMerger();
  m.ingest(ev('phone', 1, 'deny'));
  const state = m.getState(ACC, P);
  assert.equal(state.enabled, false);
  assert.deepEqual(state.denies, [key('phone', 1)]);
  assert.deepEqual(state.allows, []);
});

test('an explicit allow enables collection and names its basis', () => {
  const m = new PreferenceMerger();
  m.ingest(ev('phone', 1, 'allow'));
  const state = m.getState(ACC, P);
  assert.equal(state.enabled, true);
  assert.equal(state.winner, key('phone', 1));
  assert.deepEqual(state.basis, [key('phone', 1)]);
});

// ---------------------------------------------------------------------------
// Causal ordering: suspend until referenced predecessors arrive
// ---------------------------------------------------------------------------

test('event referencing an unseen predecessor is suspended, then released', () => {
  const m = new PreferenceMerger();

  // phone#3 says it has seen tablet#2, which has not arrived.
  const later = ev('phone', 3, 'allow', P, { phone: 2, tablet: 2 });
  let r = m.ingest(later);
  assert.equal(r.status, 'suspended');
  assert.deepEqual(m.getSuspended(ACC).map((s) => s.device + '#' + s.seq), ['phone#3']);
  // Nothing has been delivered yet, so every referenced seq is missing,
  // including the event's own device history.
  assert.deepEqual(m.getSuspended(ACC)[0].missing, [
    'phone#1',
    'phone#2',
    'tablet#1',
    'tablet#2',
  ]);
  // Suspended events do not influence any switch.
  assert.equal(m.getState(ACC, P).enabled, false);

  // Fill the gap out of order.
  r = m.ingest(ev('tablet', 2, 'deny', P, { tablet: 1 }));
  assert.equal(r.status, 'suspended'); // tablet#1 still missing
  m.ingest(ev('tablet', 1, 'deny', P, {}));
  // The tablet chain is complete, but phone#3 still waits for phone#1/#2.
  assert.deepEqual(
    m.getSuspended(ACC).map((s) => s.device + '#' + s.seq),
    ['phone#3'],
  );
  assert.deepEqual(m.getSuspended(ACC)[0].missing, ['phone#1', 'phone#2']);

  // phone#1/#2 were never sent, but phone#3 references its own device at 2:
  // it must wait for those as well.  phone#2 only knows tablet#1, so the
  // later tablet#2 deny is covered by phone#3 alone.
  m.ingest(ev('phone', 1, 'allow', P, {}));
  assert.equal(m.getSuspended(ACC).length, 1);
  m.ingest(ev('phone', 2, 'allow', P, { phone: 1, tablet: 1 }));
  assert.equal(m.getSuspended(ACC).length, 0);

  const state = m.getState(ACC, P);
  assert.equal(state.enabled, true);
  assert.equal(state.winner, key('phone', 3));
  // The allow covers both tablet denies (they are in its causal past).
  assert.deepEqual(state.denies, [key('tablet', 1), key('tablet', 2)]);
});

test('a permanently missing predecessor keeps the event suspended forever', () => {
  const m = new PreferenceMerger();
  m.ingest(ev('phone', 1, 'allow', P, { ghost: 1 }));
  assert.equal(m.getSuspended(ACC).length, 1);
  assert.deepEqual(m.getSuspended(ACC)[0].missing, ['ghost#1']);
  // Unrelated traffic must not release it.
  m.ingest(ev('tablet', 1, 'allow', 'other-purpose', {}));
  assert.equal(m.getSuspended(ACC).length, 1);
  assert.equal(m.getState(ACC, P).enabled, false);
});

test('chain of suspended events is pumped in one ingest call', () => {
  const m = new PreferenceMerger();
  const a1 = ev('a', 1, 'allow', P, {});
  const a2 = ev('a', 2, 'allow', P, { a: 1 });
  const a3 = ev('a', 3, 'allow', P, { a: 2 });
  // Submit newest first: a3 suspends, then a2 suspends, then a1 frees all.
  assert.equal(m.ingest(a3).status, 'suspended');
  assert.equal(m.ingest(a2).status, 'suspended');
  assert.equal(m.ingest(a1).status, 'delivered');
  assert.equal(m.getSuspended(ACC).length, 0);
  assert.equal(m.getState(ACC, P).enabled, true);
});

// ---------------------------------------------------------------------------
// Causally parallel allow and deny -> deny
// ---------------------------------------------------------------------------

test('parallel allow and deny resolve to deny', () => {
  const m = new PreferenceMerger();
  // Two devices, neither has seen the other: concurrent decisions.
  m.ingest(ev('phone', 1, 'allow', P, {}));
  m.ingest(ev('tablet', 1, 'deny', P, {}));
  const state = m.getState(ACC, P);
  assert.equal(state.enabled, false);
  assert.equal(state.winner, null);
  assert.deepEqual(state.basis, [key('phone', 1), key('tablet', 1)]);
});

test('effectiveClock folds the event own tick into the observed vector', () => {
  const e = ev('phone', 3, 'allow', P, { phone: 2, tablet: 1 });
  assert.deepEqual(effectiveClock(e), { phone: 3, tablet: 1 });
  // Two empty-history events on different devices stay concurrent.
  const a = effectiveClock(ev('phone', 1, 'allow'));
  const b = effectiveClock(ev('tablet', 1, 'deny'));
  assert.equal(compareClocks(a, b), 0);
  assert.equal(clockLE(a, b), false);
});

test('new consent must cover every still-effective deny it already knows', () => {
  const m = new PreferenceMerger();
  // Two denies the phone has both observed before issuing its new allow.
  m.ingest(ev('tablet', 1, 'deny', P, {}));
  m.ingest(ev('watch', 1, 'deny', P, {}));
  m.ingest(ev('phone', 1, 'allow', P, { tablet: 1, watch: 1 }));
  const state = m.getState(ACC, P);
  assert.equal(state.enabled, true);
  assert.equal(state.winner, key('phone', 1));
  assert.deepEqual(state.denies, [key('tablet', 1), key('watch', 1)]);

  // A later deny unknown to that allow immediately disables again.
  m.ingest(ev('tablet', 2, 'deny', P, { tablet: 1, watch: 1 }));
  assert.equal(m.getState(ACC, P).enabled, false);
});

test('allow that knows a deny but does not dominate it stays disabled', () => {
  const m = new PreferenceMerger();
  m.ingest(ev('tablet', 1, 'deny', P, {}));
  m.ingest(ev('tablet', 2, 'allow', P, { tablet: 1 }));
  // Meanwhile a parallel deny appears on the phone, unknown to the allow.
  m.ingest(ev('phone', 1, 'deny', P, {}));
  const state = m.getState(ACC, P);
  assert.equal(state.enabled, false);
  assert.deepEqual(state.denies, [key('phone', 1), key('tablet', 1)]);
});

test('a fresh allow covering every effective deny re-enables collection', () => {
  const m = new PreferenceMerger();
  m.ingest(ev('phone', 1, 'allow', P, {}));
  m.ingest(ev('tablet', 1, 'deny', P, {})); // parallel -> off
  assert.equal(m.getState(ACC, P).enabled, false);

  // Phone syncs the tablet deny and issues a new allow that dominates it.
  m.ingest(ev('phone', 2, 'allow', P, { phone: 1, tablet: 1 }));
  const state = m.getState(ACC, P);
  assert.equal(state.enabled, true);
  assert.equal(state.winner, key('phone', 2));
  // The stale phone#1 allow remains part of the recorded basis.
  assert.deepEqual(state.basis, [
    key('phone', 1),
    key('phone', 2),
    key('tablet', 1),
  ]);
});

test('newer parallel deny after an enabling allow switches collection back off', () => {
  const m = new PreferenceMerger();
  m.ingest(ev('phone', 1, 'allow', P, {}));
  assert.equal(m.getState(ACC, P).enabled, true);
  // Offline tablet later denies without seeing the allow.
  m.ingest(ev('tablet', 1, 'deny', P, {}));
  assert.equal(m.getState(ACC, P).enabled, false);
  // A synced allow dominates the deny and turns it on again.
  m.ingest(ev('phone', 2, 'allow', P, { phone: 1, tablet: 1 }));
  assert.equal(m.getState(ACC, P).enabled, true);
});

test('winner tie is broken deterministically, never by insertion order', () => {
  // Two allows both dominate the single deny; phone#2 sorts before tablet#2.
  const build = () => {
    const m = new PreferenceMerger();
    m.ingest(ev('watch', 1, 'deny', P, {}));
    return m;
  };
  // Both devices need seq #1 events for the #2 events to be deliverable.
  const m1 = build();
  m1.ingest(ev('phone', 1, 'allow', P, {}));
  m1.ingest(ev('tablet', 1, 'allow', P, {}));
  m1.ingest(ev('phone', 2, 'allow', P, { phone: 1, watch: 1 }));
  m1.ingest(ev('tablet', 2, 'allow', P, { tablet: 1, watch: 1 }));
  const m2 = build();
  m2.ingest(ev('tablet', 1, 'allow', P, {}));
  m2.ingest(ev('phone', 1, 'allow', P, {}));
  m2.ingest(ev('tablet', 2, 'allow', P, { tablet: 1, watch: 1 }));
  m2.ingest(ev('phone', 2, 'allow', P, { phone: 1, watch: 1 }));
  assert.equal(m1.getState(ACC, P).winner, key('phone', 2));
  assert.equal(m2.getState(ACC, P).winner, key('phone', 2));
});

// ---------------------------------------------------------------------------
// Purpose split on product upgrade
// ---------------------------------------------------------------------------

test('upgrade split: old allows do not extend, old denies inherit', () => {
  const inheritance = { telemetry: ['crash', 'usage'] };
  const m = new PreferenceMerger({ inheritance });

  m.ingest(ev('phone', 1, 'allow', 'telemetry', {}));
  m.ingest(ev('tablet', 1, 'deny', 'telemetry', {}));

  // Old purpose: parallel allow/deny -> off.
  assert.equal(m.getState(ACC, 'telemetry').enabled, false);

  // New purposes inherit only the deny; the old allow cannot enable them.
  for (const purpose of ['crash', 'usage']) {
    const state = m.getState(ACC, purpose);
    assert.equal(state.enabled, false);
    assert.deepEqual(state.allows, []);
    assert.deepEqual(state.inheritedDenies, [
      { id: key('tablet', 1), fromPurpose: 'telemetry' },
    ]);
  }

  // A purpose-specific allow that dominates the inherited deny enables it,
  // and only that purpose.
  m.ingest(ev('phone', 2, 'allow', 'crash', { phone: 1, tablet: 1 }));
  assert.equal(m.getState(ACC, 'crash').enabled, true);
  assert.equal(m.getState(ACC, 'usage').enabled, false);
  assert.equal(m.getState(ACC, 'telemetry').enabled, false);
});

test('inherited deny cannot be covered by an allow that never saw it', () => {
  const inheritance = { telemetry: ['crash'] };
  const m = new PreferenceMerger({ inheritance });
  m.ingest(ev('phone', 1, 'allow', 'crash', {}));
  // Old deny arrives later, causally parallel to the crash allow.
  m.ingest(ev('tablet', 1, 'deny', 'telemetry', {}));
  const state = m.getState(ACC, 'crash');
  assert.equal(state.enabled, false);
  assert.equal(state.inheritedDenies[0].fromPurpose, 'telemetry');

  m.ingest(ev('phone', 2, 'allow', 'crash', { phone: 1, tablet: 1 }));
  assert.equal(m.getState(ACC, 'crash').enabled, true);
});

test('transitive inheritance through multi-hop split table', () => {
  const inheritance = { telemetry: ['crash'], crash: ['crashV2'] };
  const m = new PreferenceMerger({ inheritance });
  m.ingest(ev('phone', 1, 'deny', 'telemetry', {}));
  const state = m.getState(ACC, 'crashV2');
  assert.equal(state.enabled, false);
  assert.deepEqual(state.inheritedDenies, [
    { id: key('phone', 1), fromPurpose: 'telemetry' },
  ]);
});

test('denies from unrelated purposes never leak across', () => {
  const m = new PreferenceMerger({ inheritance: { analytics: ['crash'] } });
  m.ingest(ev('phone', 1, 'deny', 'marketing', {}));
  m.ingest(ev('phone', 2, 'allow', 'crash', {}));
  const state = m.getState(ACC, 'crash');
  assert.equal(state.enabled, true);
  assert.deepEqual(state.inheritedDenies, []);
});

// ---------------------------------------------------------------------------
// Account isolation
// ---------------------------------------------------------------------------

test('accounts are fully isolated, including suspension tracking', () => {
  const m = new PreferenceMerger();
  m.ingest(ev('phone', 1, 'allow', P, {}, 'acct-a'));
  m.ingest(ev('phone', 1, 'deny', P, {}, 'acct-b'));
  assert.equal(m.getState('acct-a', P).enabled, true);
  assert.equal(m.getState('acct-b', P).enabled, false);

  // Same device ids in different accounts do not satisfy each other's clocks.
  m.ingest(ev('tablet', 2, 'allow', P, { tablet: 1 }, 'acct-a'));
  assert.equal(m.getSuspended('acct-a').length, 1);
  assert.equal(m.getSuspended('acct-b').length, 0);
});

// ---------------------------------------------------------------------------
// Duplicates, conflicts and validation
// ---------------------------------------------------------------------------

test('duplicate delivery is idempotent and reported as duplicate', () => {
  const m = new PreferenceMerger();
  const original = ev('phone', 1, 'allow', P, {});
  assert.equal(m.ingest(original).status, 'delivered');
  assert.equal(m.ingest({ ...original, seen: { ...original.seen } }).status, 'duplicate');
  const state = m.getState(ACC, P);
  assert.deepEqual(state.basis, [key('phone', 1)]);
});

test('re-submitting a suspended event stays suspended until the gap closes', () => {
  const m = new PreferenceMerger();
  const waiting = ev('phone', 2, 'allow', P, { phone: 1 });
  assert.equal(m.ingest(waiting).status, 'suspended');
  assert.equal(m.ingest({ ...waiting, seen: { ...waiting.seen } }).status, 'suspended');
  assert.equal(m.getSuspended(ACC).length, 1);
  m.ingest(ev('phone', 1, 'deny', P, {}));
  assert.equal(m.getSuspended(ACC).length, 0);
});

test('same (account, device, seq) with different content is rejected', () => {
  const m = new PreferenceMerger();
  m.ingest(ev('phone', 1, 'allow', P, {}));
  assert.throws(
    () => m.ingest(ev('phone', 1, 'deny', P, {})),
    /conflicting event/,
  );
  assert.throws(
    () => m.ingest(ev('phone', 1, 'allow', P, { tablet: 1 })),
    /conflicting event/,
  );
});

test('malformed events are rejected with TypeError', () => {
  const m = new PreferenceMerger();
  const bad = [
    null,
    'nope',
    [],
    { account: '', purpose: P, decision: 'allow', device: 'd', seq: 1, seen: {} },
    { account: ACC, purpose: P, decision: 'maybe', device: 'd', seq: 1, seen: {} },
    { account: ACC, purpose: P, decision: 'allow', device: 'd', seq: 0, seen: {} },
    { account: ACC, purpose: P, decision: 'allow', device: 'd', seq: 1.5, seen: {} },
    { account: ACC, purpose: P, decision: 'allow', device: 'd', seq: 1, seen: { d: 2 } },
    { account: ACC, purpose: P, decision: 'allow', device: 'd', seq: 1, seen: { d: 0 } },
    { account: ACC, purpose: P, decision: 'allow', device: 'd', seq: 1, seen: { '': 1 } },
  ];
  for (const item of bad) {
    assert.throws(() => m.ingest(item), TypeError);
  }
  assert.throws(() => new PreferenceMerger({ inheritance: { a: 'nope' } }), TypeError);
});

// ---------------------------------------------------------------------------
// Batch summary and snapshots
// ---------------------------------------------------------------------------

test('ingestBatch returns an accurate summary', () => {
  const m = new PreferenceMerger();
  const summary = m.ingestBatch([
    ev('phone', 1, 'allow', P, {}),
    ev('phone', 1, 'allow', P, {}), // duplicate
    ev('tablet', 2, 'allow', P, { tablet: 1 }), // suspends
  ]);
  assert.deepEqual(summary, { delivered: 1, suspended: 1, duplicate: 1 });
  m.ingest(ev('tablet', 1, 'deny', P, {}));
  assert.equal(m.getSuspended(ACC).length, 0);
});

test('snapshot round-trip preserves delivered and suspended state', () => {
  const m = new PreferenceMerger({ inheritance: { telemetry: ['crash'] } });
  m.ingestBatch([
    ev('phone', 1, 'allow', P, {}),
    ev('tablet', 1, 'deny', P, {}),
    ev('watch', 3, 'allow', P, { watch: 2 }), // suspended
  ]);
  const snapshot = m.toJSON();
  const restored = PreferenceMerger.fromJSON(snapshot);

  assert.deepEqual(restored.getState(ACC, P), m.getState(ACC, P));
  assert.deepEqual(restored.getState(ACC, 'crash'), m.getState(ACC, 'crash'));
  assert.deepEqual(restored.getSuspended(ACC), m.getSuspended(ACC));

  // Restored instance keeps functioning and releases the event on arrival.
  restored.ingest(ev('watch', 1, 'allow', P, {}));
  restored.ingest(ev('watch', 2, 'allow', P, { watch: 1 }));
  assert.equal(restored.getSuspended(ACC).length, 0);
  assert.throws(() => PreferenceMerger.fromJSON({ version: 99 }), TypeError);
});

test('eventKey helper format', () => {
  assert.equal(eventKey(ev('d', 7, 'allow')), `${ACC}\u0000d\u00007`);
});

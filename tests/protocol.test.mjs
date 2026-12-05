import { test, describe } from 'node:test';
import assert from 'node:assert/strict';
import {
  MuteAggregator,
  computeGatewayReceipt,
  REASONS,
  MEMBER_STATE,
  GEN_STATUS,
} from '../src/protocol.js';

const auth = (ev) => ({ auth: true, ...ev });
const join = (gatewayId, at) => auth({ type: 'JOIN', gatewayId, at });
const remove = (gatewayId, at) => auth({ type: 'REMOVE', gatewayId, at });
const lost = (gatewayId, at) => auth({ type: 'LOST', gatewayId, at });
const mute = (at) => auth({ type: 'MUTE', at });
const resume = (at) => auth({ type: 'RESUME', at });
const receipt = (gatewayId, gen, at, intervals) =>
  auth({ type: 'MUTE_RECEIPT', gatewayId, gen, at, receipt: { intervals } });
const ack = (gatewayId, gen, at) => auth({ type: 'MUTE_ACK', gatewayId, gen, at });

const ok = (res) => {
  assert.equal(res.accepted, true, `expected accepted, got ${JSON.stringify(res)}`);
  return res;
};
const denied = (res, reason) => {
  assert.equal(res.accepted, false);
  assert.equal(res.reason, reason);
};

describe('computeGatewayReceipt: receiver side discard + report', () => {
  test('revocable frames are discarded, irrevocable queue is the last playable range', () => {
    const r = computeGatewayReceipt({
      gatewayId: 'gw-a',
      muteAt: 100,
      now: 103,
      received: [{ lo: 0, hi: 102 }],
      queued: [{ lo: 0, hi: 95 }],
    });
    assert.deepEqual(r.dropped, [{ lo: 95, hi: 102 }]);
    assert.deepEqual(r.intervals, [{ lo: 0, hi: 95 }]);
    assert.equal(r.lastPlayable, 95);
    assert.equal(r.quietFrom, 95);
  });

  test('empty irrevocable queue means the speaker is quiet from the mute frame', () => {
    const r = computeGatewayReceipt({
      gatewayId: 'gw-b',
      muteAt: 50,
      now: 51,
      received: [{ lo: 0, hi: 50 }],
      queued: [],
    });
    assert.deepEqual(r.dropped, [{ lo: 0, hi: 50 }]);
    assert.deepEqual(r.intervals, []);
    assert.equal(r.lastPlayable, null);
    assert.equal(r.quietFrom, 50);
  });

  test('open-ended irrevocable queue yields an unknown quiet point', () => {
    const r = computeGatewayReceipt({
      gatewayId: 'gw-c',
      muteAt: 10,
      now: 12,
      received: [{ lo: 0, hi: null }],
      queued: [{ lo: 0, hi: null }],
    });
    assert.deepEqual(r.dropped, []);
    assert.equal(r.lastPlayable, null);
    assert.equal(r.quietFrom, null);
  });

  test('queued frames must be a subset of received frames', () => {
    assert.throws(
      () =>
        computeGatewayReceipt({
          gatewayId: 'gw-d',
          muteAt: 10,
          now: 11,
          received: [{ lo: 0, hi: 5 }],
          queued: [{ lo: 3, hi: 9 }],
        }),
      (e) => e.code === REASONS.QUEUED_NOT_SUBSET,
    );
  });

  test('receipt cannot be computed before the mute frame', () => {
    assert.throws(
      () =>
        computeGatewayReceipt({
          gatewayId: 'gw-e',
          muteAt: 100,
          now: 90,
          received: [],
          queued: [],
        }),
      (e) => e.code === REASONS.BAD_ORDER,
    );
  });
});

describe('freeze: member set is fixed at mute time', () => {
  test('only members active at the mute frame enter the frozen roster', () => {
    const agg = new MuteAggregator();
    ok(agg.ingest(join('early', 1)));
    ok(agg.ingest(join('gone', 2)));
    ok(agg.ingest(remove('gone', 5)));
    const m = ok(agg.ingest(mute(10)));
    assert.deepEqual(m.frozen, ['early']);
    assert.equal(m.gen, 1);
  });

  test('a gateway joining after freeze starts in muted state and is not in the roster', () => {
    const agg = new MuteAggregator();
    ok(agg.ingest(join('a', 1)));
    ok(agg.ingest(mute(10)));
    ok(agg.ingest(join('late', 12)));
    const s = agg.getActiveSummary();
    assert.deepEqual(s.frozenRoster, ['a']);
    assert.equal(s.postJoin.length, 1);
    assert.equal(s.postJoin[0].gatewayId, 'late');
    assert.equal(s.postJoin[0].state, MEMBER_STATE.MUTED_ON_JOIN);

    // A normal receipt from a post-join gateway is not part of this generation.
    denied(agg.ingest(receipt('late', 1, 13, [{ lo: 0, hi: 3 }])), REASONS.NOT_FROZEN_MEMBER);
    // It acknowledges the inherited mute instead.
    const a = ok(agg.ingest(ack('late', 1, 14)));
    assert.equal(a.gen, 1);
    assert.equal(agg.getActiveSummary().postJoin[0].acked, true);
    denied(agg.ingest(ack('late', 1, 15)), REASONS.DUPLICATE_ACK);
  });

  test('a post-join gateway participates in the next generation after resume', () => {
    const agg = new MuteAggregator();
    ok(agg.ingest(join('a', 1)));
    ok(agg.ingest(mute(10)));
    ok(agg.ingest(join('late', 12)));
    ok(agg.ingest(ack('late', 1, 13)));
    ok(agg.ingest(resume(20)));
    const m2 = ok(agg.ingest(mute(30)));
    assert.deepEqual(m2.frozen.sort(), ['a', 'late']);
  });
});

describe('aggregation: proven quiet point', () => {
  test('all receipts in => group quiet point is the maximum last-playable frame', () => {
    const agg = new MuteAggregator();
    ok(agg.ingest(join('a', 1)));
    ok(agg.ingest(join('b', 2)));
    ok(agg.ingest(mute(100)));
    ok(agg.ingest(receipt('a', 1, 101, [{ lo: 0, hi: 120 }])));
    // mid-flight partial state is still unconfirmed
    let s = agg.getActiveSummary();
    assert.equal(s.allConfirmed, false);
    assert.deepEqual(s.unknownMembers, ['b']);
    assert.equal(s.quietFrom, null);
    assert.deepEqual(s.confirmedQuiet, []);
    assert.equal(s.lastPlayable, null); // unknown member keeps the tail open

    ok(agg.ingest(receipt('b', 1, 102, [{ lo: 0, hi: 150 }, { lo: 160, hi: 170 }])));
    s = agg.getActiveSummary();
    assert.equal(s.allConfirmed, true);
    assert.deepEqual(s.possiblyAudible, [
      { lo: 100, hi: 150 },
      { lo: 160, hi: 170 },
    ]);
    assert.equal(s.lastPlayable, 170);
    assert.equal(s.quietFrom, 170);
    assert.deepEqual(s.confirmedQuiet, [{ lo: 170, hi: null }]);
    assert.equal(s.members[0].state, MEMBER_STATE.CONFIRMED);
  });

  test('all-empty queues => quiet from the mute frame itself', () => {
    const agg = new MuteAggregator();
    ok(agg.ingest(join('a', 1)));
    ok(agg.ingest(join('b', 2)));
    ok(agg.ingest(mute(40)));
    ok(agg.ingest(receipt('a', 1, 41, [])));
    ok(agg.ingest(receipt('b', 1, 42, [])));
    const s = agg.getActiveSummary();
    assert.equal(s.quietFrom, 40);
    assert.deepEqual(s.possiblyAudible, []);
    assert.deepEqual(s.confirmedQuiet, [{ lo: 40, hi: null }]);
  });

  test('partial receipts retain an unknown open tail', () => {
    const agg = new MuteAggregator();
    ok(agg.ingest(join('a', 1)));
    ok(agg.ingest(join('b', 2)));
    ok(agg.ingest(mute(10)));
    ok(agg.ingest(receipt('a', 1, 11, [{ lo: 0, hi: 30 }])));
    const s = agg.getActiveSummary();
    assert.deepEqual(s.possiblyAudible, [{ lo: 10, hi: 30 }]);
    assert.equal(s.quietFrom, null);
    assert.equal(s.lastPlayable, null);
    assert.deepEqual(s.unknownMembers, ['b']);
  });

  test('a receipt with an open-ended queue blocks the group quiet point', () => {
    const agg = new MuteAggregator();
    ok(agg.ingest(join('a', 1)));
    ok(agg.ingest(mute(10)));
    ok(agg.ingest(receipt('a', 1, 11, [{ lo: 0, hi: null }])));
    const s = agg.getActiveSummary();
    assert.equal(s.allConfirmed, true);
    assert.equal(s.quietFrom, null);
    assert.deepEqual(s.confirmedQuiet, []);
    assert.equal(s.lastPlayable, null);
  });
});

describe('lost branches and removal are never proven quiet', () => {
  test('lost branch that later leaves stays UNKNOWN_LOST', () => {
    const agg = new MuteAggregator();
    ok(agg.ingest(join('a', 1)));
    ok(agg.ingest(join('flaky', 2)));
    ok(agg.ingest(mute(10)));
    ok(agg.ingest(lost('flaky', 12)));
    ok(agg.ingest(remove('flaky', 20)));
    ok(agg.ingest(receipt('a', 1, 21, [{ lo: 0, hi: 15 }])));
    const s = agg.getActiveSummary();
    assert.equal(s.allConfirmed, false);
    assert.deepEqual(s.unknownMembers, ['flaky']);
    const flaky = s.members.find((m) => m.gatewayId === 'flaky');
    assert.equal(flaky.state, MEMBER_STATE.UNKNOWN_LOST);
    assert.equal(flaky.leftAfter, true);
    assert.equal(s.quietFrom, null);
  });

  test('a clean removal without receipt is UNKNOWN_LEFT and still unconfirmed', () => {
    const agg = new MuteAggregator();
    ok(agg.ingest(join('a', 1)));
    ok(agg.ingest(join('b', 2)));
    ok(agg.ingest(mute(10)));
    ok(agg.ingest(remove('b', 14)));
    ok(agg.ingest(receipt('a', 1, 15, [{ lo: 0, hi: 12 }])));
    const s = agg.getActiveSummary();
    assert.equal(s.members.find((m) => m.gatewayId === 'b').state, MEMBER_STATE.UNKNOWN_LEFT);
    assert.deepEqual(s.unknownMembers, ['b']);
  });

  test('a receipt that arrives before loss confirms the member', () => {
    const agg = new MuteAggregator();
    ok(agg.ingest(join('a', 1)));
    ok(agg.ingest(mute(10)));
    ok(agg.ingest(receipt('a', 1, 11, [{ lo: 0, hi: 18 }])));
    ok(agg.ingest(lost('a', 30)));
    const s = agg.getActiveSummary();
    assert.equal(s.allConfirmed, true);
    assert.equal(s.quietFrom, 18);
    assert.equal(s.members[0].state, MEMBER_STATE.CONFIRMED);
  });

  test('a branch already lost at freeze time is frozen as unprovable', () => {
    const agg = new MuteAggregator();
    ok(agg.ingest(join('a', 1)));
    ok(agg.ingest(lost('a', 5)));
    ok(agg.ingest(mute(10)));
    const s = agg.getActiveSummary();
    assert.equal(s.members[0].state, MEMBER_STATE.UNKNOWN_LOST);
    assert.equal(s.members[0].lostAtFreeze, true);
    assert.equal(s.allConfirmed, false);
  });
});

describe('generations: resume creates an independent generation', () => {
  test('an old-generation retransmission cannot lift the current mute', () => {
    const agg = new MuteAggregator();
    ok(agg.ingest(join('a', 1)));
    ok(agg.ingest(join('b', 2)));
    ok(agg.ingest(mute(10)));
    ok(agg.ingest(receipt('a', 1, 11, [{ lo: 0, hi: 12 }])));
    // gen 1 never gets b's receipt, then speech resumes
    ok(agg.ingest(resume(20)));
    const g1 = agg.summarizeGen(1);
    assert.equal(g1.status, GEN_STATUS.RESUMED);
    assert.equal(g1.allConfirmed, false);

    // a new mute creates an independent generation
    const m2 = ok(agg.ingest(mute(30)));
    assert.equal(m2.gen, 2);
    assert.deepEqual(agg.getActiveSummary().frozenRoster.sort(), ['a', 'b']);

    // stale receipt for gen 1 is accepted as a late historical record
    // but must not alter generation 2
    const late = ok(agg.ingest(receipt('b', 1, 31, [{ lo: 0, hi: 15 }])));
    assert.equal(late.late, true);
    assert.equal(agg.summarizeGen(1).allConfirmed, true);
    assert.equal(agg.summarizeGen(1).quietFrom, 15);

    const g2 = agg.summarizeGen(2);
    assert.equal(g2.allConfirmed, false);
    assert.deepEqual(g2.unknownMembers.sort(), ['a', 'b']);
    assert.equal(g2.quietFrom, null);

    // gen 2 still needs its own receipts
    ok(agg.ingest(receipt('a', 2, 32, [{ lo: 20, hi: 40 }])));
    ok(agg.ingest(receipt('b', 2, 33, [{ lo: 20, hi: 35 }])));
    const done = agg.summarizeGen(2);
    assert.equal(done.allConfirmed, true);
    assert.equal(done.quietFrom, 40);
    assert.deepEqual(done.possiblyAudible, [{ lo: 30, hi: 40 }]);
  });

  test('unknown generation and non-member receipts are rejected', () => {
    const agg = new MuteAggregator();
    ok(agg.ingest(join('a', 1)));
    ok(agg.ingest(mute(10)));
    denied(agg.ingest(receipt('a', 99, 11, [])), REASONS.UNKNOWN_GENERATION);
    denied(agg.ingest(receipt('ghost', 1, 11, [])), REASONS.NOT_FROZEN_MEMBER);
    denied(agg.ingest(ack('a', 1, 11)), REASONS.NOT_POST_JOIN_MEMBER);
  });

  test('duplicate receipts in the same generation are rejected', () => {
    const agg = new MuteAggregator();
    ok(agg.ingest(join('a', 1)));
    ok(agg.ingest(mute(10)));
    ok(agg.ingest(receipt('a', 1, 11, [{ lo: 0, hi: 12 }])));
    denied(agg.ingest(receipt('a', 1, 12, [{ lo: 0, hi: 99 }])), REASONS.DUPLICATE_RECEIPT);
    assert.equal(agg.getActiveSummary().members[0].receipt.lastPlayable, 12);
  });
});

describe('boundary conditions', () => {
  test('mute with an empty roster is vacuously quiet from the mute frame', () => {
    const agg = new MuteAggregator();
    const m = ok(agg.ingest(mute(77)));
    assert.deepEqual(m.frozen, []);
    const s = agg.getActiveSummary();
    assert.equal(s.allConfirmed, true);
    assert.equal(s.quietFrom, 77);
    assert.deepEqual(s.confirmedQuiet, [{ lo: 77, hi: null }]);
    assert.deepEqual(s.possiblyAudible, []);
    // a later join still starts muted against this generation
    ok(agg.ingest(join('newbie', 80)));
    assert.equal(agg.getActiveSummary().postJoin[0].state, MEMBER_STATE.MUTED_ON_JOIN);
  });

  test('receipts covering only pre-mute frames prove quiet from the mute frame', () => {
    const agg = new MuteAggregator();
    ok(agg.ingest(join('a', 1)));
    ok(agg.ingest(mute(100)));
    ok(agg.ingest(receipt('a', 1, 101, [{ lo: 0, hi: 50 }])));
    const s = agg.getActiveSummary();
    assert.deepEqual(s.possiblyAudible, []);
    assert.equal(s.quietFrom, 100);
    assert.deepEqual(s.confirmedQuiet, [{ lo: 100, hi: null }]);
  });

  test('frame at the mute boundary is classified by half-open semantics', () => {
    // queued [0,100) with muteAt=100: frame 100 was never queued -> quiet at 100
    const r = computeGatewayReceipt({
      gatewayId: 'gw',
      muteAt: 100,
      now: 100,
      received: [{ lo: 0, hi: 100 }],
      queued: [{ lo: 0, hi: 100 }],
    });
    assert.equal(r.lastPlayable, 100);
    assert.equal(r.quietFrom, 100);
    assert.deepEqual(r.dropped, []);
  });
});

describe('event validation and lifecycle ordering', () => {
  test('unauthenticated events are rejected', () => {
    const agg = new MuteAggregator();
    denied(agg.ingest({ type: 'JOIN', gatewayId: 'a', at: 1 }), REASONS.UNAUTHENTICATED);
    denied(agg.ingest({ auth: false, type: 'MUTE', at: 2 }), REASONS.UNAUTHENTICATED);
  });

  test('mute/resume/join/remove/lost ordering rules', () => {
    const agg = new MuteAggregator();
    denied(agg.ingest(resume(1)), REASONS.NO_ACTIVE_MUTE);
    ok(agg.ingest(join('a', 1)));
    denied(agg.ingest(join('a', 2)), REASONS.ALREADY_MEMBER);
    ok(agg.ingest(mute(3)));
    denied(agg.ingest(mute(4)), REASONS.MUTE_ALREADY_ACTIVE);
    denied(agg.ingest(remove('ghost', 5)), REASONS.NOT_MEMBER);
    denied(agg.ingest(lost('ghost', 6)), REASONS.NOT_MEMBER);
    ok(agg.ingest(resume(7)));
    denied(agg.ingest(resume(8)), REASONS.NO_ACTIVE_MUTE);
  });

  test('bad frame numbers and unknown event types are rejected, not thrown', () => {
    const agg = new MuteAggregator();
    denied(agg.ingest(auth({ type: 'JOIN', gatewayId: 'a', at: -1 })), REASONS.BAD_EVENT);
    denied(agg.ingest(auth({ type: 'JOIN', gatewayId: 'a', at: '1' })), REASONS.BAD_EVENT);
    denied(agg.ingest(auth({ type: 'WAT', at: 1 })), REASONS.UNKNOWN_EVENT);
    denied(agg.ingest(auth({ type: 'JOIN', at: 1 })), REASONS.BAD_EVENT);
  });

  test('malformed receipt payloads are rejected', () => {
    const agg = new MuteAggregator();
    ok(agg.ingest(join('a', 1)));
    ok(agg.ingest(mute(10)));
    denied(
      agg.ingest(auth({ type: 'MUTE_RECEIPT', gatewayId: 'a', gen: 1, at: 11, receipt: {} })),
      REASONS.BAD_EVENT,
    );
    denied(
      agg.ingest(auth({
        type: 'MUTE_RECEIPT',
        gatewayId: 'a',
        gen: 1,
        at: 11,
        receipt: { intervals: [{ lo: 0, hi: -1 }] },
      })),
      REASONS.BAD_EVENT,
    );
  });

  test('inconsistent self-reported lastPlayable is rejected', () => {
    const agg = new MuteAggregator();
    ok(agg.ingest(join('a', 1)));
    ok(agg.ingest(mute(10)));
    denied(
      agg.ingest(auth({
        type: 'MUTE_RECEIPT',
        gatewayId: 'a',
        gen: 1,
        at: 11,
        receipt: { intervals: [{ lo: 0, hi: 20 }], lastPlayable: 99 },
      })),
      REASONS.RECEIPT_INCONSISTENT,
    );
  });
});

describe('end-to-end confidential group call scenario', () => {
  test('freeze, partial receipts, loss, post-join muted gateways, and generations interleave', () => {
    const agg = new MuteAggregator();
    const results = agg.ingestAll([
      join('hq', 1),
      join('site-1', 2),
      join('site-2', 3),
      join('mobile', 4),
      remove('mobile', 8),       // left before the mute -> not frozen
      mute(100),                 // generation 1 freezes hq, site-1, site-2
      receipt('hq', 1, 101, [{ lo: 0, hi: 130 }]),
      lost('site-2', 105),
      remove('site-2', 108),     // leaving cannot turn an unknown loss into quiet
      join('rookie', 110),       // joins into an active mute -> starts muted
      ack('rookie', 1, 111),
      receipt('site-1', 1, 112, [{ lo: 0, hi: 125 }]),
      resume(120),
      // late retransmission for the old generation
      receipt('site-2', 1, 121, [{ lo: 0, hi: 128 }]),
      mute(200),                 // generation 2
      receipt('hq', 2, 201, []),
      receipt('site-1', 2, 202, [{ lo: 150, hi: 210 }]),
      receipt('rookie', 2, 203, [{ lo: 150, hi: 205 }]),
    ]);
    assert.ok(results.every((r) => r.accepted), JSON.stringify(results));

    const g1 = agg.summarizeGen(1);
    assert.deepEqual(g1.frozenRoster.sort(), ['hq', 'site-1', 'site-2']);
    assert.equal(g1.status, GEN_STATUS.RESUMED);
    // gen 1 was only fully provable once the late loss-recovery receipt arrived
    assert.equal(g1.allConfirmed, true);
    assert.equal(g1.quietFrom, 130);
    assert.equal(g1.postJoin[0].gatewayId, 'rookie');
    assert.equal(g1.postJoin[0].acked, true);
    assert.equal(g1.postJoin[0].state, MEMBER_STATE.MUTED_ON_JOIN);

    const g2 = agg.summarizeGen(2);
    assert.equal(g2.status, GEN_STATUS.ACTIVE);
    assert.deepEqual(g2.frozenRoster.sort(), ['hq', 'rookie', 'site-1']);
    assert.equal(g2.allConfirmed, true);
    assert.equal(g2.quietFrom, 210);
    assert.deepEqual(g2.possiblyAudible, [{ lo: 200, hi: 210 }]);
    assert.deepEqual(g2.confirmedQuiet, [{ lo: 210, hi: null }]);

    const snap = agg.snapshot();
    assert.equal(snap.activeGenId, 2);
    assert.equal(snap.membership.find((m) => m.gatewayId === 'mobile').active, false);
    assert.equal(agg.isMemberAt('rookie', 105), false);
    assert.equal(agg.isMemberAt('rookie', 110), true);
  });
});

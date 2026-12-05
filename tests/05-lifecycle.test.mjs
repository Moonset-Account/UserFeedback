// tests/05-lifecycle.test.mjs
//
// Window-interleaving lifecycle cases:
//   * an identity lasts until the applicant's own withdrawal, even when
//     guarantee letters expire underneath it;
//   * after withdrawal the applicant may be re-enrolled via a fresh
//     application, while certification stays sticky;
//   * withdrawal and expiry in the same window are ordered expiry-first;
//   * numeric application ids are ordered numerically (not lexicographically);
//   * multiple events in one window are processed deterministically.

import { describe, it, assert } from './test-harness.mjs';
import { BatchAdjudicator, adjudicate } from '../src/index.mjs';

const institutions = [
  { id: 'A', domain: 'dA', level: 3, certifiedAt: 0 },
  { id: 'B', domain: 'dB', level: 2, certifiedAt: 0 },
  { id: 'X', domain: 'dX', level: 1, certifiedAt: 0 },
];

describe('identity lifetime and re-enrollment', () => {
  it('keeps the identity alive after its letters expire, then re-enrolls after withdrawal', () => {
    const result = adjudicate({
      institutions,
      letters: [
        { id: 'L1', guarantor: 'A', beneficiary: 'X', shares: 3, expiresAt: 1 },
        { id: 'L2', guarantor: 'B', beneficiary: 'X', shares: 3, expiresAt: 4 },
      ],
      applications: [
        { id: '1', applicant: 'X', shares: 2, domains: 1 },
        { id: '2', applicant: 'X', shares: 2, domains: 1 },
      ],
      events: [
        { type: 'withdraw', window: 3, applicationId: '1' },
        { type: 'withdraw', window: 4, applicationId: '2' },
      ],
    });

    const [w1, w2, w3, w4] = result.windows;

    // Window 1: identity ID-0001 issued against L1 (earliest expiry).
    assert.equal(w1.issued[0].identityId, 'ID-0001');
    assert.equal(w1.issued[0].allocations[0].letterId, 'L1');

    // Window 2: L1 expired but the identity is unaffected.
    assert.deepEqual(w2.expiredLetterIds, ['L1']);
    assert.equal(w2.identities.length, 1);
    assert.equal(w2.identities[0].identityId, 'ID-0001');
    // Application 2 cannot be adjudicated while applicant X holds an identity.
    assert.deepEqual(w2.candidateApplicationIds, []);

    // Window 3: withdrawal revokes ID-0001. L1 already expired, so those
    // shares are not restored; application 2 is adjudicated against L2.
    const withdrawal = w3.withdrawals[0];
    assert.equal(withdrawal.hadIdentity, true);
    assert.deepEqual(
      withdrawal.returned.map((r) => [r.letterId, r.restored]),
      [['L1', false]],
    );
    assert.equal(w3.issued.length, 1);
    assert.equal(w3.issued[0].identityId, 'ID-0002');
    assert.equal(w3.issued[0].applicationId, '2');
    assert.deepEqual(
      w3.issued[0].allocations.map((a) => [a.letterId, a.shares]),
      [['L2', 2]],
    );

    // Window 4: app 2 is withdrawn at the start of the window. L2 was not
    // exhausted (3 shares, 2 held), so the 2 shares are restored on the book.
    const w4withdrawal = w4.withdrawals[0];
    assert.equal(w4withdrawal.applicationId, '2');
    assert.deepEqual(
      w4withdrawal.returned.map((r) => [r.letterId, r.shares, r.restored]),
      [['L2', 2, true]],
    );
    assert.equal(w4.identities.length, 0);
    const l2 = w4.letters.find((row) => row.id === 'L2');
    assert.equal(l2.availableShares, 3);

    // Certification is sticky: X remains a certified institution throughout.
    const x = result.institutions.find((inst) => inst.id === 'X');
    assert.equal(x.certifiedAt, 0);
  });
});

describe('event ordering inside one window', () => {
  it('processes several withdrawals deterministically and restores before adjudication', () => {
    const adjudicator = new BatchAdjudicator({
      institutions,
      letters: [
        { id: 'L', guarantor: 'A', beneficiary: 'X', shares: 6, expiresAt: 5 },
      ],
      applications: [
        { id: '1', applicant: 'X', shares: 2, domains: 1 },
        { id: '2', applicant: 'X', shares: 2, domains: 1 },
        { id: '3', applicant: 'X', shares: 2, domains: 1 },
      ],
      events: [
        // Window 1 issues only app 1 (one active identity per applicant).
        // Window 2 withdraws app 1; app 2 is then issued.
        // Window 4 withdraws app 2; app 3 is then issued.
        { type: 'withdraw', window: 2, applicationId: '1' },
        { type: 'withdraw', window: 4, applicationId: '2' },
      ],
    });
    adjudicator.processWindow(1);
    const w2 = adjudicator.processWindow(2);

    assert.equal(w2.withdrawals.length, 1);
    assert.equal(w2.withdrawals[0].applicationId, '1');
    assert.equal(w2.issued[0].applicationId, '2');
    // 6 - 2 (returned then re-held) = 4 free after app 2 takes its 2.
    assert.equal(w2.letters[0].availableShares, 4);

    // Window 3 is idle; the identity from app 2 persists.
    const w3 = adjudicator.processWindow(3);
    assert.deepEqual(w3.withdrawals, []);
    assert.deepEqual(w3.issued, []);
    assert.equal(w3.identities[0].applicationId, '2');

    // Withdraw app 2 at window 4 and immediately issue app 3 in that window.
    const w4 = adjudicator.processWindow(4);
    assert.equal(w4.withdrawals[0].applicationId, '2');
    assert.equal(w4.issued[0].applicationId, '3');
    assert.equal(w4.identities[0].identityId, 'ID-0003');
  });
});

describe('application id ordering', () => {
  it('orders numeric ids numerically when selecting the queued application', () => {
    // Same applicant, four pending applications.  Only the smallest numeric
    // id enters the first batch; lexicographic ordering would have picked 10.
    const adjudicator = new BatchAdjudicator({
      institutions,
      letters: [
        { id: 'L', guarantor: 'A', beneficiary: 'X', shares: 4, expiresAt: 3 },
      ],
      applications: [
        { id: '10', applicant: 'X', shares: 2, domains: 1 },
        { id: '9', applicant: 'X', shares: 2, domains: 1 },
        { id: '8', applicant: 'X', shares: 2, domains: 1 },
        { id: '7', applicant: 'X', shares: 2, domains: 1 },
      ],
    });
    const w1 = adjudicator.processWindow(1);
    assert.deepEqual(
      w1.issued.map((identity) => identity.applicationId),
      ['7'],
    );
    assert.deepEqual(w1.candidateApplicationIds, ['7']);
    assert.deepEqual(w1.pendingApplicationIds, ['8', '9', '10']);

    // After withdrawing 7 at window 2, the next smallest id 8 is adjudicated.
    const adj2 = new BatchAdjudicator({
      institutions,
      letters: [
        { id: 'L', guarantor: 'A', beneficiary: 'X', shares: 4, expiresAt: 3 },
      ],
      applications: [
        { id: '10', applicant: 'X', shares: 2, domains: 1 },
        { id: '9', applicant: 'X', shares: 2, domains: 1 },
        { id: '8', applicant: 'X', shares: 2, domains: 1 },
        { id: '7', applicant: 'X', shares: 2, domains: 1 },
      ],
      events: [{ type: 'withdraw', window: 2, applicationId: '7' }],
    });
    adj2.processWindow(1);
    const w2 = adj2.processWindow(2);
    assert.deepEqual(
      w2.issued.map((identity) => identity.applicationId),
      ['8'],
    );
    assert.deepEqual(w2.pendingApplicationIds, ['9', '10']);
  });
});

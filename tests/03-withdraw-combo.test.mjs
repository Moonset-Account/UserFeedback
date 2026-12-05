// tests/03-withdraw-combo.test.mjs
//
// Withdrawal and batch-combination rules:
//   * withdrawal revokes the identity and returns, letter by letter, the
//     remaining integer shares of each original guarantee letter;
//   * expiry is processed before withdrawal, so returns into an already
//     expired letter stay off the books;
//   * returned shares are available for adjudication in the same window;
//   * the batch chooses the maximum number of issuable identities and breaks
//     ties by application-id order (lexicographic on the sorted id list);
//   * pending applications may also be withdrawn before ever being issued.

import { describe, it, assert } from './test-harness.mjs';
import { BatchAdjudicator } from '../src/index.mjs';

const institutions = [
  { id: 'A', domain: 'dA', certifiedAt: 0 },
  { id: 'B', domain: 'dB', certifiedAt: 0 },
  { id: 'X', domain: 'dX', certifiedAt: 0 },
  { id: 'Y', domain: 'dY', certifiedAt: 0 },
];

describe('withdrawal returns shares letter by letter before adjudication', () => {
  it('restores every occupied letter and reuses the shares in the same window', () => {
    const letters = [
      { id: 'L1', guarantor: 'A', beneficiary: 'X', shares: 5, expiresAt: 4 },
      { id: 'L2', guarantor: 'B', beneficiary: 'X', shares: 3, expiresAt: 4 },
    ];
    const adjudicator = new BatchAdjudicator({
      institutions,
      letters,
      applications: [
        { id: '1', applicant: 'X', shares: 6, domains: 2 },
        { id: '2', applicant: 'X', shares: 4, domains: 1 },
      ],
      events: [
        { type: 'withdraw', window: 3, applicationId: '1' },
      ],
    });

    const w1 = adjudicator.processWindow(1);
    assert.deepEqual(
      w1.issued[0].allocations.map((a) => [a.letterId, a.shares]),
      [['L1', 5], ['L2', 1]],
    );
    adjudicator.processWindow(2);

    // Window 3: withdrawal first, then adjudication of application 2.
    const w3 = adjudicator.processWindow(3);
    assert.equal(w3.withdrawals.length, 1);
    const withdrawal = w3.withdrawals[0];
    assert.equal(withdrawal.hadIdentity, true);
    assert.equal(withdrawal.identityId, 'ID-0001');
    assert.deepEqual(
      withdrawal.returned.map((r) => [r.letterId, r.shares, r.restored]),
      [['L1', 5, true], ['L2', 1, true]],
    );

    // Shares are restored onto the original letters (verified through the
    // per-letter return records and ledger below).  The same-window
    // adjudication then immediately consumes part of the restored pool.
    const byId = Object.fromEntries(w3.letters.map((row) => [row.id, row]));
    assert.equal(byId.L1.availableShares, 1); // 5 restored, 4 re-occupied
    assert.equal(byId.L2.availableShares, 3); // 1 restored, untouched by app 2

    // The restored pool immediately funds the next identity in this window.
    assert.equal(w3.issued.length, 1);
    assert.equal(w3.issued[0].applicationId, '2');
    assert.deepEqual(
      w3.issued[0].allocations.map((a) => [a.letterId, a.shares]),
      [['L1', 4]],
    );

    // Ledger ordering: holds in window 1, returns then holds in window 3.
    const ledger = adjudicator.getResult().ledger;
    assert.deepEqual(
      ledger.map((e) => [e.window, e.kind, e.applicationId, e.letterId, e.shares]),
      [
        [1, 'hold', '1', 'L1', 5],
        [1, 'hold', '1', 'L2', 1],
        [3, 'return', '1', 'L1', 5],
        [3, 'return', '1', 'L2', 1],
        [3, 'hold', '2', 'L1', 4],
      ],
    );
  });

  it('does not restore shares into letters that already expired', () => {
    const letters = [
      // L1 expires at window 1; the identity using it is withdrawn in window 2.
      { id: 'E1', guarantor: 'A', beneficiary: 'X', shares: 4, expiresAt: 1 },
      { id: 'E2', guarantor: 'B', beneficiary: 'X', shares: 4, expiresAt: 3 },
    ];
    const adjudicator = new BatchAdjudicator({
      institutions,
      letters,
      applications: [
        { id: '1', applicant: 'X', shares: 5, domains: 2 },
        { id: '2', applicant: 'X', shares: 4, domains: 1 },
      ],
      events: [{ type: 'withdraw', window: 2, applicationId: '1' }],
    });

    const w1 = adjudicator.processWindow(1);
    assert.deepEqual(
      w1.issued[0].allocations.map((a) => [a.letterId, a.shares]),
      [['E1', 4], ['E2', 1]],
    );

    const w2 = adjudicator.processWindow(2);
    // Expiry handling runs first.
    assert.deepEqual(w2.expiredLetterIds, ['E1']);
    const returned = w2.withdrawals[0].returned;
    assert.deepEqual(
      returned.map((r) => [r.letterId, r.shares, r.restored]),
      [['E1', 4, false], ['E2', 1, true]],
    );
    // Only E2 remains on the books; its restored share makes 4 available
    // momentarily, then application 2 consumes all 4 in the same window.
    assert.deepEqual(w2.letters.map((row) => row.id), ['E2']);
    const e2 = w2.letters[0];
    assert.equal(e2.availableShares, 0);
    assert.equal(e2.reason, 'exhausted');
    // Application 2 needs 4 shares from one domain: E2 alone can now fund it.
    assert.equal(w2.issued.length, 1);
    assert.equal(w2.issued[0].applicationId, '2');
    assert.deepEqual(
      w2.issued[0].allocations.map((a) => [a.letterId, a.shares]),
      [['E2', 4]],
    );
  });

  it('marks a never-issued pending application withdrawn without share moves', () => {
    const adjudicator = new BatchAdjudicator({
      institutions,
      letters: [
        { id: 'L1', guarantor: 'A', beneficiary: 'X', shares: 2, expiresAt: 3 },
      ],
      applications: [{ id: '5', applicant: 'X', shares: 9, domains: 1 }],
      events: [{ type: 'withdraw', window: 2, applicationId: '5' }],
    });
    adjudicator.processWindow(1);
    const w2 = adjudicator.processWindow(2);
    assert.deepEqual(w2.withdrawals, [
      { applicationId: '5', identityId: null, hadIdentity: false, returned: [] },
    ]);
    assert.deepEqual(w2.pendingApplicationIds, []);
    assert.deepEqual(w2.candidateApplicationIds, []);
    assert.equal(adjudicator.getResult().ledger.length, 0);
  });
});

describe('batch combination maximizes identity count with id-order tie breaking', () => {
  it('issues one identity per applicant per window and queues same-applicant apps by id', () => {
    // One letter with 5 shares; three applications from the SAME applicant
    // each need 3 shares.  Only one active identity exists at a time, so the
    // smallest id (20) is adjudicated now; 21 and 22 stay queued.
    const adjudicator = new BatchAdjudicator({
      institutions,
      letters: [
        { id: 'L1', guarantor: 'A', beneficiary: 'X', shares: 5, expiresAt: 3 },
      ],
      applications: [
        { id: '21', applicant: 'X', shares: 3, domains: 1 },
        { id: '20', applicant: 'X', shares: 3, domains: 1 },
        { id: '22', applicant: 'X', shares: 3, domains: 1 },
      ],
    });
    const w1 = adjudicator.processWindow(1);
    assert.deepEqual(w1.issued.map((i) => i.applicationId), ['20']);
    assert.deepEqual(w1.candidateApplicationIds, ['20']);
    // The other two never entered the batch and remain pending for later.
    assert.deepEqual(w1.pendingApplicationIds, ['21', '22']);
    assert.deepEqual(w1.rejectedApplicationIds, []);
    assert.equal(w1.letters[0].availableShares, 2);
  });

  it('maximizes the number of identities across independent applicant pools', () => {
    // Two applicants, each with two pending applications; per-applicant
    // one-identity rule means at most one application per applicant is
    // adjudicated per window, so the batch yields two identities.
    const adjudicator = new BatchAdjudicator({
      institutions,
      letters: [
        { id: 'LX', guarantor: 'A', beneficiary: 'X', shares: 5, expiresAt: 3 },
        { id: 'LY', guarantor: 'B', beneficiary: 'Y', shares: 3, expiresAt: 3 },
      ],
      applications: [
        { id: '32', applicant: 'X', shares: 4, domains: 1 },
        { id: '30', applicant: 'X', shares: 3, domains: 1 },
        { id: '33', applicant: 'Y', shares: 3, domains: 1 },
        { id: '31', applicant: 'Y', shares: 2, domains: 1 },
      ],
    });
    const w1 = adjudicator.processWindow(1);
    // Smallest id per applicant is picked: 30 for X, 31 for Y.
    assert.deepEqual(
      w1.issued.map((i) => i.applicationId),
      ['30', '31'],
    );
    assert.deepEqual(w1.pendingApplicationIds, ['32', '33']);
    const available = Object.fromEntries(
      w1.letters.map((row) => [row.id, row.availableShares]),
    );
    assert.equal(available.LX, 2); // 5 - 3
    assert.equal(available.LY, 1); // 3 - 2
  });

  it('keeps applicant pools independent across institutions', () => {
    const adjudicator = new BatchAdjudicator({
      institutions,
      letters: [
        { id: 'LX', guarantor: 'A', beneficiary: 'X', shares: 2, expiresAt: 2 },
        { id: 'LY', guarantor: 'B', beneficiary: 'Y', shares: 2, expiresAt: 2 },
      ],
      applications: [
        { id: '40', applicant: 'X', shares: 2, domains: 1 },
        { id: '41', applicant: 'Y', shares: 2, domains: 1 },
      ],
    });
    const w1 = adjudicator.processWindow(1);
    assert.deepEqual(
      w1.issued.map((i) => i.applicationId).sort(),
      ['40', '41'],
    );
    assert.equal(w1.identities.length, 2);
  });
});

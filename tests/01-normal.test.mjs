// tests/01-normal.test.mjs
//
// Normal-path adjudication: multi-domain issuance, exact letter usage,
// shortage rejection (shares and distinct domains), and the expiry boundary
// (a letter is usable in its expiresAt window and removed the next window).

import { describe, it, assert } from './test-harness.mjs';
import { BatchAdjudicator } from '../src/index.mjs';

const institutions = [
  { id: 'A', domain: 'dA', level: 3, certifiedAt: 0 },
  { id: 'B', domain: 'dB', level: 2, certifiedAt: 0 },
  { id: 'C', domain: 'dC', level: 1, certifiedAt: 0 },
  { id: 'X', domain: 'dX', level: 1, certifiedAt: 0 }, // applicant
];

function buildLetters() {
  return [
    { id: 'L1', guarantor: 'A', beneficiary: 'X', shares: 5, expiresAt: 3 },
    { id: 'L2', guarantor: 'B', beneficiary: 'X', shares: 3, expiresAt: 2 },
    { id: 'L3', guarantor: 'C', beneficiary: 'X', shares: 4, expiresAt: 1 },
  ];
}

describe('normal issuance and letter bookkeeping', () => {
  it('issues an identity using exactly the requested shares across domains', () => {
    const adjudicator = new BatchAdjudicator({
      institutions,
      letters: buildLetters(),
      applications: [
        { id: '1', applicant: 'X', shares: 6, domains: 2 },
      ],
    });
    const w1 = adjudicator.processWindow(1);

    assert.equal(w1.issued.length, 1);
    const identity = w1.issued[0];
    assert.equal(identity.identityId, 'ID-0001');
    assert.equal(identity.applicant, 'X');
    assert.equal(identity.issuedAt, 1);

    // Canonical allocation drains the earliest-expiring letters first:
    // L3 (expires 1, 4 shares) then L2 (expires 2, 2 of 3 shares).
    assert.deepEqual(
      identity.allocations.map((a) => [a.letterId, a.shares]),
      [['L3', 4], ['L2', 2]],
    );
    assert.equal(identity.allocations[0].domain, 'dC');
    assert.equal(identity.allocations[1].domain, 'dB');

    const byId = Object.fromEntries(w1.letters.map((row) => [row.id, row]));
    assert.equal(byId.L3.availableShares, 0);
    assert.equal(byId.L3.eligible, false);
    assert.equal(byId.L3.reason, 'exhausted');
    assert.equal(byId.L2.availableShares, 1);
    assert.equal(byId.L1.availableShares, 5);

    // Ledger records one hold per occupied letter.
    const holds = adjudicator.getResult().ledger.filter((e) => e.kind === 'hold');
    assert.deepEqual(
      holds.map((h) => [h.applicationId, h.letterId, h.shares]),
      [['1', 'L3', 4], ['1', 'L2', 2]],
    );
  });

  it('keeps the identity active in later windows and frees no shares while active', () => {
    const adjudicator = new BatchAdjudicator({
      institutions,
      letters: buildLetters(),
      applications: [{ id: '1', applicant: 'X', shares: 6, domains: 2 }],
    });
    adjudicator.processWindow(1);
    const w2 = adjudicator.processWindow(2);

    // Identity persists until withdrawal.
    assert.equal(w2.identities.length, 1);
    assert.equal(w2.identities[0].identityId, 'ID-0001');
    // No pending work: the issued application is gone from the pending list.
    assert.deepEqual(w2.pendingApplicationIds, []);
    assert.deepEqual(w2.candidateApplicationIds, []);
    assert.deepEqual(w2.issued, []);
    const byId = Object.fromEntries(w2.letters.map((row) => [row.id, row]));
    assert.equal(byId.L2.availableShares, 1);
    // L3 expired at window 1, so it is off the books at window 2.
    assert.equal(byId.L3, undefined);
  });
});

describe('shortage adjudication', () => {
  it('rejects when total shares are insufficient', () => {
    const adjudicator = new BatchAdjudicator({
      institutions,
      letters: buildLetters(),
      applications: [{ id: '9', applicant: 'X', shares: 13, domains: 1 }],
    });
    const w1 = adjudicator.processWindow(1);
    assert.deepEqual(w1.issued, []);
    assert.deepEqual(w1.rejectedApplicationIds, ['9']);
    assert.equal(w1.identities.length, 0);
  });

  it('rejects when distinct administrative domains are insufficient', () => {
    const adjudicator = new BatchAdjudicator({
      institutions: [
        { id: 'A', domain: 'dA', certifiedAt: 0 },
        { id: 'X', domain: 'dX', certifiedAt: 0 },
      ],
      letters: [
        // Two letters, one guarantor/domain: plenty of shares, one domain.
        { id: 'K1', guarantor: 'A', beneficiary: 'X', shares: 5, expiresAt: 2 },
        { id: 'K2', guarantor: 'A', beneficiary: 'X', shares: 5, expiresAt: 2 },
      ],
      applications: [{ id: '7', applicant: 'X', shares: 6, domains: 2 }],
    });
    const w1 = adjudicator.processWindow(1);
    assert.deepEqual(w1.issued, []);
    assert.deepEqual(w1.rejectedApplicationIds, ['7']);

    // A one-domain requirement on the same pool succeeds.
    const adjudicator2 = new BatchAdjudicator({
      institutions: [
        { id: 'A', domain: 'dA', certifiedAt: 0 },
        { id: 'X', domain: 'dX', certifiedAt: 0 },
      ],
      letters: [
        { id: 'K1', guarantor: 'A', beneficiary: 'X', shares: 5, expiresAt: 2 },
        { id: 'K2', guarantor: 'A', beneficiary: 'X', shares: 5, expiresAt: 2 },
      ],
      applications: [{ id: '8', applicant: 'X', shares: 6, domains: 1 }],
    });
    const snap = adjudicator2.processWindow(1);
    assert.equal(snap.issued.length, 1);
    assert.deepEqual(
      snap.issued[0].allocations.map((a) => [a.letterId, a.shares]),
      [['K1', 5], ['K2', 1]],
    );
  });
});

describe('expiry boundary', () => {
  it('uses a letter in its expiresAt window and drops it at the next window', () => {
    // Adjudicator A: issue at window 1 using the earliest-expiring letter L3.
    const adjudicator = new BatchAdjudicator({
      institutions,
      letters: buildLetters(),
      applications: [{ id: '2', applicant: 'X', shares: 4, domains: 1 }],
    });
    const w1 = adjudicator.processWindow(1);
    assert.equal(w1.issued[0].allocations[0].letterId, 'L3');

    // Adjudicator B: at window 1 only one domain is available, so the
    // two-domain application is rejected but stays pending.  At window 2 a
    // second-domain letter starts and the same application is retried.
    const adj2 = new BatchAdjudicator({
      institutions,
      letters: [
        { id: 'L3', guarantor: 'C', beneficiary: 'X', shares: 4, startsAt: 1, expiresAt: 1 },
        { id: 'L2', guarantor: 'B', beneficiary: 'X', shares: 3, startsAt: 2, expiresAt: 2 },
      ],
      applications: [{ id: '3', applicant: 'X', shares: 2, domains: 2 }],
    });
    const b1 = adj2.processWindow(1);
    assert.deepEqual(b1.issued, []);
    assert.deepEqual(b1.rejectedApplicationIds, ['3']);
    // A rejected application stays pending and is retried in later windows.
    assert.deepEqual(b1.pendingApplicationIds, ['3']);

    const w2 = adj2.processWindow(2);
    assert.deepEqual(w2.expiredLetterIds, ['L3']);
    assert.equal(
      w2.letters.some((row) => row.id === 'L3'),
      false,
      'expired letter leaves the snapshot at the following window',
    );
    // L2 starts (and expires) at 2 and is usable inside window 2; however L3
    // is gone, so the two-domain requirement can no longer be met: the
    // application remains pending.  This pins down expiry-before-adjudication.
    assert.deepEqual(w2.issued, []);
    assert.deepEqual(w2.pendingApplicationIds, ['3']);
    assert.equal(w2.letters[0].id, 'L2');
    assert.equal(w2.letters[0].eligible, true);

    // Adjudicator C: both domains present at window 2 directly.
    const adj2b = new BatchAdjudicator({
      institutions,
      letters: [
        { id: 'L1', guarantor: 'A', beneficiary: 'X', shares: 5, startsAt: 1, expiresAt: 3 },
        { id: 'L2', guarantor: 'B', beneficiary: 'X', shares: 3, startsAt: 2, expiresAt: 2 },
      ],
      applications: [{ id: '4', applicant: 'X', shares: 2, domains: 2 }],
    });
    adj2b.processWindow(1); // L2 not started -> rejected, stays pending
    const c2 = adj2b.processWindow(2);
    assert.equal(c2.issued.length, 1);
    assert.equal(c2.issued[0].applicationId, '4');
    // Earliest-expiring L2 is drained first, then L1 supplies the second domain.
    assert.deepEqual(
      c2.issued[0].allocations.map((a) => [a.letterId, a.shares]),
      [['L2', 1], ['L1', 1]],
    );

    // Window 3 on an idle adjudicator: L2 expired as well, only L1 remains.
    const adj3 = new BatchAdjudicator({
      institutions,
      letters: buildLetters(),
      applications: [],
    });
    adj3.processWindow(1);
    adj3.processWindow(2);
    const w3 = adj3.processWindow(3);
    assert.deepEqual(w3.expiredLetterIds, ['L2']);
    const ids = w3.letters.map((row) => row.id);
    assert.deepEqual(ids, ['L1']);
  });
});

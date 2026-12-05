// tests/02-eligibility.test.mjs
//
// Guarantee-eligibility rules:
//   * a guarantor certified at window W can only guarantee others from W+1;
//   * newcomers certified in the same window cannot mutually guarantee each
//     other onto the roster;
//   * self-guarantee letters are never eligible;
//   * once certified, an institution keeps certifying in later windows and
//     its letters then become usable.

import { describe, it, assert } from './test-harness.mjs';
import { BatchAdjudicator } from '../src/index.mjs';

describe('newcomer mutual guarantees cannot self-enroll', () => {
  const institutions = [
    { id: 'OLD', domain: 'd-old', level: 2, certifiedAt: 0 },
    { id: 'N1', domain: 'd-n1', level: 1, certifiedAt: 1 },
    { id: 'N2', domain: 'd-n2', level: 1, certifiedAt: 1 },
  ];
  const letters = [
    // N1 and N2 try to vouch for each other in the window they are certified.
    { id: 'M1', guarantor: 'N1', beneficiary: 'N2', shares: 5, expiresAt: 3 },
    { id: 'M2', guarantor: 'N2', beneficiary: 'N1', shares: 5, expiresAt: 3 },
    // An established institution properly backs N1.
    { id: 'M3', guarantor: 'OLD', beneficiary: 'N1', shares: 5, expiresAt: 3 },
    // A self-guarantee is always invalid.
    { id: 'M4', guarantor: 'N1', beneficiary: 'N1', shares: 5, expiresAt: 3 },
  ];

  it('window 1: same-window certification makes mutual letters ineligible', () => {
    const adjudicator = new BatchAdjudicator({
      institutions,
      letters,
      applications: [
        { id: '10', applicant: 'N1', shares: 3, domains: 1 },
        { id: '11', applicant: 'N2', shares: 3, domains: 1 },
      ],
    });
    const w1 = adjudicator.processWindow(1);

    // N2 has no eligible backing at all (M1's guarantor N1 is not yet
    // certified before window 1), so its application is rejected.
    assert.deepEqual(w1.rejectedApplicationIds, ['11']);
    // N1 can only use OLD's letter; neither the mutual letter M2 nor the
    // self-guarantee M4 may be used.
    assert.equal(w1.issued.length, 1);
    assert.equal(w1.issued[0].applicationId, '10');
    assert.deepEqual(
      w1.issued[0].allocations.map((a) => a.letterId),
      ['M3'],
    );

    const byId = Object.fromEntries(w1.letters.map((row) => [row.id, row]));
    assert.equal(byId.M1.eligible, false);
    assert.equal(byId.M1.reason, 'guarantor_not_certified_before_window');
    assert.equal(byId.M2.eligible, false);
    assert.equal(byId.M2.reason, 'guarantor_not_certified_before_window');
    assert.equal(byId.M4.eligible, false);
    assert.equal(byId.M4.reason, 'self_guarantee');
  });

  it('window 2: institutions certified at window 1 may guarantee from window 2', () => {
    const adjudicator = new BatchAdjudicator({
      institutions,
      letters,
      applications: [
        { id: '10', applicant: 'N1', shares: 3, domains: 1 },
        { id: '11', applicant: 'N2', shares: 3, domains: 1 },
      ],
    });
    adjudicator.processWindow(1);
    const w2 = adjudicator.processWindow(2);

    // N1 already holds an identity, so 10 is not a candidate. N2 now has M1
    // from N1 (certified before window 2) and can be enrolled.
    assert.deepEqual(w2.candidateApplicationIds, ['11']);
    assert.equal(w2.issued.length, 1);
    assert.equal(w2.issued[0].applicationId, '11');
    assert.deepEqual(
      w2.issued[0].allocations.map((a) => a.letterId),
      ['M1'],
    );

    const byId = Object.fromEntries(w2.letters.map((row) => [row.id, row]));
    assert.equal(byId.M1.eligible, true);
    assert.equal(byId.M1.reason, null);
    // Self-guarantee remains forbidden regardless of certification time.
    assert.equal(byId.M4.eligible, false);
    assert.equal(byId.M4.reason, 'self_guarantee');
  });
});

describe('institution level is carried on records without changing adjudication', () => {
  it('exposes level in institution snapshots', () => {
    const adjudicator = new BatchAdjudicator({
      institutions: [
        { id: 'A', domain: 'dA', level: 5, certifiedAt: 0 },
        { id: 'X', domain: 'dX', level: 1, certifiedAt: 0 },
      ],
      letters: [
        { id: 'L', guarantor: 'A', beneficiary: 'X', shares: 2, expiresAt: 1 },
      ],
      applications: [{ id: '1', applicant: 'X', shares: 1, domains: 1 }],
    });
    const w1 = adjudicator.processWindow(1);
    const levels = Object.fromEntries(w1.institutions.map((i) => [i.id, i.level]));
    assert.deepEqual(levels, { A: 5, X: 1 });
    assert.equal(w1.issued.length, 1);
  });
});

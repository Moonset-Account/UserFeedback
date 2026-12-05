// tests/04-solver-validation.test.mjs
//
// Direct solver tests (integer shares, domain constraints, deterministic
// earliest-expiry-first allocation), input validation, startsAt handling,
// and the run()-to-horizon convenience API.

import { describe, it, assert } from './test-harness.mjs';
import {
  allocate,
  canAllocate,
  canAllocateGroup,
  BatchAdjudicator,
  AdjudicationError,
  adjudicate,
} from '../src/index.mjs';

const letter = (id, guarantor, domain, shares, expiresAt) => ({
  id,
  guarantor,
  domain,
  expiresAt,
  available: shares,
});

describe('solver: integer-share allocation with domain constraints', () => {
  it('drains earliest-expiring letters first and records integer shares', () => {
    const letters = [
      letter('late', 'G3', 'd3', 5, 5),
      letter('early', 'G1', 'd1', 3, 2),
      letter('mid', 'G2', 'd2', 4, 3),
    ];
    const available = new Map(letters.map((l) => [l.id, l.available]));
    const picked = allocate(letters, available, { shares: 8, domains: 3 });

    assert.ok(picked !== null);
    assert.deepEqual(
      picked.map((p) => [p.letterId, p.shares]),
      [['early', 3], ['mid', 4], ['late', 1]],
    );
    assert.deepEqual(
      [...available.entries()].sort(),
      [['early', 0], ['late', 4], ['mid', 0]],
    );
    // Every occupied share count is an integer.
    assert.ok(picked.every((p) => Number.isInteger(p.shares) && p.shares > 0));
  });

  it('fails feasibility without enough distinct domains even when shares suffice', () => {
    const letters = [
      letter('a', 'G1', 'd1', 4, 2),
      letter('b', 'G1', 'd1', 4, 3), // same guarantor/domain as a
    ];
    const available = new Map(letters.map((l) => [l.id, l.available]));
    assert.equal(canAllocate(letters, available, { shares: 6, domains: 2 }), false);
    assert.equal(allocate(letters, available, { shares: 6, domains: 2 }), null);
    // Availability untouched after a failed attempt.
    assert.equal(available.get('a'), 4);
    assert.equal(available.get('b'), 4);
    assert.equal(canAllocate(letters, available, { shares: 6, domains: 1 }), true);
  });

  it('evaluates grouped requirements against a shared availability pool', () => {
    const letters = [
      letter('a', 'G1', 'd1', 3, 2),
      letter('b', 'G2', 'd2', 3, 2),
    ];
    const available = new Map(letters.map((l) => [l.id, l.available]));
    // Two applications of 2 shares each fit (6 total capacity), but four
    // applications (8 shares) do not.
    assert.equal(
      canAllocateGroup(
        letters,
        available,
        [
          { shares: 2, domains: 1 },
          { shares: 2, domains: 1 },
        ],
      ),
      true,
    );
    assert.equal(
      canAllocateGroup(
        letters,
        available,
        [
          { shares: 2, domains: 1 },
          { shares: 2, domains: 1 },
          { shares: 2, domains: 1 },
          { shares: 2, domains: 1 },
        ],
      ),
      false,
    );
    // Probes do not consume shares.
    assert.equal(available.get('a'), 3);
    assert.equal(available.get('b'), 3);
  });

  it('backtracks when the first domain choice cannot satisfy the domain count', () => {
    // G1 offers two large same-domain letters; G2 offers one small letter.
    // Requiring 5 shares from 2 domains forces taking at least one G2 share.
    const letters = [
      letter('a1', 'G1', 'd1', 4, 2),
      letter('a2', 'G1', 'd1', 4, 2),
      letter('b1', 'G2', 'd2', 2, 2),
    ];
    const available = new Map(letters.map((l) => [l.id, l.available]));
    const picked = allocate(letters, available, { shares: 5, domains: 2 });
    assert.ok(picked !== null);
    const domains = new Set(picked.map((p) => p.domain));
    assert.deepEqual([...domains].sort(), ['d1', 'd2']);
    const total = picked.reduce((sum, p) => sum + p.shares, 0);
    assert.equal(total, 5);
  });
});

describe('input validation', () => {
  const baseInstitutions = [
    { id: 'A', domain: 'dA', certifiedAt: 0 },
    { id: 'X', domain: 'dX', certifiedAt: 0 },
  ];

  it('rejects unknown applicant, guarantor and beneficiary references', () => {
    assert.throws(
      () =>
        new BatchAdjudicator({
          institutions: baseInstitutions,
          letters: [],
          applications: [{ id: '1', applicant: 'GHOST', shares: 1, domains: 1 }],
        }),
      AdjudicationError,
    );
    assert.throws(
      () =>
        new BatchAdjudicator({
          institutions: baseInstitutions,
          letters: [
            { id: 'L', guarantor: 'GHOST', beneficiary: 'X', shares: 1, expiresAt: 1 },
          ],
          applications: [],
        }),
      AdjudicationError,
    );
    assert.throws(
      () =>
        new BatchAdjudicator({
          institutions: baseInstitutions,
          letters: [
            { id: 'L', guarantor: 'A', beneficiary: 'GHOST', shares: 1, expiresAt: 1 },
          ],
          applications: [],
        }),
      AdjudicationError,
    );
  });

  it('rejects duplicate ids and non-positive integer quotas', () => {
    assert.throws(
      () =>
        new BatchAdjudicator({
          institutions: [
            { id: 'A', domain: 'dA', certifiedAt: 0 },
            { id: 'A', domain: 'dB', certifiedAt: 0 },
          ],
          letters: [],
          applications: [],
        }),
      /duplicate institution id/,
    );
    assert.throws(
      () =>
        new BatchAdjudicator({
          institutions: baseInstitutions,
          letters: [
            { id: 'L', guarantor: 'A', beneficiary: 'X', shares: 0, expiresAt: 1 },
          ],
          applications: [],
        }),
      /positive integer/,
    );
    assert.throws(
      () =>
        new BatchAdjudicator({
          institutions: baseInstitutions,
          letters: [
            { id: 'L', guarantor: 'A', beneficiary: 'X', shares: 1.5, expiresAt: 1 },
          ],
          applications: [],
        }),
      /positive integer/,
    );
    assert.throws(
      () =>
        new BatchAdjudicator({
          institutions: baseInstitutions,
          letters: [
            { id: 'L', guarantor: 'A', beneficiary: 'X', shares: 2, expiresAt: 1, startsAt: 2 },
          ],
          applications: [],
        }),
      /startsAt cannot be later than expiresAt/,
    );
  });

  it('rejects malformed withdrawal events and out-of-order window processing', () => {
    const make = () =>
      new BatchAdjudicator({
        institutions: baseInstitutions,
        letters: [
          { id: 'L', guarantor: 'A', beneficiary: 'X', shares: 1, expiresAt: 3 },
        ],
        applications: [{ id: '1', applicant: 'X', shares: 1, domains: 1 }],
      });

    assert.throws(
      () =>
        new BatchAdjudicator({
          institutions: baseInstitutions,
          letters: [
            { id: 'L', guarantor: 'A', beneficiary: 'X', shares: 1, expiresAt: 3 },
          ],
          applications: [{ id: '1', applicant: 'X', shares: 1, domains: 1 }],
          events: [{ type: 'withdraw', window: 2, applicationId: 'nope' }],
        }),
      /unknown application/,
    );

    const adjudicator = make();
    assert.throws(() => adjudicator.processWindow(2), /processed in order/);
  });
});

describe('startsAt and run-to-horizon', () => {
  const institutions = [
    { id: 'A', domain: 'dA', certifiedAt: 0 },
    { id: 'X', domain: 'dX', certifiedAt: 0 },
  ];

  it('keeps a future letter off the pool until startsAt, then adjudicates automatically', () => {
    const result = adjudicate({
      institutions,
      letters: [
        { id: 'L', guarantor: 'A', beneficiary: 'X', shares: 3, startsAt: 2, expiresAt: 3 },
      ],
      applications: [{ id: '1', applicant: 'X', shares: 2, domains: 1 }],
    });

    assert.equal(result.processedWindows, 3);
    const [w1, w2, w3] = result.windows;

    const w1Letter = w1.letters.find((row) => row.id === 'L');
    assert.equal(w1Letter.eligible, false);
    assert.equal(w1Letter.reason, 'not_started');
    assert.deepEqual(w1.rejectedApplicationIds, ['1']);

    // Window 2: the letter becomes usable and the identity is issued.
    assert.equal(w2.issued.length, 1);
    assert.equal(w2.issued[0].applicationId, '1');
    assert.equal(w2.letters[0].availableShares, 1);

    // Window 3: identity persists, nothing pending.
    assert.equal(w3.identities.length, 1);
    assert.deepEqual(w3.pendingApplicationIds, []);
  });

  it('runs at least one window even with no letters or events', () => {
    const result = adjudicate({
      institutions,
      letters: [],
      applications: [],
    });
    assert.equal(result.processedWindows, 1);
    assert.equal(result.windows.length, 1);
    assert.deepEqual(result.identities, []);
  });

  it('treats a repeated withdrawal as a no-op without moving shares twice', () => {
    const adjudicator = new BatchAdjudicator({
      institutions,
      letters: [
        { id: 'L', guarantor: 'A', beneficiary: 'X', shares: 3, expiresAt: 5 },
      ],
      applications: [{ id: '1', applicant: 'X', shares: 2, domains: 1 }],
      events: [
        { type: 'withdraw', window: 2, applicationId: '1' },
        { type: 'withdraw', window: 3, applicationId: '1' },
      ],
    });
    adjudicator.processWindow(1);
    const w2 = adjudicator.processWindow(2);
    assert.equal(w2.withdrawals[0].hadIdentity, true);
    assert.equal(w2.letters[0].availableShares, 3); // 2 restored, then no re-issue

    const w3 = adjudicator.processWindow(3);
    // Second withdrawal targets an already-withdrawn application: no identity,
    // no returns, no extra ledger entries.
    assert.deepEqual(w3.withdrawals, [
      { applicationId: '1', identityId: null, hadIdentity: false, returned: [] },
    ]);
    assert.equal(w3.letters[0].availableShares, 3);
    const returns = adjudicator.getResult().ledger.filter((e) => e.kind === 'return');
    assert.equal(returns.length, 1);
    assert.equal(returns[0].shares, 2);
  });

  it('defaults missing collections to empty inputs and exposes an empty snapshot', () => {
    const result = adjudicate({});
    assert.equal(result.processedWindows, 1);
    assert.deepEqual(result.windows[0].letters, []);
    assert.deepEqual(result.windows[0].identities, []);
    assert.deepEqual(result.ledger, []);
  });
});

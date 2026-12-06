import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  planSubstitution,
  requireFeasiblePlan,
  verifyPlanCredentials,
  NoFeasiblePlanError,
} from '../src/index.js';

// Every letter advances 100 units; the inter-word space also advances 100.
const metrics = { defaultCharWidth: 100, charWidths: { ' ': 100 } };

// 7 logical tokens. "Acme" (name acme) occurs twice (indices 0 and 4),
// "Nova" (name nova) once (index 2).
const body = ['Acme', 'x', 'Nova', 'y', 'Acme', 'z', 'q'];
const names = [
  { id: 'acme', text: 'Acme' },
  { id: 'nova', text: 'Nova' },
];
const candidates = ['ab', 'cde', 'fghi']; // lengths 2, 3, 4

// For the cheapest weighted assignment (acme -> "ab" at both occurrences,
// nova -> "cde"), greedy layout at width 600 produces exactly these lines:
//   [0,1] -> "ab x"     width 400, end token 1
//   [2,3] -> "cde y"    width 500, end token 3
//   [4,5,6] -> "ab z q" width 600, end token 6 (last line)
const request = {
  body,
  names,
  candidates,
  metrics,
  layout: { lineWidth: 600 },
  originalLineEnds: [1, 3, 6],
};

test('plan reproduces every original line-end logical word including the last', () => {
  const plan = planSubstitution(request);
  assert.equal(plan.ok, true);

  assert.deepEqual(plan.alignment.map((a) => a.originalEndTokenIndex), [1, 3, 6]);
  assert.deepEqual(plan.alignment.map((a) => a.laidEndTokenIndex), [1, 3, 6]);
  assert.ok(plan.alignment.every((a) => a.sameLogicalWord));
  assert.equal(plan.alignment[2].originalEndTokenIndex, body.length - 1);
  assert.equal(plan.alignment[2].sameLogicalWord, true);

  assert.deepEqual(
    plan.lines.map((l) => l.tokenIndices),
    [
      [0, 1],
      [2, 3],
      [4, 5, 6],
    ],
  );
  assert.deepEqual(
    plan.lines.map((l) => l.width),
    [400, 500, 600],
  );
  assert.equal(plan.fictionalText, 'ab x\ncde y\nab z q');
});

test('each name keeps one distinct pseudonym at every occurrence', () => {
  const plan = planSubstitution(request);
  assert.equal(plan.assignment.length, 2);

  const acme = plan.assignment.find((a) => a.nameId === 'acme');
  const nova = plan.assignment.find((a) => a.nameId === 'nova');
  assert.equal(acme.pseudonym, 'ab');
  assert.equal(acme.candidateIndex, 0);
  assert.deepEqual(acme.occurrences, [0, 4]);
  assert.equal(acme.occurrenceCount, 2);
  assert.equal(acme.replacementCharacters, 4); // 2 occurrences * 2 chars

  assert.equal(nova.pseudonym, 'cde');
  assert.equal(nova.candidateIndex, 1);
  assert.deepEqual(nova.occurrences, [2]);
  assert.equal(nova.replacementCharacters, 3);

  const pseudonyms = plan.assignment.map((a) => a.pseudonym);
  assert.equal(new Set(pseudonyms).size, pseudonyms.length, 'pseudonyms must differ');

  // Every occurrence of the same entity was rewritten with the same pseudonym.
  const acmeBody = plan.body.filter((b) => b.nameId === 'acme');
  assert.equal(acmeBody.length, 2);
  assert.ok(acmeBody.every((b) => b.renderedText === 'ab' && b.replaced));
  assert.equal(plan.body[2].renderedText, 'cde');
  assert.equal(plan.body[1].renderedText, 'x'); // untouched logical word

  // Vendor-facing text carries neither customer name.
  assert.ok(!plan.fictionalText.includes('Acme'));
  assert.ok(!plan.fictionalText.includes('Nova'));
});

test('minimum total replacement characters is selected globally', () => {
  const plan = planSubstitution(request);
  // Occurrence-weighted optimum: shortest pseudonym on the name with 2 hits.
  assert.equal(plan.cost.costMode, 'occurrences');
  assert.equal(plan.cost.totalReplacementChars, 7); // 2*2 + 1*3
  assert.equal(plan.cost.mappingReplacementChars, 5); // 2 + 3
  assert.equal(plan.cost.selectedCost, 7);

  // All P(3,2)=6 injective assignments were evaluated (no heuristic shortcut).
  assert.equal(plan.search.assignmentsEvaluated, 6);
  assert.ok(plan.search.feasibleAssignmentCount >= 1);

  // The next feasible scheme is acme -> "ab", nova -> "fghi" (cost 8).
  assert.equal(plan.alternatives.length, 1);
  assert.deepEqual(plan.alternatives[0].assignment, [0, 2]);
  assert.equal(plan.alternatives[0].cost, 8);
});

test('costMode mapping optimizes one pseudonym per name', () => {
  const plan = planSubstitution({ ...request, options: { costMode: 'mapping' } });
  assert.equal(plan.ok, true);
  assert.equal(plan.cost.costMode, 'mapping');
  assert.equal(plan.cost.selectedCost, 5);
  assert.deepEqual(
    plan.assignment.map((a) => a.candidateIndex),
    [0, 1],
  );
});

test('every line credential and the manifest verify offline', () => {
  const plan = planSubstitution(request);
  const check = verifyPlanCredentials(plan, metrics);
  assert.equal(check.ok, true);
  assert.equal(check.manifestOk, true);
  assert.equal(check.allLinesOk, true);
  assert.ok(check.lineChecks.every((c) => c.ok));
  assert.match(plan.manifest.digest, /^[0-9a-f]{64}$/);
  assert.equal(plan.lines.length, 3);
  assert.ok(plan.lines.every((l) => l.credential.digest && l.credential.canonical));
  assert.ok(plan.lines.every((l) => l.reconciliation.matches));
});

test('infeasible problem reports diagnostics and require throws a typed error', () => {
  const impossible = {
    body: ['Acme', 'Nova'],
    names: [
      { id: 'a', text: 'Acme' },
      { id: 'b', text: 'Nova' },
    ],
    candidates: ['aa', 'bb', 'cc'],
    metrics,
    layout: { lineWidth: 50 },
    originalLineEnds: [1], // one line must hold both tokens; width 50 cannot
  };
  const result = planSubstitution(impossible);
  assert.equal(result.ok, false);
  assert.equal(result.lines.length, 0);
  assert.ok(result.diagnostics.closestSchemes.length > 0);
  assert.ok(result.diagnostics.closestSchemes.every((s) => s.feasible === false));

  assert.throws(() => requireFeasiblePlan(impossible), NoFeasiblePlanError);
  try {
    requireFeasiblePlan(impossible);
    assert.fail('expected NoFeasiblePlanError');
  } catch (err) {
    assert.ok(err instanceof NoFeasiblePlanError);
    assert.equal(err.result.ok, false);
  }
});

test('input validation enforces the contract', () => {
  const base = {
    body,
    names,
    candidates,
    metrics,
    layout: { lineWidth: 600 },
  };

  assert.throws(
    () => planSubstitution({ ...base, originalLineEnds: [0] }),
    /last original line must end at the final token/,
  );
  assert.throws(
    () => planSubstitution({ ...base, originalLineEnds: [1, 0, 6] }),
    /strictly increasing/,
  );
  assert.throws(
    () => planSubstitution({ ...base, originalLineEnds: [1, 3, 9] }),
    /outside the body token range/,
  );
  assert.throws(
    () => planSubstitution({ ...base, candidates: ['only-one'] }),
    /distinct candidate pseudonyms/,
  );
  assert.throws(
    () => planSubstitution({ ...base, candidates: ['ab', 'c d', 'fghi'] }),
    /contains whitespace/,
  );
  assert.throws(
    () =>
      planSubstitution({
        ...base,
        names: [{ id: 'ghost', text: 'MissingName' }],
        candidates: ['ab', 'cde'],
        originalLineEnds: [1, 3, 6],
      }),
    /has no occurrences/,
  );
  assert.throws(() => planSubstitution({ ...base, layout: {} }), /lineWidth/);
});

test('explicit occurrence indices and token ids are honored', () => {
  const req = {
    body: [
      { id: 'tok-0', text: 'Zeta' },
      { id: 'tok-1', text: 'ordinary' },
      { id: 'tok-2', text: 'Zeta' },
    ],
    names: [{ id: 'zeta', text: 'Zeta', occurrences: [0, 2] }],
    candidates: ['kai', 'rho'],
    metrics,
    layout: { lineWidth: 2000 },
    originalLineEnds: [2],
  };
  const plan = planSubstitution(req);
  assert.equal(plan.ok, true);
  assert.equal(plan.assignment[0].pseudonym, 'kai');
  assert.equal(plan.alignment[0].originalEndTokenId, 'tok-2');
  assert.equal(plan.alignment[0].laidEndTokenId, 'tok-2');
  assert.equal(plan.fictionalText, 'kai ordinary kai');
});

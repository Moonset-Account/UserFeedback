import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  planSubstitution,
  measureText,
  layoutLines,
  verifyPlanCredentials,
} from '../src/index.js';

// All letters advance 100 units; the space glue advances 100 as well.
// The ONLY special effect is the priority "ff" ligature whose advance is 140
// instead of the 200 of two standalone f glyphs (-60 adjustment).
const metricsWithCrossLigature = {
  defaultCharWidth: 100,
  charWidths: { ' ': 100 },
  ligatures: [{ id: 'ff-cross-boundary', pattern: 'ff', width: 140, priority: 10 }],
};

// Two proper-name tokens are directly adjacent in the segmentation: token 0
// carries sep: '' so the rendered pseudonyms are concatenated with no glue.
// Tokens 2 and 3 are ordinary narrow words on the second original line.
const body = [
  { id: 'nora', text: 'Nora', sep: '' },
  { id: 'owen', text: 'Owen' },
  { id: 'z-word', text: 'z' },
  { id: 'q-word', text: 'q' },
];

const names = [
  { id: 'n1', text: 'Nora' },
  { id: 'n2', text: 'Owen' },
];

// Candidate pool deliberately contains the pair whose junction forms "ff":
//   n1 -> "af" (ends in f), n2 -> "fc" (starts with f)  =>  "af|fc" -> "affc"
const candidates = ['af', 'fc', 'dddddd'];

// Original manuscript has two lines ending at token 1 and token 3:
//   line 0: the two adjacent name tokens must stay together (end index 1)
//   line 1: "z q" (end index 3, the final token)
const request = {
  body,
  names,
  candidates,
  metrics: metricsWithCrossLigature,
  layout: { lineWidth: 350 },
  originalLineEnds: [1, 3],
};

test('each pseudonym is usable on its own without the cross ligature', () => {
  assert.equal(measureText('af', metricsWithCrossLigature).width, 200);
  assert.equal(measureText('fc', metricsWithCrossLigature).width, 200);
  assert.equal(measureText('af', metricsWithCrossLigature).ligatures.length, 0);
  assert.equal(measureText('fc', metricsWithCrossLigature).ligatures.length, 0);
  // Each standalone pseudonym fits the 350 measure as a single logical word.
  assert.ok(200 <= 350);
});

test('the ligature fires only across the adjacent pseudonym junction', () => {
  const joined = measureText('affc', metricsWithCrossLigature);
  assert.equal(joined.width, 340); // 4 * 100 - 60 ligature adjustment
  assert.equal(joined.ligatures.length, 1);
  const lig = joined.ligatures[0];
  assert.equal(lig.ruleId, 'ff-cross-boundary');
  assert.equal(lig.at, 1); // the second f of "af" + first f of "fc"
  assert.equal(lig.adjustment, -60);

  // Isolated-width arithmetic would predict 400 for the concatenation; the
  // contextual line shaper correctly produces 340.
  const isolatedSum = measureText('af', metricsWithCrossLigature).width
    + measureText('fc', metricsWithCrossLigature).width;
  assert.equal(isolatedSum, 400);
  assert.ok(isolatedSum > 350, 'naive isolated widths would wrongly break the line');
  assert.ok(joined.width <= 350, 'contextual width keeps the required line together');
});

test('the solver selects the assignment that exploits the adjacency ligature', () => {
  const plan = planSubstitution(request);
  assert.equal(plan.ok, true, plan.diagnostics?.message ?? 'plan should be feasible');

  assert.deepEqual(
    plan.assignment.map((a) => [a.nameId, a.pseudonym, a.candidateIndex]),
    [
      ['n1', 'af', 0],
      ['n2', 'fc', 1],
    ],
  );
  assert.equal(plan.cost.totalReplacementChars, 4);

  assert.deepEqual(
    plan.alignment.map((a) => a.laidEndTokenIndex),
    [1, 3],
  );
  assert.ok(plan.alignment.every((a) => a.sameLogicalWord));

  const firstLine = plan.lines[0];
  assert.deepEqual(firstLine.tokenIndices, [0, 1]);
  assert.equal(firstLine.rendered, 'affc');
  assert.equal(firstLine.width, 340);
  assert.equal(firstLine.fits, true);
  assert.equal(firstLine.slack, 10);

  // The credential attributes the ligature to the token boundary 0 -> 1.
  assert.equal(firstLine.boundaryLigatures.length, 1);
  const cross = firstLine.boundaryLigatures[0];
  assert.equal(cross.crossesTokens, true);
  assert.deepEqual(cross.tokenSpan, [0, 1]);
  assert.equal(cross.adjustment, -60);
  assert.equal(firstLine.reconciliation.matches, true);
  assert.equal(firstLine.reconciliation.boundaryAdjustmentTotal, -60);

  // Second line is the unchanged narrow pair "z q" = 300.
  assert.equal(plan.lines[1].rendered, 'z q');
  assert.equal(plan.lines[1].width, 300);

  const verification = verifyPlanCredentials(plan, metricsWithCrossLigature);
  assert.equal(verification.ok, true);
});

test('without the cross-boundary ligature the required line ends are unreachable', () => {
  // Remove the ligature rule: the winning pair now measures 400 > 350, so the
  // greedy engine breaks after token 0 and no assignment reproduces [1, 3].
  const noLigatureMetrics = {
    defaultCharWidth: 100,
    charWidths: { ' ': 100 },
    ligatures: [],
  };
  const plan = planSubstitution({ ...request, metrics: noLigatureMetrics });
  assert.equal(plan.ok, false);
  assert.ok(plan.diagnostics.closestSchemes.length > 0);

  // Specifically, the formerly winning assignment now lays out ends [0,1,3].
  const winningSummary = plan.diagnostics.closestSchemes.find(
    (s) => s.assignment[0] === 0 && s.assignment[1] === 1,
  );
  assert.ok(winningSummary, 'the [af, fc] scheme should appear in diagnostics');
  assert.deepEqual(winningSummary.lineEnds, [0, 1, 3]);
  assert.equal(winningSummary.aligned, false);
});

test('the adjacent ligature is also captured by direct layout measurement', () => {
  // Independent check through the layout API with a rendered override.
  const lines = layoutLines(body, ['af', 'fc', 'z', 'q'], metricsWithCrossLigature, {
    lineWidth: 350,
  });
  assert.deepEqual(
    lines.map((l) => l.tokenIndices),
    [
      [0, 1],
      [2, 3],
    ],
  );
  assert.equal(lines[0].width, 340);
  assert.equal(lines[0].ligatures[0].ruleId, 'ff-cross-boundary');
});

#!/usr/bin/env node
// Local synthetic end-to-end demonstration of the vocabulary-switch planner.
// No network, no external data: all fixtures are small ASCII byte sequences.
// Run: node examples/demo.mjs

import { MergeTokenizer, planVocabSwitch, findEarliestSafeBoundary } from '../index.js';

const line = (s) => console.log(s);

// ---------------------------------------------------------------------------
// Scenario A: seamless switch. The consumed prefix "ab" is one old token id 12;
// the new tokenizer keeps the same rule and embedding id, and no candidate
// suffix can create a merge crossing byte boundary 2.
// ---------------------------------------------------------------------------
const oldA = new MergeTokenizer({
  name: 'old',
  rules: [['a', 'b']],
  vocab: { a: 10, b: 11, ab: 12, c: 13 },
});
const newA = new MergeTokenizer({
  name: 'new',
  rules: [['a', 'b']],
  vocab: { a: 10, b: 11, ab: 12, c: 13 },
});

const planA = planVocabSwitch({
  input: 'abc',
  oldTokenizer: oldA,
  newTokenizer: newA,
  consumedIds: [12],
  suffixCandidates: ['c', 'x', 'bc'],
});

line('=== Scenario A: seamless switch ===');
line(`mode=${planA.mode} fallbackLength=${planA.fallbackLength} boundary=${planA.boundary}`);
line(`idMatch=${planA.idCompatibility.match} tailIds=${JSON.stringify(planA.continuation.newTailIds)}`);
line(`boundarySafe=${planA.currentBoundarySafety.safe} offendingSuffix=null`);
line('');

// ---------------------------------------------------------------------------
// Scenario B: interleaved priority cascade. The new rules reproduce the old
// consumed ids on the closed prefix "abc" ([a=10, bc=20]), but candidate "d"
// triggers c+d then b+cd, rewriting across the current boundary k=3. The
// shortest replay rolls back only the old "bc" token (2 bytes) to edge b=1.
// ---------------------------------------------------------------------------
const oldB = new MergeTokenizer({
  name: 'old',
  rules: [['b', 'c']],
  vocab: { a: 10, b: 11, c: 12, bc: 20 },
});
const newB = new MergeTokenizer({
  name: 'new',
  rules: [['c', 'd'], ['b', 'cd'], ['b', 'c']],
  vocab: { a: 10, b: 11, c: 12, d: 13, cd: 21, bc: 20, bcd: 30 },
});

const planB = planVocabSwitch({
  input: 'abc',
  oldTokenizer: oldB,
  newTokenizer: newB,
  consumedIds: [10, 20],
  suffixCandidates: ['x', 'd', 'e'],
});

line('=== Scenario B: cross-boundary suffix forces shortest replay ===');
line(`idMatchOnConsumedPrefix=${planB.idCompatibility.match}`);
line(`currentBoundarySafe=${planB.currentBoundarySafety.safe}`);
line(`offendingSuffix=${JSON.stringify(planB.currentBoundarySafety.offendingSuffix)}`);
line(`mode=${planB.mode} boundary=${planB.boundary} fallbackLength=${planB.fallbackLength}`);
line(`retainedIds=${JSON.stringify(planB.replay.retainedIds)} replayIds=${JSON.stringify(planB.replay.replayIds)}`);
line('');

// ---------------------------------------------------------------------------
// Scenario C: standalone earliest-safe-boundary scan over a finite candidate
// set. Rules [b,c] make offset 2 the only crossed offset inside [1,3].
// ---------------------------------------------------------------------------
const earliest = findEarliestSafeBoundary({
  input: 'abc',
  rules: [['b', 'c']],
  suffixCandidates: [],
  minBoundary: 1,
  maxBoundary: 3,
});
line('=== Scenario C: earliest safe byte boundary scan ===');
line(`earliestSafeBoundaryIn[1,3]=${earliest.boundary} (token "bc" spans [1,3); offset 2 is crossed)`);

'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { schedulePipeline, verifySchedule } = require('../src/scheduler');

// Solve, then independently replay the produced schedule.
function solveAndVerify(input) {
  const result = schedulePipeline(input);
  const replay = verifySchedule(input, result);
  assert.ok(
    replay.valid,
    `solver schedule must replay cleanly: ${replay.errors.join('; ')}`,
  );
  assert.equal(replay.makespan, result.makespan);
  return result;
}

test('single test: prepare then run on one machine', () => {
  const r = solveAndVerify({ tests: [{ prep: 2, run: 5 }] });
  assert.equal(r.makespan, 7);
  const prep = r.actions.find((a) => a.kind === 'prepare');
  const run = r.actions.find((a) => a.kind === 'run');
  assert.ok(prep && run);
  assert.equal(prep.test, 0);
  assert.equal(run.test, 0);
  assert.ok(prep.end <= run.start);
});

test('two independent tests prepare in parallel on two machines', () => {
  const r = solveAndVerify({
    tests: [
      { prep: 2, run: 5 },
      { prep: 3, run: 4 },
    ],
  });
  // Machine A: prep [0,2] run [2,7]; machine B: prep [0,3] run [3,7].
  assert.equal(r.makespan, 7);
});

test('precedence: successor starts the instant its predecessor finishes', () => {
  // Chain 0 -> 1 dominates: prep0(1) + run0(10) + run1(50) = 61.
  // run0 must occupy [1,11], so run1 is forced to start exactly at 11,
  // even though the other machine may be busy preparing test 2 then.
  const input = {
    tests: [
      { prep: 1, run: 10 },
      { prep: 1, run: 50 },
      { prep: 30, run: 5 },
    ],
    edges: [[0, 1]],
  };
  const r = solveAndVerify(input);
  assert.equal(r.makespan, 61);
  const run1 = r.actions.find((a) => a.kind === 'run' && a.test === 1);
  assert.equal(run1.start, 11);
});

test('release is not blocked by the other machine preparing a fixture', () => {
  // Hand-built schedule: machine 0 prepares test 2 over [5,105]; at t=11
  // test 0 finishes on machine 1 and test 1 starts there immediately.
  const input = {
    tests: [
      { prep: 1, run: 10 },
      { prep: 1, run: 1 },
      { prep: 100, run: 5 },
    ],
    edges: [[0, 1]],
  };
  const schedule = {
    makespan: 110,
    actions: [
      { kind: 'prepare', machine: 1, test: 0, start: 0, end: 1 },
      { kind: 'run', machine: 1, test: 0, start: 1, end: 11 },
      { kind: 'prepare', machine: 0, test: 2, start: 5, end: 105 },
      { kind: 'run', machine: 1, test: 1, start: 11, end: 12 },
      { kind: 'run', machine: 0, test: 2, start: 105, end: 110 },
    ],
  };
  const v = verifySchedule(input, schedule);
  assert.ok(v.valid, v.errors.join('; '));
  assert.equal(v.makespan, 110);

  // The solver itself finds the optimum: test 2 needs prep+run = 105.
  const r = solveAndVerify(input);
  assert.equal(r.makespan, 105);
});

test('warm fixture reuse along a precedence edge avoids re-preparation', () => {
  const base = {
    tests: [
      { prep: 1, run: 4 },
      { prep: 3, run: 4 },
      { prep: 1, run: 8 },
    ],
    edges: [[0, 1]],
  };
  // Clean test 0: test 1 reuses its warm fixture -> makespan 9.
  const clean = solveAndVerify(base);
  assert.equal(clean.makespan, 9);

  // Dirty test 0: fixture must be re-initialized before test 1 -> makespan 12.
  const dirtyInput = {
    tests: [
      { prep: 1, run: 4, dirty: true },
      { prep: 3, run: 4 },
      { prep: 1, run: 8 },
    ],
    edges: [[0, 1]],
  };
  const dirty = solveAndVerify(dirtyInput);
  assert.equal(dirty.makespan, 12);
});

test('a clean chain reuses one warmed fixture for the whole chain', () => {
  const r = solveAndVerify({
    tests: [
      { prep: 2, run: 1 },
      { prep: 99, run: 1 },
      { prep: 99, run: 1 },
    ],
    edges: [
      [0, 1],
      [1, 2],
    ],
  });
  // One preparation (2) + three runs (1+1+1); the huge preps are skipped.
  assert.equal(r.makespan, 5);
});

test('dirty fixture forces re-initialization; early prepare overlaps the wait', () => {
  const input = {
    tests: [
      { prep: 1, run: 2, dirty: true },
      { prep: 1, run: 2 },
    ],
    edges: [[0, 1]],
  };
  // Machine 1 prepares test 1 at [0,1] while test 0 runs on machine 0
  // [1,3]; test 1 starts at 3 -> makespan 5.
  const r = solveAndVerify(input);
  assert.equal(r.makespan, 5);

  // Replaying a schedule that runs test 1 on the dirtied fixture is invalid.
  const bad = {
    makespan: 5,
    actions: [
      { kind: 'prepare', machine: 0, test: 0, start: 0, end: 1 },
      { kind: 'run', machine: 0, test: 0, start: 1, end: 3 },
      { kind: 'run', machine: 0, test: 1, start: 3, end: 5 },
    ],
  };
  assert.equal(verifySchedule(input, bad).valid, false);
});

test('fixture moves are supported and occupy both machines', () => {
  const input = {
    tests: [
      { prep: 1, run: 2 },
      { prep: 5, run: 2 },
    ],
    edges: [[0, 1]],
    transferTime: 1,
  };
  // Optimal: run test 1 right after test 0 on the same warm fixture.
  const r = solveAndVerify(input);
  assert.equal(r.makespan, 5);

  // A schedule that moves the warm fixture to the other machine is valid
  // (just not optimal here).
  const withMove = {
    makespan: 6,
    actions: [
      { kind: 'prepare', machine: 0, test: 0, start: 0, end: 1 },
      { kind: 'run', machine: 0, test: 0, start: 1, end: 3 },
      { kind: 'move', from: 0, to: 1, start: 3, end: 4 },
      { kind: 'run', machine: 1, test: 1, start: 4, end: 6 },
    ],
  };
  const v = verifySchedule(input, withMove);
  assert.ok(v.valid, v.errors.join('; '));
  assert.equal(v.makespan, 6);

  // A move overlapping a busy destination machine is rejected.
  const overlap = {
    makespan: 6,
    actions: [
      { kind: 'prepare', machine: 1, test: 1, start: 0, end: 5 },
      { kind: 'prepare', machine: 0, test: 0, start: 0, end: 1 },
      { kind: 'run', machine: 0, test: 0, start: 1, end: 3 },
      { kind: 'move', from: 0, to: 1, start: 3, end: 4 },
      { kind: 'run', machine: 1, test: 1, start: 5, end: 7 },
    ],
  };
  assert.equal(verifySchedule(input, overlap).valid, false);

  // Moving a non-warm (empty) fixture is rejected.
  const badMove = {
    makespan: 4,
    actions: [
      { kind: 'move', from: 0, to: 1, start: 0, end: 1 },
      { kind: 'prepare', machine: 0, test: 0, start: 0, end: 1 },
      { kind: 'run', machine: 0, test: 0, start: 1, end: 3 },
      { kind: 'run', machine: 0, test: 1, start: 3, end: 5 },
    ],
  };
  assert.equal(verifySchedule(input, badMove).valid, false);
});

test('verifier rejects precedence violations and missing fixtures', () => {
  const input = {
    tests: [
      { prep: 1, run: 3 },
      { prep: 1, run: 3 },
    ],
    edges: [[0, 1]],
  };
  // Successor starts before predecessor finishes.
  const tooEarly = {
    makespan: 7,
    actions: [
      { kind: 'prepare', machine: 0, test: 0, start: 0, end: 1 },
      { kind: 'run', machine: 0, test: 0, start: 1, end: 4 },
      { kind: 'prepare', machine: 1, test: 1, start: 0, end: 1 },
      { kind: 'run', machine: 1, test: 1, start: 3, end: 6 },
    ],
  };
  assert.equal(verifySchedule(input, tooEarly).valid, false);

  // Running on an empty machine (no fixture at all).
  const noFixture = {
    makespan: 3,
    actions: [
      { kind: 'run', machine: 0, test: 0, start: 0, end: 3 },
      { kind: 'run', machine: 1, test: 1, start: 3, end: 6 },
    ],
  };
  const v = verifySchedule(input, noFixture);
  assert.equal(v.valid, false);

  // Running a test whose fixture was prepared for a different, unrelated test.
  const wrongFixture = {
    makespan: 7,
    actions: [
      { kind: 'prepare', machine: 0, test: 1, start: 0, end: 1 },
      { kind: 'run', machine: 0, test: 0, start: 1, end: 4 },
      { kind: 'prepare', machine: 1, test: 1, start: 0, end: 1 },
      { kind: 'run', machine: 1, test: 1, start: 4, end: 7 },
    ],
  };
  assert.equal(verifySchedule(input, wrongFixture).valid, false);
});

test('verifier rejects overlapping actions and wrong makespan', () => {
  const input = { tests: [{ prep: 2, run: 5 }] };
  const overlap = {
    makespan: 7,
    actions: [
      { kind: 'prepare', machine: 0, test: 0, start: 0, end: 2 },
      { kind: 'run', machine: 0, test: 0, start: 1, end: 6 },
    ],
  };
  assert.equal(verifySchedule(input, overlap).valid, false);

  const wrongMakespan = {
    makespan: 6,
    actions: [
      { kind: 'prepare', machine: 0, test: 0, start: 0, end: 2 },
      { kind: 'run', machine: 0, test: 0, start: 2, end: 7 },
    ],
  };
  assert.equal(verifySchedule(input, wrongMakespan).valid, false);

  const missingTest = { makespan: 0, actions: [] };
  assert.equal(verifySchedule(input, missingTest).valid, false);
});

test('twelve tests: two independent clean chains run in parallel', () => {
  const tests = [];
  const edges = [];
  for (let i = 0; i < 12; i++) tests.push({ prep: 2, run: 1 });
  for (const start of [0, 6]) {
    for (let i = start; i < start + 5; i++) edges.push([i, i + 1]);
  }
  const r = solveAndVerify({ tests, edges });
  // Each chain: one preparation (2) + six runs (6) = 8, chains in parallel.
  assert.equal(r.makespan, 8);
});

test('empty input yields an empty schedule', () => {
  const r = schedulePipeline({ tests: [] });
  assert.equal(r.makespan, 0);
  assert.deepEqual(r.actions, []);
  const v = verifySchedule({ tests: [] }, r);
  assert.ok(v.valid);
});

test('invalid inputs are rejected', () => {
  assert.throws(() => schedulePipeline({ tests: [{ prep: 1, run: 1 }], edges: [[0, 0]] }));
  assert.throws(() => schedulePipeline({
    tests: [{ prep: 1, run: 1 }, { prep: 1, run: 1 }],
    edges: [[0, 1], [1, 0]],
  }));
  assert.throws(() => schedulePipeline({
    tests: Array.from({ length: 13 }, () => ({ prep: 1, run: 1 })),
  }));
  assert.throws(() => schedulePipeline({ tests: [{ prep: -1, run: 1 }] }));
  assert.throws(() => schedulePipeline({ tests: [{ prep: 1, run: Number.NaN }] }));
  assert.throws(() => schedulePipeline({ tests: [{ prep: 1, run: 1 }], transferTime: -2 }));
  assert.throws(() => schedulePipeline({ tests: [{ prep: 1, run: 1 }], edges: [[0, 2]] }));
});

test('transferTime defaults to zero', () => {
  const input = {
    tests: [
      { prep: 1, run: 2 },
      { prep: 1, run: 2 },
    ],
    edges: [[0, 1]],
  };
  const r = solveAndVerify(input);
  // prep0 [0,1], run0 [1,3], run1 reuses the warm fixture [3,5].
  assert.equal(r.makespan, 5);
});

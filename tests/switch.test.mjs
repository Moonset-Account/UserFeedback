import { describe, test } from 'node:test';
import assert from 'node:assert/strict';
import {
  MergeTokenizer,
  planVocabSwitch,
  SwitchError,
  analyzeSuffixCandidates,
  findEarliestSafeBoundary,
  findCrossing,
} from '../index.js';

const oldSimple = () =>
  new MergeTokenizer({
    name: 'old',
    rules: [['a', 'b']],
    vocab: { a: 10, b: 11, ab: 12, c: 13 },
  });

const newSame = () =>
  new MergeTokenizer({
    name: 'new',
    rules: [['a', 'b']],
    vocab: { a: 10, b: 11, ab: 12, c: 13 },
  });

describe('planVocabSwitch — seamless continuation', () => {
  test('identical consumed ids and a stable boundary switch with zero fallback', () => {
    const plan = planVocabSwitch({
      input: 'abc',
      oldTokenizer: oldSimple(),
      newTokenizer: newSame(),
      consumedIds: [12], // old id for symbol "ab" -> consumed bytes [0,2)
      suffixCandidates: ['c', 'x', 'bc'],
    });

    assert.equal(plan.mode, 'seamless');
    assert.equal(plan.requiresReplay, false);
    assert.equal(plan.ok, true);
    assert.equal(plan.fallbackLength, 0);
    assert.equal(plan.currentBoundary, 2);
    assert.equal(plan.boundary, 2);
    assert.equal(plan.replay, null);

    assert.equal(plan.idCompatibility.match, true);
    assert.deepEqual(plan.idCompatibility.expected, [12]);
    assert.deepEqual(plan.idCompatibility.actual, [12]);

    assert.equal(plan.currentBoundarySafety.safe, true);
    assert.equal(plan.currentBoundarySafety.offendingSuffix, null);
    assert.equal(plan.earliestSafeBoundary.boundary, 2);

    assert.deepEqual(plan.continuation.confirmedConsumedIds, [12]);
    assert.deepEqual(plan.continuation.newTailIds, [13]); // re-tokenizable tail "c"
  });

  test('explicit consumedBytes must agree with the id symbol spans', () => {
    const base = {
      input: 'abc',
      oldTokenizer: oldSimple(),
      newTokenizer: newSame(),
      consumedIds: [12],
      suffixCandidates: [],
    };
    assert.doesNotThrow(() => planVocabSwitch({ ...base, consumedBytes: 2 }));
    assert.throws(
      () => planVocabSwitch({ ...base, consumedBytes: 3 }),
      (err) => err instanceof SwitchError && err.code === 'CONSUMED_BOUNDARY_MISMATCH',
    );
  });

  test('unknown consumed id is rejected', () => {
    assert.throws(
      () =>
        planVocabSwitch({
          input: 'abc',
          oldTokenizer: oldSimple(),
          newTokenizer: newSame(),
          consumedIds: [999],
        }),
      (err) => err instanceof SwitchError && err.code === 'UNKNOWN_CONSUMED_ID',
    );
  });

  test('consumed id symbols must reconstruct the input prefix', () => {
    // id 13 is old symbol "c" (one byte), but input starts with "a".
    assert.throws(
      () =>
        planVocabSwitch({
          input: 'abc',
          oldTokenizer: oldSimple(),
          newTokenizer: newSame(),
          consumedIds: [13],
        }),
      (err) => err instanceof SwitchError && err.code === 'CONSUMED_PREFIX_MISMATCH',
    );
  });

  test('empty consumed sequence switches at boundary 0', () => {
    const plan = planVocabSwitch({
      input: 'abc',
      oldTokenizer: oldSimple(),
      newTokenizer: newSame(),
      consumedIds: [],
      suffixCandidates: ['d'],
    });
    assert.equal(plan.mode, 'seamless');
    assert.equal(plan.currentBoundary, 0);
    assert.equal(plan.fallbackLength, 0);
    assert.deepEqual(plan.continuation.confirmedConsumedIds, []);
    // Whole input "abc" under rules [a,b] -> symbols [ab, c] -> ids [12, 13].
    assert.deepEqual(plan.continuation.newTailIds, [12, 13]);
  });

  test('invalid tokenizer arguments raise SwitchError', () => {
    assert.throws(
      () =>
        planVocabSwitch({
          input: 'abc',
          oldTokenizer: {},
          newTokenizer: newSame(),
          consumedIds: [],
        }),
      (err) => err instanceof SwitchError && err.code === 'INVALID_TOKENIZER',
    );
  });
});

describe('planVocabSwitch — replay and shortest fallback', () => {
  test('id mismatch plus candidate-triggered cascade: full fallback and offending suffix', () => {
    // Old model consumed "ab" as one token id 12 (boundary k=2).
    const oldT = new MergeTokenizer({
      name: 'old',
      rules: [['a', 'b']],
      vocab: { a: 10, b: 11, ab: 12 },
    });
    // New rules never merge standalone "ab" the same way; but candidate "d"
    // triggers c+d then b+cd, producing "bcd" which straddles boundary 2.
    const newT = new MergeTokenizer({
      name: 'new',
      rules: [['c', 'd'], ['b', 'cd']],
      vocab: { a: 1, b: 2, c: 3, d: 4, cd: 20, bcd: 30 },
    });

    const plan = planVocabSwitch({
      input: 'abc',
      oldTokenizer: oldT,
      newTokenizer: newT,
      consumedIds: [12],
      suffixCandidates: ['x', 'd', 'e'],
    });

    assert.equal(plan.mode, 'replay');
    assert.equal(plan.requiresReplay, true);
    assert.equal(plan.boundary, 0);
    assert.equal(plan.fallbackLength, 2); // only old edge below k is 0
    assert.equal(plan.replay.shortest, true);
    assert.deepEqual(plan.replay.retainedIds, []);
    assert.deepEqual(plan.replay.rolledBackConsumedIds, [12]);
    assert.deepEqual(plan.replay.replayIds, [1, 2, 3]); // new tokenization of "abc"

    // ID compatibility failed at index 0: expected old id 12, new gives id 1 for "a".
    assert.equal(plan.idCompatibility.match, false);
    assert.deepEqual(plan.idCompatibility.firstMismatch, {
      index: 0,
      expected: 12,
      actual: 1,
    });

    // The second candidate ("d") is the one that makes the current boundary unsafe.
    const offender = plan.currentBoundarySafety.offendingSuffix;
    assert.equal(offender.source, 'candidate');
    assert.equal(offender.index, 1);
    assert.equal(offender.text, 'd');
    assert.deepEqual(offender.bytes, [100]);
    assert.deepEqual(offender.crossing, { start: 1, end: 4, bytes: [98, 99, 100] });

    assert.equal(plan.currentBoundarySafety.offenders.length, 1);
    assert.match(plan.warnings.join(' '), /id sequence/);
  });

  test('partial rollback to the nearest compatible old token edge (shortest fallback)', () => {
    // Old tokenization of "abc": [a(id10), bc(id20)]; consumed ids [10,20], k=3.
    const oldT = new MergeTokenizer({
      name: 'old',
      rules: [['b', 'c']],
      vocab: { a: 10, b: 11, c: 12, bc: 20 },
    });
    // New vocab keeps id 10 for "a"; new rule [c,d] only fires once candidate d
    // arrives and its "cd" token straddles k=3.
    const newT = new MergeTokenizer({
      name: 'new',
      rules: [['c', 'd']],
      vocab: { a: 10, b: 11, c: 12, d: 13, cd: 21 },
    });

    const plan = planVocabSwitch({
      input: 'abc',
      oldTokenizer: oldT,
      newTokenizer: newT,
      consumedIds: [10, 20],
      suffixCandidates: ['d'],
    });

    assert.equal(plan.mode, 'replay');
    assert.equal(plan.currentBoundary, 3);
    // Edge after old token "a" is offset 1: prefix "a" reproduces [10] and the
    // boundary is stable for every candidate. Rolling back the "bc" token is
    // 2 bytes — shorter than the full 3-byte rollback to offset 0.
    assert.equal(plan.boundary, 1);
    assert.equal(plan.fallbackLength, 2);
    assert.deepEqual(plan.replay.retainedIds, [10]);
    assert.deepEqual(plan.replay.rolledBackConsumedIds, [20]);
    assert.deepEqual(plan.replay.replayIds, [11, 12]); // re-tokenized "bc"
    assert.equal(plan.currentBoundarySafety.offendingSuffix.text, 'd');

    // The walk evaluates the nearest edge first (m=1 -> b=1) then b=0; both
    // are feasible, but the planner selects the largest feasible boundary so
    // the fallback length is minimal (2 bytes instead of 3).
    const feasibleBoundaries = plan.replay.edgeEvaluations
      .filter((e) => e.feasible)
      .map((e) => e.boundary);
    assert.deepEqual(feasibleBoundaries, [1, 0]);
    assert.equal(plan.replay.boundary, 1);
    assert.equal(plan.fallbackLength, 2);
    assert.equal(
      Math.min(...plan.replay.edgeEvaluations.filter((e) => e.feasible).map((e) => 3 - e.boundary)),
      plan.fallbackLength,
    );
  });

  test('id agreement alone is insufficient: future cross-boundary merge forces replay', () => {
    const oldT = new MergeTokenizer({
      name: 'old',
      rules: [['b', 'c']],
      vocab: { a: 10, b: 11, c: 12, bc: 20 },
    });
    // Rule order matters: [c,d] then [b,cd] then [b,c]. On the closed consumed
    // prefix "abc" the last rule yields [a,bc] == consumed ids [10,20]. But with
    // candidate "d", the higher-priority cascade rewrites across boundary k=3.
    const newT = new MergeTokenizer({
      name: 'new',
      rules: [['c', 'd'], ['b', 'cd'], ['b', 'c']],
      vocab: { a: 10, b: 11, c: 12, d: 13, cd: 21, bc: 20, bcd: 30 },
    });

    const idPlan = newT.encodeDetailed('abc');
    assert.deepEqual(idPlan.ids, [10, 20]); // condition 1 holds on consumed bytes

    const plan = planVocabSwitch({
      input: 'abc',
      oldTokenizer: oldT,
      newTokenizer: newT,
      consumedIds: [10, 20],
      suffixCandidates: ['x', 'd', 'e'],
    });

    assert.equal(plan.idCompatibility.match, true);
    assert.equal(plan.currentBoundarySafety.safe, false);
    assert.equal(plan.mode, 'replay');
    assert.equal(plan.fallbackLength, 2); // roll back old token "bc"
    assert.equal(plan.boundary, 1);
    assert.deepEqual(plan.replay.retainedIds, [10]);
    assert.deepEqual(plan.replay.replayIds, [20]); // standalone "bc" -> bc id 20
    assert.equal(plan.currentBoundarySafety.offendingSuffix.index, 1);
    assert.equal(plan.currentBoundarySafety.offendingSuffix.text, 'd');
  });

  test('id mismatch with a safe boundary still requires replay (no offending suffix)', () => {
    const oldT = new MergeTokenizer({
      name: 'old',
      rules: [['a', 'b']],
      vocab: { a: 10, b: 11, ab: 12 },
    });
    const newT = new MergeTokenizer({
      name: 'new',
      rules: [['x', 'y']],
      vocab: { a: 1, b: 2, c: 3 },
    });

    const plan = planVocabSwitch({
      input: 'abc',
      oldTokenizer: oldT,
      newTokenizer: newT,
      consumedIds: [12],
      suffixCandidates: ['z'],
    });

    assert.equal(plan.idCompatibility.match, false);
    assert.equal(plan.currentBoundarySafety.safe, true);
    assert.equal(plan.currentBoundarySafety.offendingSuffix, null);
    assert.equal(plan.mode, 'replay');
    assert.equal(plan.fallbackLength, 2);
    assert.deepEqual(plan.replay.replayIds, [1, 2, 3]);
  });

  test('multiple offending candidates are all listed; first is reported', () => {
    // Consumed prefix is all of "abc" (k=3), so candidate "d" makes the [c,d]
    // token span [2,4) straddle the current boundary offset 3.
    const oldT = new MergeTokenizer({
      rules: [],
      vocab: { abc: 99 },
    });
    const newT = new MergeTokenizer({
      rules: [['c', 'd']],
      vocab: { a: 1, b: 2, c: 3, d: 4, cd: 21 },
    });
    const plan = planVocabSwitch({
      input: 'abc',
      oldTokenizer: oldT,
      newTokenizer: newT,
      consumedIds: [99],
      suffixCandidates: ['d', new Uint8Array([100])],
    });
    assert.equal(plan.currentBoundarySafety.offenders.length, 2);
    assert.equal(plan.currentBoundarySafety.offendingSuffix.index, 0);
    assert.equal(plan.currentBoundarySafety.offendingSuffix.text, 'd');
  });

  test('the already-received tail can itself be the offending suffix (raw bytes)', () => {
    // B = UTF-8 "éx": [195,169,120]; consumed prefix is the two bytes of "é"
    // (old id 7). New rules give [169,120] HIGHER priority than [195,169], so
    // the current tail byte "x" merges across the consumed boundary k=2.
    const oldT = new MergeTokenizer({
      rules: [[[195], [169]]],
      vocab: [[[195, 169], 7]],
    });
    const newT = new MergeTokenizer({
      rules: [[[169], [120]], [[195], [169]]],
      vocab: [
        [[195], 1],
        [[169], 2],
        [[120], 9],
        [[195, 169], 7],
        [[169, 120], 8],
      ],
    });

    const plan = planVocabSwitch({
      input: [195, 169, 120],
      oldTokenizer: oldT,
      newTokenizer: newT,
      consumedIds: [7],
    });

    assert.equal(plan.idCompatibility.match, true); // closed "é" -> id 7
    assert.equal(plan.currentBoundarySafety.safe, false);
    const offender = plan.currentBoundarySafety.offendingSuffix;
    assert.equal(offender.source, 'current-tail');
    assert.equal(offender.index, null);
    assert.deepEqual(offender.bytes, [120]);
    assert.equal(offender.text, 'x');

    // Forward earliest-safe scan reaches the end of the known input (offset 3),
    // where the crossing merge is fully internal to the committed bytes.
    assert.equal(plan.earliestSafeBoundary.boundary, 3);

    // Shortest rollback edge is 0 (the only older consumed-token edge): replay
    // all 2 consumed bytes under the new vocab -> [byte 195 => 1, [169,120] => 8].
    assert.equal(plan.mode, 'replay');
    assert.equal(plan.boundary, 0);
    assert.equal(plan.fallbackLength, 2);
    assert.deepEqual(plan.replay.replayIds, [1, 8]);
  });

  test('plan is plain JSON-serializable and deterministic', () => {
    const request = {
      input: 'abc',
      oldTokenizer: oldSimple(),
      newTokenizer: newSame(),
      consumedIds: [12],
      suffixCandidates: ['d'],
    };
    const a = planVocabSwitch(request);
    const b = planVocabSwitch(request);
    assert.doesNotThrow(() => JSON.stringify(a));
    assert.deepEqual(JSON.parse(JSON.stringify(a)), JSON.parse(JSON.stringify(b)));
  });
});

describe('boundary safety primitives', () => {
  test('analyzeSuffixCandidates marks exactly the crossing checks', () => {
    const analysis = analyzeSuffixCandidates({
      input: 'abc',
      rules: [['c', 'd']],
      boundary: 3,
      suffixCandidates: ['x', 'd'],
    });
    assert.equal(analysis.safe, false);
    assert.equal(analysis.checks.length, 3);
    assert.deepEqual(
      analysis.checks.map((c) => c.kind),
      ['base', 'candidate', 'candidate'],
    );
    assert.equal(analysis.checks[0].crossed, false); // base "abc", boundary at end
    assert.equal(analysis.checks[1].crossed, false); // "abcx"
    assert.equal(analysis.checks[2].crossed, true); // "abcd": cd straddles offset 3
    assert.deepEqual(analysis.checks[2].crossing, { start: 2, end: 4, bytes: [99, 100] });
  });

  test('findEarliestSafeBoundary scans offsets in increasing order', () => {
    // Token "bc" spans [1,3): only offset 2 lies strictly inside it.
    const first = findEarliestSafeBoundary({
      input: 'abc',
      rules: [['b', 'c']],
      suffixCandidates: [],
      minBoundary: 1,
      maxBoundary: 3,
    });
    assert.equal(first.boundary, 1); // boundary at the token's start edge

    const lastOnly = findEarliestSafeBoundary({
      input: 'abc',
      rules: [['b', 'c']],
      suffixCandidates: [],
      minBoundary: 2,
      maxBoundary: 3,
    });
    assert.equal(lastOnly.boundary, 3); // offset 2 crossed, end edge safe

    const none = findEarliestSafeBoundary({
      input: 'abc',
      rules: [['b', 'c']],
      suffixCandidates: [],
      minBoundary: 2,
      maxBoundary: 2,
    });
    assert.equal(none, null);
  });

  test('cascade crossing can make a middle range unsafe while an early edge is safe', () => {
    const result = findEarliestSafeBoundary({
      input: 'abc',
      rules: [['c', 'd'], ['b', 'cd']],
      suffixCandidates: ['d'],
      minBoundary: 1,
      maxBoundary: 3,
    });
    // Extension "abcd" -> [a, bcd] spanning [1,4): offset 1 is the start edge
    // (safe), offsets 2 and 3 are inside the span (unsafe).
    assert.equal(result.boundary, 1);
  });

  test('brute-force invariant: reported fallback is the shortest feasible old-token edge', () => {
    // Fixture from the partial-rollback scenario, re-derived independently.
    const oldT = new MergeTokenizer({
      rules: [['b', 'c']],
      vocab: { a: 10, b: 11, c: 12, bc: 20 },
    });
    const newT = new MergeTokenizer({
      rules: [['c', 'd']],
      vocab: { a: 10, b: 11, c: 12, d: 13, cd: 21 },
    });
    const input = 'abc';
    const consumedIds = [10, 20];
    const candidates = ['d'];
    const plan = planVocabSwitch({
      input,
      oldTokenizer: oldT,
      newTokenizer: newT,
      consumedIds,
      suffixCandidates: candidates,
    });

    // Independently enumerate every old consumed-token edge.
    const edges = [0];
    for (const id of consumedIds) edges.push(edges[edges.length - 1] + oldT.bytesOfId(id).length);
    let shortest = null;
    for (let m = 0; m < consumedIds.length; m += 1) {
      const b = edges[m];
      const retained = consumedIds.slice(0, m);
      const enc = newT.encodeOrNull(Buffer.from(input, 'utf8').slice(0, b).toString('utf8'));
      const prefixOk = Array.isArray(enc) && JSON.stringify(enc) === JSON.stringify(retained);
      const safety = analyzeSuffixCandidates({
        input,
        rules: newT.rules,
        boundary: b,
        suffixCandidates: candidates,
      });
      if (prefixOk && safety.safe) {
        const length = edges[consumedIds.length] - b;
        if (shortest === null || length < shortest.length) shortest = { b, length };
      }
    }
    assert.deepEqual(shortest, { b: 1, length: 2 });
    assert.equal(plan.replay.boundary, shortest.b);
    assert.equal(plan.fallbackLength, shortest.length);
  });
});

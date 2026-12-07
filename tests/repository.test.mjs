import { test } from 'node:test';
import assert from 'node:assert/strict';
import { Repository, summarize, rootDigestForParts, verifyQueryProof } from '../src/index.js';

const toBigIntArray = (values) => values.map((value) => (typeof value === 'bigint' ? value : BigInt(value)));

function assertLogicalValues(repo, id, expected) {
  const isVersion = repo.listVersions().some((version) => version.id === id);
  const actual = isVersion
    ? repo.getLogicalValues(id)
    : repo.getSegmentLogicalValues(id);
  assert.deepEqual(actual.map((value) => value.toString()), expected.map(String));
}

test('creates fixed chunks, deterministic root digests, and shares identical chunks', () => {
  const repo = new Repository({ chunkSize: 2 });
  const values = [1, 2, 3, 4, 5];
  const v1 = repo.createVersion(values, { id: 'v1' });

  assert.equal(v1.id, 'v1');
  assert.equal(v1.length, 5);
  assert.equal(v1.parts.length, 3);
  assert.deepEqual(v1.parts.map((part) => part.chunk.length), [64, 64, 64]);
  assert.equal(v1.parts[0].orientation, 'forward');
  assert.match(v1.rootDigest, /^[a-f0-9]{64}$/);
  assert.equal(v1.rootDigest, rootDigestForParts(v1.parts));

  const query = repo.queryVersion('v1');
  assert.deepEqual(query.summary, summarize(values));
  assert.equal(query.proof.traversal.length, 3);
  assert.equal(query.proof.rootDigest, v1.rootDigest);

  // The first two samples form the same content-addressed chunk as a new
  // two-sample version, so the chunk is shared rather than copied.
  const v2 = repo.createVersion([1, 2], { id: 'v2' });
  assert.equal(v2.parts[0].chunk, v1.parts[0].chunk);
  assert.equal(repo.publicChunkChecksums().length, 3);
  assert.equal(repo.getChunk(v1.parts[0].chunk).length, 2);
});

test('queries old versions unchanged after cutting and creating a new version', () => {
  const repo = new Repository({ chunkSize: 3 });
  const values = [1, -2, 3, 4, -5, 6, 7];
  repo.createVersion(values, { id: 'old' });
  const before = repo.queryVersion('old');
  const beforeProof = structuredClone(before.proof);

  const cut = repo.cutVersion('old', 2, 6, {
    segmentId: 'cut-2-6',
    versionId: 'old-minus-cut',
  });

  assert.equal(cut.segment.id, 'cut-2-6');
  assert.equal(cut.segment.length, 4);
  assert.deepEqual(repo.querySegment('cut-2-6').summary, summarize(values.slice(2, 6)));
  assert.deepEqual(repo.queryVersion('old-minus-cut').summary, summarize([1, -2, 7]));

  const after = repo.queryVersion('old');
  assert.deepEqual(after.summary, before.summary);
  assert.deepEqual(after.proof, beforeProof);
  assertLogicalValues(repo, 'old', values);
  assertLogicalValues(repo, 'old-minus-cut', [1, -2, 7]);
  assertLogicalValues(repo, 'cut-2-6', values.slice(2, 6));
});

test('inserts samples at arbitrary positions, including boundaries and ends', () => {
  const repo = new Repository({ chunkSize: 3 });
  const values = [1, -2, 3, 4, -5, 6];
  repo.createVersion(values, { id: 'base' });

  const middle = repo.insertValues('base', 2, [9, 9], { id: 'insert-middle' });
  assertLogicalValues(repo, 'insert-middle', [1, -2, 9, 9, 3, 4, -5, 6]);
  assert.deepEqual(repo.queryVersion('insert-middle').summary,
    summarize([1, -2, 9, 9, 3, 4, -5, 6]));

  const atStart = repo.insertValues('base', 0, [-10], { id: 'insert-start' });
  assertLogicalValues(repo, 'insert-start', [-10, ...values]);

  const atEnd = repo.insertValues('base', values.length, [100], { id: 'insert-end' });
  assertLogicalValues(repo, 'insert-end', [...values, 100]);

  // Inserting inside a chunk splits that chunk; total logical length is exact.
  const splitInsert = repo.insertValues('base', 1, [42], { id: 'insert-inside-chunk' });
  assert.equal(splitInsert.length, values.length + 1);
  assertLogicalValues(repo, 'insert-inside-chunk', [1, 42, -2, 3, 4, -5, 6]);
  assert.equal(repo.queryVersion('base').version.parts.length, 2);
});

test('splices a cut segment forward and reversed at arbitrary target positions', () => {
  const repo = new Repository({ chunkSize: 2 });
  const source = [2, -100, 2, -100, 2];
  repo.createVersion(source, { id: 'source' });
  const targetValues = [0, 0, 0];
  repo.createVersion(targetValues, { id: 'target' });

  const cut = repo.cutSegment('source', 1, 4, { segmentId: 'tie-segment' });
  assertLogicalValues(repo, 'tie-segment', [-100, 2, -100]);

  const forwardAtOne = repo.spliceSegment('target', 1, 'tie-segment', {
    orientation: 'forward',
    id: 'forward-at-one',
  });
  assertLogicalValues(repo, 'forward-at-one', [0, -100, 2, -100, 0, 0]);
  assert.deepEqual(repo.queryVersion('forward-at-one').summary,
    summarize([0, -100, 2, -100, 0, 0]));

  const reversedAtZero = repo.spliceSegment('target', 0, 'tie-segment', {
    orientation: 'reverse',
    id: 'reverse-at-zero',
  });
  const expectedReversed = [-100, 2, -100].reverse().concat(targetValues);
  assertLogicalValues(repo, 'reverse-at-zero', expectedReversed);
  assert.deepEqual(repo.queryVersion('reverse-at-zero').summary, summarize(expectedReversed));

  // The reversed tied segment is symmetric here; the tied sample moves to
  // coordinate 1 because the segment is inserted before the three zero samples.
  const reversedQuery = repo.queryVersion('reverse-at-zero').summary;
  assert.deepEqual(reversedQuery.best, { sum: 2n, start: 1, end: 2, length: 1 });

  const reversedAtEnd = repo.spliceSegment('target', targetValues.length, 'tie-segment', {
    orientation: 'reverse',
    id: 'reverse-at-end',
  });
  assertLogicalValues(repo, 'reverse-at-end', [...targetValues, ...[-100, 2, -100].reverse()]);

  // The segment's original chunk checksums are still referenced by the new parts.
  const segmentChecksums = new Set(cut.segment.parts.map((part) => part.chunk));
  const usedChecksums = new Set(reversedAtZero.parts.map((part) => part.chunk));
  for (const checksum of segmentChecksums) assert.ok(usedChecksums.has(checksum));
});

test('moveSegment performs cut, source removal, and reverse splice in one workflow', () => {
  const repo = new Repository({ chunkSize: 4 });
  const sourceValues = [10, 20, -1, 30, 40, -2];
  const targetValues = [7, 8];
  repo.createVersion(sourceValues, { id: 'src' });
  repo.createVersion(targetValues, { id: 'dst' });

  const result = repo.moveSegment({
    sourceVersionId: 'src',
    start: 1,
    end: 5,
    targetVersionId: 'dst',
    at: 1,
    orientation: 'reverse',
    segmentId: 'moved',
    cutVersionId: 'src-without',
    newTargetVersionId: 'dst-with-moved',
  });

  assertLogicalValues(repo, 'src', sourceValues);
  assertLogicalValues(repo, 'src-without', [10, -2]);
  const moved = sourceValues.slice(1, 5);
  const expectedTarget = [7, ...[...moved].reverse(), 8];
  assertLogicalValues(repo, 'dst-with-moved', expectedTarget);
  assert.deepEqual(result.targetVersion.rootDigest,
    repo.getVersion('dst-with-moved').rootDigest);
  assert.deepEqual(repo.queryVersion('dst-with-moved').summary, summarize(expectedTarget));
});

test('rejects invalid ranges, positions, orientations, and duplicate ids', () => {
  const repo = new Repository({ chunkSize: 2 });
  repo.createVersion([1, 2, 3], { id: 'v' });

  assert.throws(() => repo.cutSegment('v', 2, 1), /non-empty/);
  assert.throws(() => repo.cutSegment('v', -1, 2), /start/);
  assert.throws(() => repo.cutSegment('v', 0, 4), /end/);
  assert.throws(() => repo.insertValues('v', 4, [1]), /insertion/);
  assert.throws(() => repo.spliceSegment('v', 0, 'missing'), /unknown segment/);
  assert.throws(() => repo.spliceSegment('v', 0, 'seg', { orientation: 'sideways' }), /orientation/);
  assert.throws(() => repo.createVersion([1], { id: 'v' }), /already exists/);
  assert.throws(() => new Repository({ chunkSize: 0 }), /chunkSize/);
});

test('large synthetic interleaving preserves exact logical sequences and summaries', () => {
  const repo = new Repository({ chunkSize: 3 });
  const aValues = [5, -10, 7, 7, -3, 8, 1, -2, 9];
  const bValues = [100, -4, 2, 2, -1];
  repo.createVersion(aValues, { id: 'A' });
  repo.createVersion(bValues, { id: 'B' });

  const firstCut = repo.cutVersion('A', 2, 7, {
    segmentId: 'A-cut',
    versionId: 'A1',
  });
  // A-cut = indices 2..6: [7, 7, -3, 8, 1]
  assertLogicalValues(repo, 'A-cut', aValues.slice(2, 7));
  assertLogicalValues(repo, 'A1', [...aValues.slice(0, 2), ...aValues.slice(7)]);

  const b1 = repo.spliceSegment('B', 2, 'A-cut', {
    orientation: 'reverse',
    id: 'B1',
  });
  const aCutReversed = [...aValues.slice(2, 7)].reverse();
  const expectedB1 = [...bValues.slice(0, 2), ...aCutReversed, ...bValues.slice(2)];
  assertLogicalValues(repo, 'B1', expectedB1);

  const b2 = repo.insertValues('B1', 4, [1000, -1000], { id: 'B2' });
  const expectedB2 = [
    ...expectedB1.slice(0, 4),
    1000, -1000,
    ...expectedB1.slice(4),
  ];
  assertLogicalValues(repo, 'B2', expectedB2);

  const secondCut = repo.cutVersion('B2', 3, 12, {
    segmentId: 'B2-cut',
    versionId: 'B3',
  });
  assertLogicalValues(repo, 'B2-cut', expectedB2.slice(3, 12));
  assertLogicalValues(repo, 'B3', [...expectedB2.slice(0, 3), ...expectedB2.slice(12)]);

  const a2 = repo.spliceSegment('A1', repo.getVersion('A1').length, 'B2-cut', {
    orientation: 'forward',
    id: 'A2',
  });
  const expectedA2 = [
    ...aValues.slice(0, 2),
    ...aValues.slice(7),
    ...expectedB2.slice(3, 12),
  ];
  assertLogicalValues(repo, 'A2', expectedA2);

  for (const [id, expected] of [
    ['A', aValues],
    ['A1', [...aValues.slice(0, 2), ...aValues.slice(7)]],
    ['B', bValues],
    ['B1', expectedB1],
    ['B2', expectedB2],
    ['B3', [...expectedB2.slice(0, 3), ...expectedB2.slice(12)]],
    ['A2', expectedA2],
  ]) {
    const query = repo.queryVersion(id);
    assert.deepEqual(query.summary, summarize(expected), `summary mismatch for ${id}`);
    assert.equal(query.proof.traversal.length, repo.getVersion(id).parts.length);
  }

  // Every version remains independently queryable and its proof verifies.
  for (const id of ['A', 'A1', 'B', 'B1', 'B2', 'B3', 'A2']) {
    const query = repo.queryVersion(id);
    const verification = verifyQueryProof(
      JSON.parse(JSON.stringify(query.proof)),
      {
        rootDigest: query.proof.rootDigest,
        chunkChecksums: repo.publicChunkChecksums(id),
      },
    );
    assert.equal(verification.ok, true, `${id}: ${verification.errors.join('; ')}`);
  }
});

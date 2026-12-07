import { test } from 'node:test';
import assert from 'node:assert/strict';
import { Repository, verifyQueryProof } from '../src/index.js';

function issuedProof() {
  const repo = new Repository({ chunkSize: 2 });
  const values = [5, -100, 2, -100, 5, 4];
  repo.createVersion(values, { id: 'proof-version' });
  const query = repo.queryVersion('proof-version');
  return {
    repo,
    query,
    proof: JSON.parse(JSON.stringify(query.proof)),
    anchors: {
      rootDigest: query.proof.rootDigest,
      chunkChecksums: repo.publicChunkChecksums('proof-version'),
    },
  };
}

test('independent reader verifies a JSON-serialized credential from root and block checksums', () => {
  const { query, proof, anchors } = issuedProof();
  const verification = verifyQueryProof(proof, anchors);

  assert.equal(verification.ok, true, verification.errors.join('\n'));
  assert.equal(verification.verifiedChunkCount, proof.traversal.length);
  assert.equal(verification.recomputedRootDigest, proof.rootDigest);
  assert.deepEqual(verification.result, query.summary);

  // The credential carries chunk profiles, not the repository's raw sample arrays.
  for (const item of proof.traversal) {
    assert.equal(item.format, undefined);
    assert.equal(item.chunkSummary.format, 'integer-chunk-profile/v1');
    assert.equal('values' in item.chunkSummary, false);
    assert.match(item.chunkChecksum, /^[a-f0-9]{64}$/);
    assert.equal(item.chunkSummary.checksum, item.chunkChecksum);
  }
});

test('verifies an empty version credential with an empty published checksum set', () => {
  const repo = new Repository();
  repo.createVersion([], { id: 'empty' });
  const query = repo.queryVersion('empty');
  const proof = JSON.parse(JSON.stringify(query.proof));

  const verification = verifyQueryProof(proof, {
    rootDigest: query.proof.rootDigest,
    chunkChecksums: [],
  });
  assert.equal(verification.ok, true, verification.errors.join('\n'));
  assert.deepEqual(verification.result, { length: 0, sum: 0n, best: null });
  assert.deepEqual(verification.resultJSON, { length: 0, sum: '0', best: null });
});

test('rejects a credential whose claimed result was altered', () => {
  const { proof, anchors } = issuedProof();
  const tampered = structuredClone(proof);
  tampered.result.best.sum = (BigInt(tampered.result.best.sum) + 1n).toString();

  const verification = verifyQueryProof(tampered, anchors);
  assert.equal(verification.ok, false);
  assert.match(verification.errors.join('; '), /recomputed query result/);
});

test('rejects an altered chunk summary even if the claimed result is left unchanged', () => {
  const { proof, anchors } = issuedProof();
  const tampered = structuredClone(proof);
  tampered.traversal[0].chunkSummary.forward.best.sum = '999999';

  const verification = verifyQueryProof(tampered, anchors);
  assert.equal(verification.ok, false);
  const message = verification.errors.join('; ');
  assert.match(message, /block checksum does not authenticate/);
  assert.match(message, /recomputed query result/);
});

test('rejects wrong root digest and unpublished block checksums', () => {
  const { proof, anchors } = issuedProof();

  const wrongRoot = verifyQueryProof(proof, {
    ...anchors,
    rootDigest: '0'.repeat(64),
  });
  assert.equal(wrongRoot.ok, false);
  assert.match(wrongRoot.errors.join('; '), /published version root digest/);

  const unknownBlock = verifyQueryProof(proof, {
    rootDigest: proof.rootDigest,
    chunkChecksums: [`a${'0'.repeat(63)}`],
  });
  assert.equal(unknownBlock.ok, false);
  assert.match(unknownBlock.errors.join('; '), /published block checksums/);

  const missingAnchors = verifyQueryProof(proof, {});
  assert.equal(missingAnchors.ok, false);
  assert.match(missingAnchors.errors.join('; '), /chunkChecksums/);
});

test('rejects reordered traversal because root commitment is order-sensitive', () => {
  const { proof, anchors } = issuedProof();
  assert.ok(proof.traversal.length >= 2);
  const reordered = structuredClone(proof);
  [reordered.traversal[0], reordered.traversal[1]] = [
    reordered.traversal[1],
    reordered.traversal[0],
  ];

  const verification = verifyQueryProof(reordered, anchors);
  assert.equal(verification.ok, false);
  assert.match(verification.errors.join('; '), /root/);
});

test('verifies reversed spliced credentials and reports the reversal tie winner', () => {
  const repo = new Repository({ chunkSize: 2 });
  const source = [5, -100, -100, 5, -100];
  repo.createVersion(source, { id: 'tie-source' });
  const cut = repo.cutSegment('tie-source', 0, source.length, { segmentId: 'whole' });
  repo.createVersion([0], { id: 'target' });
  const reversed = repo.spliceSegment('target', 1, cut.segment.id, {
    orientation: 'reverse',
    id: 'tie-reversed',
  });

  const query = repo.queryVersion('tie-reversed');
  // Target [0] at start, then reversed source [-100, 5, -100, -100, 5].
  // The best sum is 5; earliest start in this version is index 2 (the first
  // reversed tied sample from original index 3).
  assert.deepEqual(query.summary.best, { sum: 5n, start: 2, end: 3, length: 1 });

  const proof = JSON.parse(JSON.stringify(query.proof));
  const verification = verifyQueryProof(proof, {
    rootDigest: reversed.rootDigest,
    chunkChecksums: repo.publicChunkChecksums('tie-reversed'),
  });
  assert.equal(verification.ok, true, verification.errors.join('\n'));
});

test('accepts checksum anchors supplied as a Set or Map', () => {
  const { proof, anchors } = issuedProof();
  const asSet = verifyQueryProof(proof, {
    rootDigest: anchors.rootDigest,
    chunkChecksums: new Set(anchors.chunkChecksums),
  });
  assert.equal(asSet.ok, true, asSet.errors.join('\n'));

  const asMap = verifyQueryProof(proof, {
    rootDigest: anchors.rootDigest,
    chunkChecksums: new Map(anchors.chunkChecksums.map((checksum) => [checksum, true])),
  });
  assert.equal(asMap.ok, true, asMap.errors.join('\n'));
});

import { test } from 'node:test';
import assert from 'node:assert/strict';
import { Repository, bruteForceSummary, verifyQueryProof } from '../src/index.js';

function mulberry32(seed) {
  return function random() {
    let t = seed += 0x6D2B79F5;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function assertLogicalModel(repo, id, expected) {
  const actual = repo.getLogicalValues(id).map((value) => value.toString());
  assert.deepEqual(actual, expected.map((value) => BigInt(value).toString()));
}

test('randomized interleaved insert/cut/reverse-splice operations match a reference model', () => {
  for (const seed of [1, 7, 20261208]) {
    const rng = mulberry32(seed);
    const repo = new Repository({ chunkSize: 1 + Math.floor(rng() * 5) });
    const models = new Map();
    const rootDigests = new Map();
    const segmentModels = new Map();
    let operationCounter = 0;
    let segmentCounter = 0;

    const randomInt = (exclusiveMax) => Math.floor(rng() * exclusiveMax);
    const randomSamples = (length) => Array.from({ length }, () => randomInt(11) - 5);
    const uniqueId = (prefix) => `${prefix}-${seed}-${operationCounter++}`;

    function addModelVersion(id, values) {
      repo.createVersion(values, { id });
      models.set(id, values.slice());
      rootDigests.set(id, repo.getVersion(id).rootDigest);
    }

    addModelVersion('A', randomSamples(12));
    addModelVersion('B', randomSamples(10));

    for (let step = 0; step < 24; step += 1) {
      const versionIds = [...models.keys()];
      const nonEmptyIds = versionIds.filter((id) => models.get(id).length > 0);
      const operation = nonEmptyIds.length === 0 ? 0 : randomInt(4);

      if (operation === 0) {
        const id = uniqueId('V');
        addModelVersion(id, randomSamples(randomInt(12) + 1));
      } else if (operation === 1) {
        const id = versionIds[randomInt(versionIds.length)];
        const model = models.get(id);
        const at = randomInt(model.length + 1);
        const values = randomSamples(randomInt(4) + 1);
        const newId = uniqueId('INSERT');
        repo.insertValues(id, at, values, { id: newId });
        models.set(newId, [...model.slice(0, at), ...values, ...model.slice(at)]);
        rootDigests.set(newId, repo.getVersion(newId).rootDigest);
      } else if (operation === 2) {
        const sourceId = nonEmptyIds[randomInt(nonEmptyIds.length)];
        const model = models.get(sourceId);
        const start = randomInt(model.length);
        const end = start + 1 + randomInt(model.length - start);
        const segmentId = `segment-${seed}-${segmentCounter++}`;
        const newId = uniqueId('CUT');
        const cut = repo.cutVersion(sourceId, start, end, {
          segmentId,
          versionId: newId,
        });
        models.set(newId, [...model.slice(0, start), ...model.slice(end)]);
        segmentModels.set(segmentId, model.slice(start, end));
        rootDigests.set(newId, cut.version.rootDigest);
      } else {
        if (segmentModels.size === 0) {
          const sourceId = nonEmptyIds[0];
          const model = models.get(sourceId);
          const start = 0;
          const end = model.length;
          const segmentId = `segment-${seed}-${segmentCounter++}`;
          const newId = uniqueId('CUT');
          repo.cutVersion(sourceId, start, end, { segmentId, versionId: newId });
          models.set(newId, []);
          segmentModels.set(segmentId, model.slice());
          rootDigests.set(newId, repo.getVersion(newId).rootDigest);
        }

        const targetId = versionIds[randomInt(versionIds.length)];
        const targetModel = models.get(targetId);
        const segmentId = [...segmentModels.keys()][randomInt(segmentModels.size)];
        const segmentModel = segmentModels.get(segmentId);
        const at = randomInt(targetModel.length + 1);
        const reverse = rng() < 0.5;
        const inserted = reverse ? [...segmentModel].reverse() : segmentModel;
        const newId = uniqueId('SPLICE');
        repo.spliceSegment(targetId, at, segmentId, {
          orientation: reverse ? 'reverse' : 'forward',
          id: newId,
        });
        models.set(newId, [
          ...targetModel.slice(0, at),
          ...inserted,
          ...targetModel.slice(at),
        ]);
        rootDigests.set(newId, repo.getVersion(newId).rootDigest);
      }

      // Check the newest version immediately against the reference model.
      const newestId = [...models.keys()].at(-1);
      assertLogicalModel(repo, newestId, models.get(newestId));
      const newestQuery = repo.queryVersion(newestId);
      assert.deepEqual(newestQuery.summary, bruteForceSummary(models.get(newestId)));
      const newestProof = verifyQueryProof(newestQuery.proof, {
        rootDigest: newestQuery.proof.rootDigest,
        chunkChecksums: repo.publicChunkChecksums(newestId),
      });
      assert.equal(newestProof.ok, true, `seed=${seed} step=${step}: ${newestProof.errors.join('; ')}`);
    }

    // After all interleavings, every old and new version still matches its
    // immutable reference sequence, root, summary, and verifiable credential.
    for (const [id, model] of models) {
      assertLogicalModel(repo, id, model);
      assert.equal(repo.getVersion(id).rootDigest, rootDigests.get(id));
      const query = repo.queryVersion(id);
      assert.deepEqual(query.summary, bruteForceSummary(model));
      const verification = verifyQueryProof(query.proof, {
        rootDigest: rootDigests.get(id),
        chunkChecksums: repo.publicChunkChecksums(id),
      });
      assert.equal(verification.ok, true, `seed=${seed} id=${id}: ${verification.errors.join('; ')}`);
    }
  }
});

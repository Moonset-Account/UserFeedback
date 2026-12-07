import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, writeFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { execFileSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { dirname } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const cli = join(here, '..', 'bin', 'release-check.mjs');

const schema = {
  registry: {
    u8: { kind: 'basic', name: 'u8', size: 1, align: 1 },
    u32: { kind: 'basic', name: 'u32', size: 4, align: 4 },
    Device: {
      kind: 'record',
      fields: [
        { name: 'id', type: 'u8', public: true },
        { name: 'slot', type: 'S', public: false },
        { name: 'seq', type: 'u8', public: true },
      ],
    },
  },
  secrets: { S: { candidates: ['u8', 'u32'] } },
  published: [],
  release: ['Device'],
  truth: { S: 'u32' },
};

async function withTempInput(extra = {}) {
  const dir = await mkdtemp(join(tmpdir(), 'release-check-'));
  const file = join(dir, 'schema.json');
  await writeFile(file, JSON.stringify({ ...schema, ...extra }), 'utf8');
  return { dir, file };
}

test('CLI exits 2 and emits a blocked decision JSON', async () => {
  const { dir, file } = await withTempInput();
  try {
    assert.throws(
      () => execFileSync(process.execPath, [cli, file], { encoding: 'utf8' }),
      (err) => {
        assert.equal(err.status, 2);
        const parsed = JSON.parse(err.stdout);
        assert.equal(parsed.status, 'blocked');
        assert.equal(parsed.determined[0].secret, 'S');
        return true;
      },
    );
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test('CLI exits 0 for an ambiguous (allowed) release', async () => {
  const { dir, file } = await withTempInput({
    secrets: {
      S: {
        candidates: ['u8', { kind: 'array', element: 'u8', length: 1 }],
      },
    },
    truth: { S: 'u8' },
  });
  try {
    const out = execFileSync(process.execPath, [cli, file], { encoding: 'utf8' });
    const parsed = JSON.parse(out);
    assert.equal(parsed.status, 'allowed');
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test('CLI exits 1 on malformed input', async () => {
  const dir = await mkdtemp(join(tmpdir(), 'release-check-'));
  const file = join(dir, 'broken.json');
  await writeFile(file, '{ not json', 'utf8');
  try {
    assert.throws(
      () => execFileSync(process.execPath, [cli, file], { encoding: 'utf8' }),
      (err) => err.status === 1,
    );
    assert.throws(
      () => execFileSync(process.execPath, [cli], { encoding: 'utf8' }),
      (err) => err.status === 1,
    );
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

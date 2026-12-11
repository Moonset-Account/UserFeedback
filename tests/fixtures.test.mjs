// 校验已提交的合成样例结构；样例由 tools/generate-fixtures.mjs 生成（npm run fixtures）。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile, stat } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { fingerprintOfJwk } from '../public/app/verify.js';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

async function readJson(rel) {
  try {
    return JSON.parse(await readFile(path.join(root, rel), 'utf8'));
  } catch (err) {
    throw new Error(`缺少合成样例 ${rel}，请先运行 npm run fixtures（${err.message}）`);
  }
}

test('样例含两把指纹不同的 P-256 在册钥（轮出/轮入）', async () => {
  const manifest = await readJson('public/data/manifest.json');
  assert.equal(manifest.keys.length, 2);
  const [a, b] = manifest.keys;
  assert.notEqual(a.fingerprint, b.fingerprint);
  assert.match(a.fingerprint, /^[A-Za-z0-9_-]{20,24}$/);
  assert.match(b.fingerprint, /^[A-Za-z0-9_-]{20,24}$/);
  assert.deepEqual(manifest.keys.map((k) => k.role).sort(), ['incoming', 'outgoing']);
});

test('三份便笺：机构/版次/编号重合，仅指纹不同', async () => {
  const { notes } = await readJson('public/data/notes.json');
  assert.equal(notes.length, 3);
  const outgoing = notes.find((n) => n.id === 'note-outgoing');
  const incoming = notes.find((n) => n.id === 'note-incoming');
  const tampered = notes.find((n) => n.id === 'note-tampered');
  assert.ok(outgoing && incoming && tampered);
  assert.equal(outgoing.institution, incoming.institution);
  assert.equal(outgoing.edition, incoming.edition);
  assert.equal(outgoing.messageNo, incoming.messageNo);
  assert.notEqual(outgoing.keyFingerprint, incoming.keyFingerprint);
  assert.notEqual(outgoing.body, tampered.body);
  assert.equal(tampered.signature, outgoing.signature);
});

test('两份公开验证资料各 2048 字节证书正文，指纹自洽', async () => {
  const manifest = await readJson('public/data/manifest.json');
  for (const key of manifest.keys) {
    const rel = `public/pub/${manifest.institution}/${key.fingerprint}.json`;
    const info = await stat(path.join(root, rel));
    assert.ok(info.size > 0);
    const pkg = await readJson(rel);
    assert.equal(await fingerprintOfJwk(pkg.jwk), key.fingerprint);
    assert.equal(pkg.keyFingerprint, key.fingerprint);
    assert.equal(pkg.institution, manifest.institution);
    const stripped = pkg.certificate.replace(/-/g, '+').replace(/_/g, '/');
    const certBytes = Buffer.from(stripped, 'base64').length;
    assert.equal(certBytes, 2048, `${key.role} 证书正文应为 2048 字节`);
    for (const forbidden of ['d', 'privateJwk', 'privateKey']) {
      assert.equal(forbidden in pkg, false, `公开资料不得含 ${forbidden}`);
    }
  }
});

test('内部发签资料不在 public/ 下', async () => {
  const internalPath = path.join(root, 'fixtures/internal/signing-material.json');
  const content = JSON.parse(await readFile(internalPath, 'utf8'));
  assert.ok(content.keys.every((k) => typeof k.privateJwk?.d === 'string'));
  await assert.rejects(stat(path.join(root, 'public/fixtures/internal/signing-material.json')));
  await assert.rejects(stat(path.join(root, 'public/internal/signing-material.json')));
});

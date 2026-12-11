// 核验核心：合法签名接纳、改文拒绝、指纹错配拒绝、密钥替换拒绝。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { verifyNote } from '../public/app/verify.js';
import { notePayload } from '../public/app/canonical.js';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

let loadCache = null;

async function load() {
  if (!loadCache) {
    loadCache = (async () => {
      const manifest = JSON.parse(await readFile(path.join(root, 'public/data/manifest.json'), 'utf8'));
      const { notes } = JSON.parse(await readFile(path.join(root, 'public/data/notes.json'), 'utf8'));
      const packages = new Map();
      for (const k of manifest.keys) {
        packages.set(
          k.fingerprint,
          JSON.parse(await readFile(path.join(root, `public/pub/${manifest.institution}/${k.fingerprint}.json`), 'utf8')),
        );
      }
      return { manifest, notes, packages };
    })();
  }
  return loadCache;
}

test('两机构各自真实签署的便笺都应接纳', async () => {
  const { notes, packages } = await load();
  const outgoing = notes.find((n) => n.id === 'note-outgoing');
  const incoming = notes.find((n) => n.id === 'note-incoming');
  assert.deepEqual(await verifyNote(outgoing, packages.get(outgoing.keyFingerprint)), {
    ok: true,
    payloadEncoding: 'utf-8',
    signatureEncoding: 'raw-r||s',
  });
  assert.equal((await verifyNote(incoming, packages.get(incoming.keyFingerprint))).ok, true);
});

test('旧钥签名配改文，即使机构/版次/编号一致也必须拒绝', async () => {
  const { notes, packages } = await load();
  const tampered = notes.find((n) => n.id === 'note-tampered');
  const original = notes.find((n) => n.id === 'note-outgoing');
  assert.equal(tampered.messageNo, original.messageNo);
  assert.equal(tampered.institution, original.institution);
  assert.equal(tampered.edition, original.edition);
  assert.equal(tampered.signature, original.signature, '样例保留了原签名');
  await assert.rejects(
    verifyNote(tampered, packages.get(tampered.keyFingerprint)),
    /签名与正文\/编号不符/,
  );
});

test('把新钥签名配到旧钥指纹下应拒绝', async () => {
  const { notes, packages } = await load();
  const incoming = notes.find((n) => n.id === 'note-incoming');
  const outgoingPkg = packages.get(notes.find((n) => n.id === 'note-outgoing').keyFingerprint);
  await assert.rejects(verifyNote(incoming, outgoingPkg), /指纹与验证资料不一致/);
});

test('验证资料公钥被替换时自检失败', async () => {
  const { notes, packages } = await load();
  const outgoing = notes.find((n) => n.id === 'note-outgoing');
  const pkg = packages.get(outgoing.keyFingerprint);
  const otherPkg = [...packages.values()].find((p) => p.keyFingerprint !== pkg.keyFingerprint);
  const forged = { ...pkg, jwk: otherPkg.jwk };
  await assert.rejects(verifyNote(outgoing, forged), /指纹不匹配/);
});

test('未知字段混入便笺应被白名单拒绝', async () => {
  const { notes, packages } = await load();
  const outgoing = notes.find((n) => n.id === 'note-outgoing');
  const polluted = { ...outgoing, extra: 'x' };
  await assert.rejects(verifyNote(polluted, packages.get(outgoing.keyFingerprint)), /未知字段/);
});

test('消息编号或正文任一变化都会改变签名载荷', async () => {
  const { notes } = await load();
  const outgoing = notes.find((n) => n.id === 'note-outgoing');
  const p1 = notePayload(outgoing);
  assert.notEqual(notePayload({ ...outgoing, messageNo: '10428' }), p1);
  assert.notEqual(notePayload({ ...outgoing, body: outgoing.body + '。' }), p1);
  assert.notEqual(notePayload({ ...outgoing, edition: '2026-spring' }), p1);
  assert.notEqual(notePayload({ ...outgoing, keyFingerprint: 'AAAAAAAAAAAAAAAAAAAAAA' }), p1, '指纹也绑定在签名里');
  assert.equal(notePayload({ ...outgoing }), p1, '同内容重复便笺载荷一致');
});

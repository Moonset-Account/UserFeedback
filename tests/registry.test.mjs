// 注册表测试：按指纹按需下载、缓存去重、证书字节核算与上限。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { KeyRegistry } from '../public/app/registry.js';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

async function readJson(rel) {
  return JSON.parse(await readFile(path.join(root, rel), 'utf8'));
}

function fileFetcher() {
  const calls = [];
  const fetchImpl = async (url) => {
    calls.push(url);
    const rel = url.replace(/^\/pub\//, 'public/pub/');
    try {
      const body = await readJson(rel);
      return { ok: true, status: 200, json: async () => body };
    } catch {
      return { ok: false, status: 404, json: async () => ({}) };
    }
  };
  return { fetchImpl, calls };
}

test('只请求便笺中实际出现的指纹，重复便笺只下载一次', async () => {
  const manifest = await readJson('public/data/manifest.json');
  const { notes } = await readJson('public/data/notes.json');
  const { fetchImpl, calls } = fileFetcher();
  const registry = new KeyRegistry({ fetchImpl });

  const outgoing = notes.find((n) => n.id === 'note-outgoing');
  const incoming = notes.find((n) => n.id === 'note-incoming');

  const p1 = registry.request(outgoing.institution, outgoing.keyFingerprint);
  const p2 = registry.request(outgoing.institution, outgoing.keyFingerprint);
  const p3 = registry.request(incoming.institution, incoming.keyFingerprint);
  await Promise.all([p1, p2, p3]);

  assert.equal(calls.length, 2, '两个不同指纹只应产生两次下载');
  assert.equal(registry.ledger.length, 2);
  for (const call of calls) {
    assert.match(call, new RegExp(`^/pub/${manifest.institution}/[A-Za-z0-9_-]+\\.json$`));
  }
  assert.equal(registry.totalCertificateBytes(), 4096, '两包证书正文合计 4096 字节');
});

test('不请求未在便笺中出现的指纹', async () => {
  const manifest = await readJson('public/data/manifest.json');
  const { notes } = await readJson('public/data/notes.json');
  const { fetchImpl, calls } = fileFetcher();
  const registry = new KeyRegistry({ fetchImpl });
  const outgoing = notes.find((n) => n.id === 'note-outgoing');
  await registry.request(outgoing.institution, outgoing.keyFingerprint);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].includes(outgoing.keyFingerprint), true);
  const other = manifest.keys.find((k) => k.fingerprint !== outgoing.keyFingerprint);
  assert.equal(calls.some((c) => c.includes(other.fingerprint)), false);
});

test('37 份含重复便笺的冷访问：下载次数等于去重指纹数，字节不超限', async () => {
  const manifest = await readJson('public/data/manifest.json');
  const { notes } = await readJson('public/data/notes.json');
  const seed = notes.filter((n) => n.id !== 'note-tampered');
  const cold = Array.from({ length: 37 }, (_, i) => ({ ...seed[i % seed.length], id: `cold-${i}` }));

  const { fetchImpl, calls } = fileFetcher();
  const registry = new KeyRegistry({ fetchImpl });
  await Promise.all(cold.map((n) => registry.request(n.institution, n.keyFingerprint)));

  const unique = new Set(cold.map((n) => `${n.institution}/${n.keyFingerprint}`));
  assert.equal(unique.size, 2);
  assert.equal(calls.length, 2);
  assert.equal(registry.totalCertificateBytes(), 4096);
  assert.ok(registry.totalCertificateBytes() <= 4096);
});

test('验证资料指纹与请求不符时拒绝采用', async () => {
  const manifest = await readJson('public/data/manifest.json');
  const [a, b] = manifest.keys;
  const fetchImpl = async () => ({
    ok: true,
    status: 200,
    json: async () => readJson(`public/pub/${manifest.institution}/${b.fingerprint}.json`),
  });
  const registry = new KeyRegistry({ fetchImpl });
  await assert.rejects(registry.request(manifest.institution, a.fingerprint), /不匹配/);
});

test('下载失败时给出可读错误且不缓存成功结果', async () => {
  const registry = new KeyRegistry({
    fetchImpl: async () => ({ ok: false, status: 404, json: async () => ({}) }),
  });
  await assert.rejects(registry.request('joint-editorial', 'AAAAAAAAAAAAAAAAAAAAAA'), /HTTP 404/);
  assert.equal(registry.totalCertificateBytes(), 0);
});

test('响应中混入私钥字段时被白名单拒绝', async () => {
  const manifest = await readJson('public/data/manifest.json');
  const pkg = await readJson(`public/pub/${manifest.institution}/${manifest.keys[0].fingerprint}.json`);
  const poisoned = { ...pkg, privateKey: 'secret' };
  const registry = new KeyRegistry({ fetchImpl: async () => ({ ok: true, status: 200, json: async () => poisoned }) });
  await assert.rejects(registry.request(pkg.institution, pkg.keyFingerprint), /未知字段/);
});

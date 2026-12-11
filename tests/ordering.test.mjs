// 到达顺序：新钥公开资料比旧钥先到时，仍应两窗各自接纳；并发下不得串用验证资料。
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { KeyRegistry } from '../public/app/registry.js';
import { verifyNote } from '../public/app/verify.js';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

async function readJson(rel) {
  return JSON.parse(await readFile(path.join(root, rel), 'utf8'));
}

// 模拟新钥资料先返回、旧钥资料后返回的迟到顺序。
function delayedFetcher(delays) {
  const calls = [];
  const fetchImpl = (url) => {
    calls.push(url);
    const fp = url.split('/').pop().replace(/\.json$/, '');
    const delay = delays(fp) ?? 0;
    return new Promise((resolve, reject) => {
      setTimeout(() => {
        readJson(url.replace(/^\/pub\//, 'public/pub/'))
          .then((body) => resolve({ ok: true, status: 200, json: async () => body }))
          .catch(reject);
      }, delay);
    });
  };
  return { fetchImpl, calls };
}

test('新钥资料先到、旧钥资料迟到时，两窗均接纳各自真实签署的便笺', async () => {
  const { notes } = await readJson('public/data/notes.json');
  const outgoing = notes.find((n) => n.id === 'note-outgoing');
  const incoming = notes.find((n) => n.id === 'note-incoming');

  const { fetchImpl } = delayedFetcher((fp) => (fp === outgoing.keyFingerprint ? 120 : 10));
  const registry = new KeyRegistry({ fetchImpl });

  // 先发起旧钥请求，但让新钥资料先返回。
  const outgoingPromise = registry.request(outgoing.institution, outgoing.keyFingerprint);
  const incomingPromise = registry.request(incoming.institution, incoming.keyFingerprint);

  const incomingPkg = await incomingPromise;
  assert.equal((await verifyNote(incoming, incomingPkg)).ok, true);

  const outgoingPkg = await outgoingPromise;
  assert.equal((await verifyNote(outgoing, outgoingPkg)).ok, true);
  assert.equal(registry.totalCertificateBytes(), 4096);
});

test('42 份并发（两窗交错 + 重复）结果按便笺各自归位', async () => {
  const { notes } = await readJson('public/data/notes.json');
  const outgoing = notes.find((n) => n.id === 'note-outgoing');
  const incoming = notes.find((n) => n.id === 'note-incoming');

  const { fetchImpl, calls } = delayedFetcher((fp) => (fp === outgoing.keyFingerprint ? 90 : 15));
  const registry = new KeyRegistry({ fetchImpl });

  const workload = Array.from({ length: 42 }, (_, i) => (i % 2 ? incoming : outgoing));
  const results = await Promise.all(workload.map(async (note) => {
    const pkg = await registry.request(note.institution, note.keyFingerprint);
    const verified = await verifyNote(note, pkg);
    return { fingerprint: note.keyFingerprint, ok: verified.ok };
  }));

  assert.equal(results.length, 42);
  for (const [index, result] of results.entries()) {
    assert.equal(result.fingerprint, workload[index].keyFingerprint, '结果不得串到另一把钥');
    assert.equal(result.ok, true);
  }
  assert.equal(calls.length, 2);
  assert.equal(registry.totalCertificateBytes(), 4096);
});

test('迟到资料不得改写已归位结果：先完成的窗口不被后到的包覆盖', async () => {
  const { notes } = await readJson('public/data/notes.json');
  const outgoing = notes.find((n) => n.id === 'note-outgoing');
  const incoming = notes.find((n) => n.id === 'note-incoming');
  const { fetchImpl } = delayedFetcher((fp) => (fp === outgoing.keyFingerprint ? 80 : 5));
  const registry = new KeyRegistry({ fetchImpl });

  const settledOrder = [];
  const incomingTask = registry
    .request(incoming.institution, incoming.keyFingerprint)
    .then(async (pkg) => {
      await verifyNote(incoming, pkg);
      settledOrder.push('incoming');
      return 'incoming';
    });
  const outgoingTask = registry
    .request(outgoing.institution, outgoing.keyFingerprint)
    .then(async (pkg) => {
      await verifyNote(outgoing, pkg);
      settledOrder.push('outgoing');
      return 'outgoing';
    });

  assert.deepEqual(await Promise.all([incomingTask, outgoingTask]), ['incoming', 'outgoing']);
  assert.deepEqual(settledOrder, ['incoming', 'outgoing'], '新钥先结算，旧钥后到但不得改写');
  assert.equal(registry.totalCertificateBytes(), 4096);
});

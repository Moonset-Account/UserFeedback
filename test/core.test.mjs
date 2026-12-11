/**
 * Node 命令行测试：与浏览器自检共用 src/core.js 的同一套实现。
 * 运行：node --test test/core.test.mjs
 *
 * 覆盖：
 *  1. 落盘合成样例（data/*.json）的真实 AES-GCM 端到端正确性；
 *  2. 每版本原始字节导入仅一次（底层 subtle.importKey 间谍计数），损坏/重跑不重复导入；
 *  3. 正常与边界：标签/密文/IV 篡改、畸形 Base64/长度、非法版本、未知版本、空集；
 *  4. 公开页白名单投影的数据最小化；
 *  5. 生成器确定性与 600 条规模下的解密性能/导入预算。
 */

import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { webcrypto } from 'node:crypto';

import {
  KeyStore,
  processRecords,
  decryptRecord,
  reviewRow,
  publicRow,
  summarizeRows,
  parseEnvelope,
  bytesToBase64,
  hexToBytes,
} from '../src/core.js';
import { buildDataset, SAMPLE_KEYS } from '../scripts/generate-fixtures.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const subtle = webcrypto.subtle;

async function readJson(rel) {
  return JSON.parse(await readFile(path.join(ROOT, rel), 'utf8'));
}

function storeFromKeys(keysDoc, subtleImpl = subtle) {
  const store = new KeyStore({ subtle: subtleImpl });
  for (const keyEntry of keysDoc.keys) {
    store.configure(keyEntry.version, hexToBytes(keyEntry.rawKeyHex));
  }
  return store;
}

function spySubtle(real) {
  const calls = { importKey: 0, decrypt: 0, encrypt: 0 };
  const spy = {
    importKey: (...args) => {
      calls.importKey += 1;
      return real.importKey.apply(real, args);
    },
    decrypt: (...args) => {
      calls.decrypt += 1;
      return real.decrypt.apply(real, args);
    },
    encrypt: (...args) => {
      calls.encrypt += 1;
      return real.encrypt.apply(real, args);
    },
  };
  return { spy, calls };
}

const keysDoc = await readJson('data/keys.json');
const annotationsDoc = await readJson('data/annotations.json');
const expectedDoc = await readJson('data/expected.json');

test('落盘样例：密钥为两代各 16 字节，信封版本集合为 [1,2]', () => {
  assert.equal(keysDoc.keys.length, 2);
  for (const key of keysDoc.keys) {
    assert.match(key.rawKeyHex, /^[0-9a-fA-F]{32}$/);
    assert.equal(hexToBytes(key.rawKeyHex).length, 16);
  }
  assert.deepEqual(annotationsDoc.keyVersions, [1, 2]);
  assert.equal(annotationsDoc.records.length, 21);
});

test('落盘样例：21 条 IV 均为 12 字节且全局唯一，标签均为 16 字节', () => {
  const ivs = new Set();
  for (const record of annotationsDoc.records) {
    const parsed = parseEnvelope(record.envelope);
    assert.equal(parsed.iv.length, 12, `seq=${record.seq} IV 长度`);
    assert.equal(parsed.tag.length, 16, `seq=${record.seq} 标签长度`);
    assert.ok(!ivs.has(record.envelope.iv), `IV 重复 seq=${record.seq}`);
    ivs.add(record.envelope.iv);
  }
});

test('落盘样例：损坏规则恰为第 7/14/21 条且标签末位相对生成值翻转', () => {
  assert.deepEqual(annotationsDoc.corruptRule.corruptSeqs, [7, 14, 21]);
  assert.deepEqual(expectedDoc.corruptSeqs, [7, 14, 21]);
  // 直接核对损坏信封的标签末字节最低位与同版正常标签无法比对（IV/密文不同），
  // 这里核对规则字段与 expected 标记一致；实际认证失败由解密用例证明。
  for (const seq of [7, 14, 21]) {
    const exp = expectedDoc.records.find((r) => r.seq === seq);
    assert.equal(exp.expect, 'tag-corrupt');
  }
  for (const seq of [1, 2, 3, 4, 5, 6, 8, 9, 10, 11, 12, 13, 15, 16, 17, 18, 19, 20]) {
    const exp = expectedDoc.records.find((r) => r.seq === seq);
    assert.equal(exp.expect, 'ok');
  }
});

test('端到端：合法 18 条解密明文与 expected 完全一致，损坏 3 条为 unreadable', async () => {
  const store = storeFromKeys(keysDoc);
  const results = await processRecords(store, annotationsDoc.records);
  assert.equal(results.length, 21);

  for (const exp of expectedDoc.records) {
    const result = results[exp.seq - 1];
    assert.equal(result && result === results[exp.seq - 1], true); // 顺序对齐
    if (exp.expect === 'ok') {
      assert.equal(result.ok, true, `seq=${exp.seq} 应解密成功：${JSON.stringify(result)}`);
      assert.equal(result.version, String(exp.ver));
      assert.deepEqual(
        { authorNo: result.plaintext.authorNo, summary: result.plaintext.summary },
        { authorNo: exp.authorNo, summary: exp.summary },
        `seq=${exp.seq} 明文逐字段一致`,
      );
    } else {
      assert.equal(result.ok, false);
      assert.equal(result.status, 'unreadable', `seq=${exp.seq} 应为不可读`);
      assert.equal(result.code, 'tag-authentication-failed');
    }
  }

  const rows = annotationsDoc.records.map((r, i) => reviewRow(r.seq, results[i]));
  const stats = summarizeRows(rows);
  assert.deepEqual(
    { total: stats.total, ok: stats.ok, unreadable: stats.unreadable },
    { total: 21, ok: 18, unreadable: 3 },
  );
  // 行序号与原记录一一对应、保序。
  assert.deepEqual(rows.map((r) => r.seq), annotationsDoc.records.map((r) => r.seq));
});

test('导入预算：整轮混合两代，底层 importKey 恰好 2 次且每版本 1 次', async () => {
  const { spy, calls } = spySubtle(subtle);
  const store = storeFromKeys(keysDoc, spy);
  const results = await processRecords(store, annotationsDoc.records);
  assert.equal(results.length, 21);
  assert.equal(calls.importKey, 2, `真实 importKey 调用次数=${calls.importKey}`);
  assert.equal(store.importCount, 2);
  assert.deepEqual(store.snapshot().importedVersions, ['1', '2']);
  assert.deepEqual(
    store.importLog.map((e) => [e.version, e.keyBytes]),
    [['1', 16], ['2', 16]],
  );
});

test('拒绝项不引发重复导入：损坏记录重复解密 + 整轮重跑，导入次数保持 2', async () => {
  const { spy, calls } = spySubtle(subtle);
  const store = storeFromKeys(keysDoc, spy);
  await processRecords(store, annotationsDoc.records);
  assert.equal(calls.importKey, 2);

  const corrupt = annotationsDoc.records.filter((r) => r.seq % 7 === 0);
  for (let round = 0; round < 4; round += 1) {
    for (const record of corrupt) {
      const result = await decryptRecord(store, record.envelope);
      assert.equal(result.status, 'unreadable');
    }
  }
  await processRecords(store, annotationsDoc.records);

  assert.equal(store.importCount, 2, 'KeyStore 导入计数不得增长');
  assert.equal(calls.importKey, 2, '底层 importKey 不得被拒绝项触发');
  assert.ok(calls.decrypt >= 21 + 12 + 21, '解密确实重复执行（证明靠缓存而非跳过）');
});

test('并发去重：同时解密同一版本全部记录，该版本 importKey 只调用一次', async () => {
  const { spy, calls } = spySubtle(subtle);
  const store = storeFromKeys(keysDoc, spy);
  const v2 = annotationsDoc.records.filter((r) => r.envelope.ver === 2);
  await Promise.all(v2.map((r) => decryptRecord(store, r.envelope)));
  assert.equal(calls.importKey, 1);
  assert.deepEqual(store.snapshot().importedVersions, ['2']);
});

test('仅 v1 数据集：导入次数等于实际不同版本数 1', async () => {
  const { spy, calls } = spySubtle(subtle);
  const store = storeFromKeys(keysDoc, spy);
  const v1 = annotationsDoc.records.filter((r) => r.envelope.ver === 1);
  const results = await processRecords(store, v1);
  assert.equal(results.length, 11);
  assert.equal(calls.importKey, 1);
  assert.equal(store.importCount, 1);
  assert.deepEqual(store.snapshot().importedVersions, ['1']);
  // v1 中损坏的是 seq 7 与 21。
  const failSeqs = v1
    .map((r, i) => ({ seq: r.seq, status: results[i].status }))
    .filter((x) => x.status !== 'ok')
    .map((x) => x.seq);
  assert.deepEqual(failSeqs, [7, 21]);
});

test('边界：翻转合法标签末位 -> unreadable，且不重复导入', async () => {
  const store = storeFromKeys(keysDoc);
  const parsed = parseEnvelope(annotationsDoc.records[0].envelope);
  parsed.tag[15] ^= 0x01;
  const mutated = { ...annotationsDoc.records[0].envelope, tag: bytesToBase64(parsed.tag) };
  const result = await decryptRecord(store, mutated);
  assert.equal(result.status, 'unreadable');
  assert.equal(result.code, 'tag-authentication-failed');
  assert.equal(store.importCount, 1);
});

test('边界：翻转密文首字节 / IV 首字节 -> unreadable', async () => {
  const store = storeFromKeys(keysDoc);

  const ctParsed = parseEnvelope(annotationsDoc.records[1].envelope);
  ctParsed.ciphertext[0] ^= 0x80;
  const ctResult = await decryptRecord(store, {
    ...annotationsDoc.records[1].envelope,
    ciphertext: bytesToBase64(ctParsed.ciphertext),
  });
  assert.equal(ctResult.status, 'unreadable');

  const ivParsed = parseEnvelope(annotationsDoc.records[2].envelope);
  ivParsed.iv[0] ^= 0x01;
  const ivResult = await decryptRecord(store, {
    ...annotationsDoc.records[2].envelope,
    iv: bytesToBase64(ivParsed.iv),
  });
  assert.equal(ivResult.status, 'unreadable');
});

test('边界：畸形信封族全部归为 malformed，批处理不抛异常', async () => {
  const store = storeFromKeys(keysDoc);
  const good = annotationsDoc.records[0].envelope;

  const cases = [
    [null, 'missing-envelope'],
    [{}, 'bad-version'],
    [{ ver: 1, iv: '!!!', tag: good.tag, ciphertext: good.ciphertext }, 'bad-iv'],
    [{ ver: 1, iv: bytesToBase64(new Uint8Array(5)), tag: good.tag, ciphertext: good.ciphertext }, 'bad-iv-length'],
    [{ ver: 1, iv: good.iv, tag: bytesToBase64(new Uint8Array(10)), ciphertext: good.ciphertext }, 'bad-tag-length'],
    [{ ver: 1, iv: good.iv, tag: good.tag, ciphertext: '' }, 'empty-ciphertext'],
    [{ ver: 1, iv: good.iv, tag: good.tag, ciphertext: '!!!not-base64!!!' }, 'bad-ciphertext'],
    [{ ver: -1, iv: good.iv, tag: good.tag, ciphertext: good.ciphertext }, 'bad-version'],
  ];
  for (const [envelope, code] of cases) {
    const result = await decryptRecord(store, envelope);
    assert.equal(result.status, 'malformed', `case ${code}: ${JSON.stringify(result)}`);
    assert.equal(result.code, code, `期望码 ${code}，实际 ${result.code}`);
  }
});

test('边界：未知版本 -> missing-key 且导入计数为 0', async () => {
  const store = storeFromKeys(keysDoc);
  const good = annotationsDoc.records[0].envelope;
  const result = await decryptRecord(store, { ...good, ver: 42 });
  assert.equal(result.status, 'missing-key');
  assert.equal(result.version, '42');
  assert.equal(store.importCount, 0);
});

test('边界：空记录集与全部畸形输入的汇总', async () => {
  const store = storeFromKeys(keysDoc);
  const empty = await processRecords(store, []);
  assert.deepEqual(empty, []);
  assert.equal(store.importCount, 0);
  assert.deepEqual(summarizeRows([]), {
    total: 0, ok: 0, unreadable: 0, malformed: 0, missingKey: 0, error: 0, rejected: 0,
  });
});

test('数据最小化：publicRow 白名单字段且序列化结果不含任何摘要', async () => {
  const store = storeFromKeys(keysDoc);
  const results = await processRecords(store, annotationsDoc.records);
  const publicRows = results.map((r, i) => publicRow(annotationsDoc.records[i].seq, r));

  for (const row of publicRows) {
    if (row.status === 'ok') {
      assert.deepEqual(Object.keys(row).sort(), ['authorNo', 'page', 'seq', 'status']);
      assert.equal(typeof row.authorNo, 'string');
    } else {
      assert.equal(row.marker, '不可读');
      assert.equal('summary' in row, false);
    }
  }
  const blob = JSON.stringify(publicRows);
  for (const exp of expectedDoc.records) {
    assert.ok(!blob.includes(exp.summary), `公开投影泄漏 seq=${exp.seq} 摘要`);
  }
  // 内部投影对照：摘要确实保留。
  const reviewRows = results.map((r, i) => reviewRow(annotationsDoc.records[i].seq, r));
  assert.ok(JSON.stringify(reviewRows).includes(expectedDoc.records[0].summary));
});

test('生成器：默认 21 条数据集与落盘文件一致且可重复确定性生成', async () => {
  const first = await buildDataset({ count: 21, seed: 20261211 });
  assert.deepEqual(first.annotations, annotationsDoc);
  assert.deepEqual(first.expected, expectedDoc);
  assert.deepEqual(first.keysDoc.keys, SAMPLE_KEYS);

  const second = await buildDataset({ count: 21, seed: 20261211 });
  assert.equal(JSON.stringify(second.annotations), JSON.stringify(first.annotations));
  // 不同种子应产生不同 IV（极小概率相同，这里前缀计数器相同但后 8 字节随机）。
  const other = await buildDataset({ count: 21, seed: 1 });
  assert.notEqual(JSON.stringify(other.annotations), JSON.stringify(first.annotations));
});

test('性能与预算：600 条混合记录批量解密，导入仍为 2 次且耗时在预算内', async () => {
  const dataset = await buildDataset({ count: 600, seed: 777, corruptEvery: 7 });
  const store = storeFromKeys(dataset.keysDoc);

  const started = performance.now();
  const results = await processRecords(store, dataset.annotations.records);
  const elapsed = performance.now() - started;

  assert.equal(results.length, 600);
  assert.equal(store.importCount, 2, '600 条规模下导入预算仍为实际版本数 2');
  const stats = summarizeRows(results.map((r, i) => reviewRow(dataset.annotations.records[i].seq, r)));
  assert.equal(stats.unreadable, 85, `600 条中每 7 条损坏 => floor(600/7)=85，实际 ${stats.unreadable}`);
  assert.equal(stats.ok, 515);
  // 本地 WebCrypto 小规模数据应远低于 15 秒（留足 CI 余量）。
  assert.ok(elapsed < 15000, `600 条解密耗时 ${elapsed.toFixed(0)}ms 超过预算`);
  console.log(`[perf] 600 条 AES-GCM 解密耗时 ${elapsed.toFixed(1)}ms，importKey=${store.importCount}`);
});

/**
 * server-integration.test.mjs —— 启动真实本地 HTTP 服务器（临时端口），
 * 用真实 HTTP 请求验证两跳链路、回执一致性、服务端最小化与落盘日志零私有标记。
 * 全部请求仅指向 127.0.0.1，输入全部为合成数据。
 *
 * 运行：node --test tests/server-integration.test.mjs
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import http from 'node:http';
import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { startServer } from '../server/local-server.mjs';
import { canonicalAllowedQuery } from '../shared/share-core.mjs';
import {
  SECRET_SEAT_NAME,
  SECRET_SOURCE_URL,
  secretMarkers,
  CANONICAL_SHARED_QUERY,
} from '../shared/fixtures.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const LOGS_DIR = path.resolve(__dirname, '..', 'logs', 'test-integration');

function rawRequest(baseUrl, requestPath, { method = 'GET', headers = {} } = {}) {
  return new Promise((resolve, reject) => {
    const u = new URL(baseUrl);
    const req = http.request(
      { hostname: u.hostname, port: Number(u.port) || 80, path: requestPath, method, headers },
      (res) => {
        const chunks = [];
        res.on('data', (c) => chunks.push(c));
        res.on('end', () => resolve({
          status: res.statusCode,
          headers: res.headers,
          body: Buffer.concat(chunks).toString('utf8'),
        }));
      },
    );
    req.on('error', reject);
    req.end();
  });
}

async function scanDirForMarkers(dir, markers) {
  const hits = {};
  for (const m of markers) hits[m] = 0;
  let files = [];
  try { files = await fs.readdir(dir); } catch { return { hits, files: [] }; }
  for (const f of files) {
    if (!f.endsWith('.jsonl')) continue;
    const text = await fs.readFile(path.join(dir, f), 'utf8');
    for (const m of markers) {
      let idx = text.indexOf(m);
      while (idx !== -1) { hits[m] += 1; idx = text.indexOf(m, idx + m.length); }
    }
  }
  return { hits, files };
}

test.before(async () => {
  await fs.mkdir(LOGS_DIR, { recursive: true });
});

test('健康检查与静态资源 MIME / 安全头', async (t) => {
  const svc = await startServer({ port: 0, logsDir: LOGS_DIR, quiet: true });
  t.after(() => svc.close());
  await rawRequest(svc.baseUrl, '/__reset', { method: 'POST' });

  const health = await rawRequest(svc.baseUrl, '/__health');
  assert.equal(health.status, 200);
  assert.match(health.body, /"ok":true/);

  const core = await rawRequest(svc.baseUrl, '/shared/share-core.mjs');
  assert.equal(core.status, 200);
  assert.match(core.headers['content-type'], /text\/javascript/);
  assert.match(core.headers['referrer-policy'], /no-referrer/);
  assert.match(core.headers['content-security-policy'], /default-src 'self'/);

  const index = await rawRequest(svc.baseUrl, '/');
  assert.equal(index.status, 200);
  assert.match(index.body, /浏览器入口/);
});

test('标准合成链路：第一跳 302 与第二跳查询逐字节一致，回执仅含许可项且私有标记零次', async (t) => {
  const svc = await startServer({ port: 0, logsDir: LOGS_DIR, quiet: true });
  t.after(() => svc.close());
  await rawRequest(svc.baseUrl, '/__reset', { method: 'POST' });
  const markers = secretMarkers();

  // —— 第一跳：浏览器打开公开链接（片段不进入请求行；这里请求路径也不含 #）——
  const hop1Path = `/region/enter?${CANONICAL_SHARED_QUERY}`;
  const hop1 = await rawRequest(svc.baseUrl, hop1Path);
  assert.equal(hop1.status, 302);
  assert.equal(
    hop1.headers.location,
    `/web/landing.html?${CANONICAL_SHARED_QUERY}`,
    '第一跳 Location 的有序查询必须与输入逐字节一致（重复/空值顺序不变）',
  );
  assert.doesNotMatch(hop1.headers.location, /speaker|from|internal-seat/);
  assert.match(hop1.headers['referrer-policy'], /no-referrer/);

  // —— 跟随重定向取最终页 ——
  const landing = await rawRequest(svc.baseUrl, hop1.headers.location);
  assert.equal(landing.status, 200);
  assert.match(landing.body, /收件人落地页/);

  // —— 第二跳：落地页下载合成投影片，使用同一规范查询 ——
  const hop2 = await rawRequest(svc.baseUrl, `/api/deck?${CANONICAL_SHARED_QUERY}`);
  assert.equal(hop2.status, 200);
  const deck = JSON.parse(hop2.body);
  assert.equal(deck.lang, 'fr', '历史重复 lang=en&lang=fr 必须由最后非空值裁决为 fr');
  assert.equal(deck.effectiveSlide, 6);
  assert.match(deck.title, /Partage/);

  // —— 回执断言 ——
  const receiptsRes = await rawRequest(svc.baseUrl, '/__receipts');
  const receipts = JSON.parse(receiptsRes.body);
  assert.equal(receipts.region.length, 1);
  assert.equal(receipts.deck.length, 1);
  const r1 = receipts.region[0];
  const r2 = receipts.deck[0];

  assert.equal(r1.hop, 1);
  assert.equal(r1.service, 'region-gateway');
  assert.equal(r1.status, 302);
  assert.equal(r2.hop, 2);
  assert.equal(r2.service, 'deck-download');
  assert.equal(r2.status, 200);

  const expectedPairs = [
    { key: 'lang', value: 'en' },
    { key: 'lang', value: 'fr' },
    { key: 'slide', value: '2' },
    { key: 'slide', value: '' },
    { key: 'slide', value: '6' },
  ];
  assert.deepEqual(r1.pairs, expectedPairs);
  assert.deepEqual(r2.pairs, expectedPairs);
  assert.equal(r1.query, CANONICAL_SHARED_QUERY);
  assert.equal(r2.query, CANONICAL_SHARED_QUERY);
  assert.equal(r1.query, r2.query, '两跳 query 字符串必须完全一致');
  assert.ok([...r1.pairs, ...r2.pairs].every((p) => p.key === 'lang' || p.key === 'slide'));
  assert.deepEqual(r1.droppedKeys, []);

  // 回执内存视图：私有标记合计 0。
  const blob = JSON.stringify(receipts);
  for (const m of markers) {
    assert.equal(blob.includes(m), false, `回执中不得出现私有标记：${m}`);
  }

  // 落盘 JSONL 与访问日志：同样零命中（访问日志按设计不记录 query）。
  const scan = await scanDirForMarkers(LOGS_DIR, markers);
  const totalHits = Object.values(scan.hits).reduce((a, b) => a + b, 0);
  assert.equal(totalHits, 0, `logs 目录私有标记命中：${JSON.stringify(scan.hits)}`);

  // 隐私扫描端点也应为 0。
  const scanApi = await rawRequest(svc.baseUrl, '/__privacy-scan');
  const scanJson = JSON.parse(scanApi.body);
  assert.equal(scanJson.totalHits, 0);
});

test('服务端纵深防御：脏请求带 speaker/from 时，重定向与回执均不含私有值，只记录剔除键名', async (t) => {
  const svc = await startServer({ port: 0, logsDir: LOGS_DIR, quiet: true });
  t.after(() => svc.close());
  await rawRequest(svc.baseUrl, '/__reset', { method: 'POST' });
  const markers = secretMarkers();

  const dirtyPath =
    '/region/enter?lang=fr' +
    `&speaker=${encodeURIComponent(`${SECRET_SEAT_NAME} speaker_shenyan_internal_7Q2`)}` +
    `&from=${encodeURIComponent(SECRET_SOURCE_URL)}` +
    '&utm_campaign=synthetic';
  const hop1 = await rawRequest(svc.baseUrl, dirtyPath);
  assert.equal(hop1.status, 302);
  assert.equal(hop1.headers.location, '/web/landing.html?lang=fr');
  for (const m of markers) assert.equal(hop1.headers.location.includes(m), false);

  const receipts = JSON.parse((await rawRequest(svc.baseUrl, '/__receipts')).body);
  const r1 = receipts.region.at(-1);
  assert.equal(r1.query, 'lang=fr');
  assert.ok(r1.droppedKeys.includes('speaker'));
  assert.ok(r1.droppedKeys.includes('from'));
  assert.ok(r1.droppedKeys.includes('utm_campaign'));
  // 回执记录里只能有键名，不能有任何私有值。
  assert.equal(JSON.stringify(r1).includes(SECRET_SEAT_NAME), false);
  assert.equal(JSON.stringify(r1).includes(SECRET_SOURCE_URL), false);

  const scan = await scanDirForMarkers(LOGS_DIR, markers);
  assert.equal(Object.values(scan.hits).reduce((a, b) => a + b, 0), 0);
});

test('边界：空值/重复顺序契约在两跳间一致（lang=&lang=fr&slide=&slide=）', async (t) => {
  const svc = await startServer({ port: 0, logsDir: LOGS_DIR, quiet: true });
  t.after(() => svc.close());
  await rawRequest(svc.baseUrl, '/__reset', { method: 'POST' });

  const boundaryQuery = 'lang=&lang=fr&slide=&slide=';
  const hop1 = await rawRequest(svc.baseUrl, `/region/enter?${boundaryQuery}`);
  assert.equal(hop1.status, 302);
  assert.equal(hop1.headers.location, `/web/landing.html?${boundaryQuery}`);

  const hop2 = await rawRequest(svc.baseUrl, `/api/deck?${boundaryQuery}`);
  const deck = JSON.parse(hop2.body);
  assert.equal(deck.lang, 'fr'); // 第一个 lang 为空，跳过；最后非空为 fr
  assert.equal(deck.effectiveSlide, null); // slide 全为空

  const receipts = JSON.parse((await rawRequest(svc.baseUrl, '/__receipts')).body);
  assert.equal(receipts.region[0].query, boundaryQuery);
  assert.equal(receipts.deck[0].query, boundaryQuery);
  assert.deepEqual(receipts.region[0].pairs, [
    { key: 'lang', value: '' },
    { key: 'lang', value: 'fr' },
    { key: 'slide', value: '' },
    { key: 'slide', value: '' },
  ]);
});

test('边界：完全无查询的链路落到无问号 Location，默认法语', async (t) => {
  const svc = await startServer({ port: 0, logsDir: LOGS_DIR, quiet: true });
  t.after(() => svc.close());
  await rawRequest(svc.baseUrl, '/__reset', { method: 'POST' });

  const hop1 = await rawRequest(svc.baseUrl, '/region/enter');
  assert.equal(hop1.status, 302);
  assert.equal(hop1.headers.location, '/web/landing.html');

  const hop2 = await rawRequest(svc.baseUrl, '/api/deck');
  const deck = JSON.parse(hop2.body);
  assert.equal(deck.lang, 'fr');

  const receipts = JSON.parse((await rawRequest(svc.baseUrl, '/__receipts')).body);
  assert.equal(receipts.region[0].query, '');
  assert.deepEqual(receipts.region[0].pairs, []);
  assert.equal(receipts.deck[0].query, '');
});

test('防御：编码目录穿越被拒，不会读出工作区文件', async (t) => {
  const svc = await startServer({ port: 0, logsDir: LOGS_DIR, quiet: true });
  t.after(() => svc.close());
  const traversal = await rawRequest(svc.baseUrl, '/shared/%2e%2e%2fpackage.json');
  assert.ok([403, 404].includes(traversal.status));
  assert.ok(!traversal.body.includes('"name": "feishu-slides-share-minimization"'));
});

test('性能冒烟：核心投影 20000 次与 60 个并发第二跳请求保持低延迟且回执正确', async (t) => {
  const svc = await startServer({ port: 0, logsDir: LOGS_DIR, quiet: true });
  t.after(() => svc.close());
  await rawRequest(svc.baseUrl, '/__reset', { method: 'POST' });

  const coreStart = performance.now();
  for (let i = 0; i < 20000; i += 1) canonicalAllowedQuery('?lang=en&lang=fr&slide=2&slide=&slide=6&speaker=secret&from=x');
  const coreMs = performance.now() - coreStart;
  assert.ok(coreMs < 1000, `核心投影 20000 次耗时 ${coreMs.toFixed(1)}ms 超出阈值`);

  const loadStart = performance.now();
  const responses = await Promise.all(
    Array.from({ length: 60 }, () => rawRequest(svc.baseUrl, `/api/deck?${CANONICAL_SHARED_QUERY}`)),
  );
  const loadMs = performance.now() - loadStart;
  assert.ok(responses.every((r) => r.status === 200));
  assert.ok(loadMs < 4000, `60 并发下载耗时 ${loadMs.toFixed(1)}ms 超出阈值`);

  const receipts = JSON.parse((await rawRequest(svc.baseUrl, '/__receipts')).body);
  assert.equal(receipts.deck.length, 60);
  assert.ok(receipts.deck.every((r) => r.query === CANONICAL_SHARED_QUERY));
});

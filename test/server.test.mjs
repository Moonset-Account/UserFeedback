// 服务端协议与契约测试（零依赖，node:test）。
// 运行：npm run test:server
// 说明：浏览器真实 Referer 行为由 test/browser-cdp.mjs 用系统 Chrome 核验；
// 本文件核验 HTTP 层、登记契约、台账计数、校验边界、并发交错与数据最小化。

import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import http from 'node:http';
import net from 'node:net';
import path from 'node:path';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { createServer } from '../server/server.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function waitFor(fn, timeoutMs = 10000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    if (await fn()) return;
    await sleep(100);
  }
  throw new Error('waitFor 超时');
}
function freePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.listen(0, '127.0.0.1', () => {
      const p = srv.address().port;
      srv.close(() => resolve(p));
    });
    srv.on('error', reject);
  });
}

let base;
let port;
let server;
let ledger;

async function jsonRequest(pathname, options = {}) {
  const res = await fetch(base + pathname, {
    method: options.method || 'GET',
    headers: options.headers || {},
    body: options.body
  });
  const text = await res.text();
  let json = null;
  try { json = text ? JSON.parse(text) : null; } catch { /* 非 JSON */ }
  return { status: res.status, headers: res.headers, json, text };
}

function rawRequest(requestPath, { method = 'GET', headers = {} } = {}) {
  return new Promise((resolve, reject) => {
    const req = http.request({ host: '127.0.0.1', port, path: requestPath, method, headers }, (res) => {
      const chunks = [];
      res.on('data', (c) => chunks.push(c));
      res.on('end', () => resolve({ status: res.statusCode, headers: res.headers, body: Buffer.concat(chunks).toString('utf8') }));
    });
    req.on('error', reject);
    req.end();
  });
}

before(async () => {
  const started = createServer();
  server = started.server;
  ledger = started.ledger;
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  port = server.address().port;
  base = `http://127.0.0.1:${port}`;
  ledger.reset();
});

after(async () => {
  await new Promise((resolve) => server.close(resolve));
});

test('健康检查与端点登记注册表', async () => {
  const health = await jsonRequest('/healthz');
  assert.equal(health.status, 200);
  assert.equal(health.json.ok, true);

  const reg = await jsonRequest('/api/registry');
  assert.equal(reg.status, 200);
  assert.equal(reg.json.endpoints.length, 2);
  const [plate, anon] = reg.json.endpoints;
  assert.equal(plate.id, 'plate');
  assert.equal(plate.name, '印版端');
  assert.equal(plate.referrerPolicy, 'origin');
  assert.equal(plate.path, '/api/receipts/plate/claim');
  assert.equal(anon.id, 'anonymous');
  assert.equal(anon.name, '匿名领取端');
  assert.equal(anon.referrerPolicy, 'no-referrer');
  assert.equal(anon.path, '/api/receipts/anonymous/claim');
});

test('题面样例路径 /desk/private?seat=8 返回浏览器入口，资源可加载且策略接线正确', async () => {
  const page = await jsonRequest('/desk/private?seat=8');
  assert.equal(page.status, 200);
  assert.match(page.headers.get('content-type'), /text\/html/);
  // 领取按钮由 app.js 依据登记端点动态渲染，静态 HTML 只保留挂载点与交错入口。
  assert.match(page.text, /id="endpoint-cards"/);
  assert.match(page.text, /data-testid="burst-claim"/);
  assert.match(page.text, /<code id="page-path">\/desk\/private<\/code>/);
  assert.match(page.text, /<code id="page-search">\?seat=8<\/code>/);
  assert.match(page.text, /\/app\.js/);

  const root = await jsonRequest('/');
  assert.equal(root.status, 200);
  assert.match(root.text, /印版回执领取台/);

  const appJs = await jsonRequest('/app.js');
  assert.equal(appJs.status, 200);
  assert.match(appJs.headers.get('content-type'), /text\/javascript/);
  assert.match(appJs.text, /referrerPolicy:\s*endpoint\.referrerPolicy/);
  assert.match(appJs.text, /'origin'/);
  assert.match(appJs.text, /'no-referrer'/);
  assert.match(appJs.text, /data-testid':\s*`claim-\$\{ep\.id\}`/);
  assert.match(appJs.text, /redirect:\s*'error'/);
  assert.match(appJs.text, /credentials:\s*'omit'/);

  const css = await jsonRequest('/styles.css');
  assert.equal(css.status, 200);
  assert.match(css.headers.get('content-type'), /text\/css/);
});

test('静态服务拒绝路径穿越（明文与编码），不泄露服务器文件', async () => {
  const plain = await rawRequest('/../../../../etc/passwd');
  assert.ok([400, 403, 404].includes(plain.status), `明文穿越应被拒，实际 ${plain.status}`);
  assert.doesNotMatch(plain.body, /root:.*:0:0/);

  const encoded = await rawRequest('/%2e%2e/%2e%2e/%2e%2e/etc/passwd');
  assert.ok([400, 403, 404].includes(encoded.status), `编码穿越应被拒，实际 ${encoded.status}`);
  assert.doesNotMatch(encoded.body, /root:.*:0:0/);
});

test('印版端正常领取：201 直接回执，台账记录一次请求与观察到的 Referer', async () => {
  await jsonRequest('/api/debug/reset', { method: 'POST' });
  const claimId = 'claim-plate-normal-0001';
  const res = await jsonRequest('/api/receipts/plate/claim', {
    method: 'POST',
    headers: { 'content-type': 'application/json', Referer: `${base}/` },
    body: JSON.stringify({ claimId, draftId: 'SYN-DRAFT-20261211-001', seat: 8 })
  });
  assert.equal(res.status, 201);
  assert.equal(res.headers.get('location'), null, '领取不得返回重定向');
  assert.equal(res.json.ok, true);
  const r = res.json.receipt;
  assert.equal(r.kind, 'plate');
  assert.equal(r.recipient, '印版端');
  assert.equal(r.claimId, claimId);
  assert.equal(r.seat, 8);
  assert.match(r.receiptId, /^RCP-PLATE-0001-/);
  assert.equal(r.source.referer, `${base}/`);
  assert.equal(r.source.contractMet, true);
  assert.equal(r.source.expectedReferer, `${base}/`);

  const ledgerSnap = await jsonRequest('/api/ledger');
  assert.equal(ledgerSnap.json.counts.total, 1);
  assert.equal(ledgerSnap.json.counts.plate, 1);
  assert.equal(ledgerSnap.json.records[0].referer, `${base}/`);
  assert.equal(ledgerSnap.json.records[0].refererPresent, true);
});

test('匿名端正常领取：无 Referer 头时台账为 null 且契约符合', async () => {
  const res = await jsonRequest('/api/receipts/anonymous/claim', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ claimId: 'claim-anon-normal-0001', draftId: 'SYN-DRAFT-20261211-001', seat: 8 })
  });
  assert.equal(res.status, 201);
  assert.equal(res.headers.get('location'), null);
  const r = res.json.receipt;
  assert.equal(r.kind, 'anonymous');
  assert.equal(r.recipient, '匿名领取端');
  assert.equal(r.source.referer, null);
  assert.equal(r.source.refererPresent, false);
  assert.equal(r.source.contractMet, true);

  const snap = await jsonRequest('/api/ledger');
  assert.equal(snap.json.counts.anonymous, 1);
  const anonRecord = snap.json.records.find((x) => x.kind === 'anonymous');
  assert.equal(anonRecord.referer, null);
  assert.equal(anonRecord.refererPresent, false);
});

test('服务端忠实记录浏览器可能发出的完整页面 URL（策略泄露会被台账立即发现）', async () => {
  const leaky = `${base}/desk/private?seat=8`;
  const res = await jsonRequest('/api/receipts/plate/claim', {
    method: 'POST',
    headers: { 'content-type': 'application/json', Referer: leaky },
    body: JSON.stringify({ claimId: 'claim-leak-check', seat: 8 })
  });
  assert.equal(res.status, 201);
  assert.equal(res.json.receipt.source.referer, leaky);
  assert.equal(res.json.receipt.source.contractMet, false, '带路径查询的 Referer 不符合印版契约');
});

test('交错并发 8 次（印版/匿名交替）：回执与收件方一一对应，各只入账一次', async () => {
  await jsonRequest('/api/debug/reset', { method: 'POST' });
  const plan = ['plate', 'anonymous', 'plate', 'anonymous', 'plate', 'anonymous', 'plate', 'anonymous'];
  const results = await Promise.all(plan.map((kind, i) =>
    jsonRequest(`/api/receipts/${kind}/claim`, {
      method: 'POST',
      headers: { 'content-type': 'application/json', Referer: kind === 'plate' ? `${base}/` : undefined },
      body: JSON.stringify({ claimId: `claim-interleave-${String(i).padStart(2, '0')}`, seat: 8 })
    })
  ));
  for (const [i, res] of results.entries()) {
    assert.equal(res.status, 201, `第 ${i} 次请求应直接 201`);
    assert.equal(res.headers.get('location'), null);
    assert.equal(res.json.receipt.kind, plan[i], `第 ${i} 张回执必须属于 ${plan[i]}`);
    assert.equal(res.json.receipt.claimId, `claim-interleave-${String(i).padStart(2, '0')}`);
  }
  const ids = results.map((r) => r.json.receipt.receiptId);
  assert.equal(new Set(ids).size, 8, '回执号唯一');

  const snap = await jsonRequest('/api/ledger');
  assert.equal(snap.json.counts.total, 8);
  assert.equal(snap.json.counts.plate, 4);
  assert.equal(snap.json.counts.anonymous, 4);
  snap.json.records.forEach((rec, i) => {
    assert.equal(rec.kind, plan[i], '台账顺序与交错请求顺序一致');
    assert.equal(rec.seq, i + 1);
  });
});

test('领取端点只接受 POST：GET 返回 405 且不产生台账记录', async () => {
  await jsonRequest('/api/debug/reset', { method: 'POST' });
  const getRes = await jsonRequest('/api/receipts/plate/claim');
  assert.equal(getRes.status, 405);
  assert.equal(getRes.headers.get('allow'), 'POST');
  const snap = await jsonRequest('/api/ledger');
  assert.equal(snap.json.counts.total, 0);
});

test('边界与非法输入：坏 JSON、超大体、非法席号、非法 claimId 均被拒绝', async () => {
  const badJson = await jsonRequest('/api/receipts/plate/claim', {
    method: 'POST', headers: { 'content-type': 'application/json' }, body: '{not-json'
  });
  assert.equal(badJson.status, 400);
  assert.equal(badJson.json.error, 'invalid_json');

  const tooBig = 'x'.repeat(17 * 1024);
  const big = await jsonRequest('/api/receipts/plate/claim', {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ claimId: 'big', padding: tooBig })
  });
  assert.equal(big.status, 413);

  for (const badSeat of [-1, 0, 10000, 1.5, 'abc', '   ']) {
    const r = await jsonRequest('/api/receipts/anonymous/claim', {
      method: 'POST', headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ claimId: `bad-seat-${String(badSeat)}`, seat: badSeat })
    });
    assert.equal(r.status, 400, `非法 seat=${JSON.stringify(badSeat)} 应 400，实际 ${r.status}`);
    assert.equal(r.json.error, 'invalid_seat');
  }

  const badClaim = await jsonRequest('/api/receipts/plate/claim', {
    method: 'POST', headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ claimId: 'bad id!!', seat: 8 })
  });
  assert.equal(badClaim.status, 400);
});

test('席号边界值 1 与 9999、数字字符串 "8" 正常归一化', async () => {
  for (const [seat, expected] of [[1, 1], [9999, 9999], ['8', 8]]) {
    const r = await jsonRequest('/api/receipts/plate/claim', {
      method: 'POST', headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ claimId: `seat-boundary-${seat}`, seat })
    });
    assert.equal(r.status, 201, `seat=${seat} 应被接受`);
    assert.equal(r.json.receipt.seat, expected);
  }
});

test('防御性数据最小化：多余字段不入库、不回显，台账只含允许字段', async () => {
  await jsonRequest('/api/debug/reset', { method: 'POST' });
  const secret = 'synthetic-secret-value-xyz';
  const res = await jsonRequest('/api/receipts/plate/claim', {
    method: 'POST',
    headers: { 'content-type': 'application/json', authorization: 'Bearer synthetic-token', cookie: 'sid=synthetic' },
    body: JSON.stringify({
      claimId: 'minimize-001', draftId: 'SYN-DRAFT-20261211-001', seat: 8,
      password: secret, token: secret, nested: { secret }, extra: 123
    })
  });
  assert.equal(res.status, 201);
  const receiptJson = JSON.stringify(res.json);
  assert.doesNotMatch(receiptJson, new RegExp(secret));
  assert.doesNotMatch(receiptJson, /password|token|cookie|authorization/i);

  const snap = await jsonRequest('/api/ledger');
  assert.equal(snap.json.counts.total, 1);
  const record = snap.json.records[0];
  const allowedKeys = new Set(['seq', 'at', 'kind', 'endpointPath', 'method', 'claimId', 'draftId', 'seat', 'referer', 'refererPresent']);
  for (const key of Object.keys(record)) assert.ok(allowedKeys.has(key), `台账出现非最小化字段: ${key}`);
  assert.doesNotMatch(JSON.stringify(snap), new RegExp(secret));
});

test('未知 API 与未知静态路径返回 404，重置接口清空台账', async () => {
  const unknownApi = await jsonRequest('/api/nope');
  assert.equal(unknownApi.status, 404);
  const unknownStatic = await jsonRequest('/no-such-page.html');
  assert.equal(unknownStatic.status, 404);

  const reset = await jsonRequest('/api/debug/reset', { method: 'POST' });
  assert.equal(reset.status, 200);
  const snap = await jsonRequest('/api/ledger');
  assert.equal(snap.json.counts.total, 0);
});

test('性能与并发：50 次交错领取全部成功、回执唯一，本机应在数秒内完成', async () => {
  await jsonRequest('/api/debug/reset', { method: 'POST' });
  const total = 50;
  const startedAt = Date.now();
  const results = await Promise.all(Array.from({ length: total }, (_, i) => {
    const kind = i % 2 === 0 ? 'plate' : 'anonymous';
    return jsonRequest(`/api/receipts/${kind}/claim`, {
      method: 'POST',
      headers: { 'content-type': 'application/json', Referer: kind === 'plate' ? `${base}/` : undefined },
      body: JSON.stringify({ claimId: `perf-${i}`, seat: 8 })
    });
  }));
  const elapsed = Date.now() - startedAt;
  assert.ok(results.every((r) => r.status === 201), '全部请求 201');
  const ids = new Set(results.map((r) => r.json.receipt.receiptId));
  assert.equal(ids.size, total);
  const snap = await jsonRequest('/api/ledger');
  assert.equal(snap.json.counts.total, total);
  assert.equal(snap.json.counts.plate, 25);
  assert.equal(snap.json.counts.anonymous, 25);
  assert.ok(elapsed < 5000, `50 次并发本地领取耗时 ${elapsed}ms 超出 5000ms 预算`);
  console.log(`    [perf] 50 次交错并发领取耗时 ${elapsed}ms`);
});

test('CLI 入口 `node server/server.mjs`（等价 npm start）可独立启动并服务页面与 API', async () => {
  const cliPort = await freePort();
  const cli = spawn(process.execPath, [path.join(ROOT, 'server', 'server.mjs')], {
    env: { ...process.env, PORT: String(cliPort), HOST: '127.0.0.1' },
    stdio: ['ignore', 'pipe', 'pipe']
  });
  let log = '';
  cli.stdout.on('data', (d) => { log += d.toString(); });
  cli.stderr.on('data', (d) => { log += d.toString(); });
  try {
    await waitFor(async () => {
      try {
        const r = await fetch(`http://127.0.0.1:${cliPort}/healthz`);
        return r.ok;
      } catch { return false; }
    }, 12000);

    const page = await fetch(`http://127.0.0.1:${cliPort}/desk/private?seat=8`);
    assert.equal(page.status, 200);
    assert.match(await page.text(), /印版回执领取台/);

    const claim = await fetch(`http://127.0.0.1:${cliPort}/api/receipts/anonymous/claim`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ claimId: 'cli-smoke-0001', seat: 8 })
    });
    assert.equal(claim.status, 201);
    const body = await claim.json();
    assert.equal(body.ok, true);
    assert.equal(body.receipt.kind, 'anonymous');
    assert.equal(body.receipt.source.referer, null);
    assert.match(log, /题面样例入口/);
    assert.match(log, new RegExp(`/desk/private\\?seat=8`));
  } finally {
    cli.kill('SIGTERM');
    await new Promise((resolve) => {
      const timer = setTimeout(() => { try { cli.kill('SIGKILL'); } catch { /* ignore */ } resolve(); }, 3000);
      cli.on('exit', () => { clearTimeout(timer); resolve(); });
    });
  }
});

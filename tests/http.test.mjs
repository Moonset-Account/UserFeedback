/*
 * http.test.mjs — 本地 HTTP 服务端到端测试（仅 Node 内置模块，仅访问 127.0.0.1）
 *
 * 运行：node --test tests/http.test.mjs
 * 自动以子进程启停 ../server.py（需要本机有 python3；仅绑定 loopback）。
 *
 * 覆盖题面全部条件，N 取 32 与 45：
 *  1. 合法键值对按原顺序读回；多选重复值个数正确；内部项计数为 0；
 *  2. 越权提交内部键时服务端防御性剔除（数据最小化第二道防线）；
 *  3. 幂等：同一 clientToken 重复 POST 不新增回执，编号不变；
 *  4. 断连：回执已保存、确认前连接断开；恢复后最多一次额外 GET 取回原编号，
 *     服务端只新增一份回执；
 *  5. 用户主动再发送相同内容（新 token）→ 第二个独立编号；
 *  6. 输入校验边界（坏 JSON、缺 token、非数组 entries、超长、未知 token 404、路径穿越）。
 */
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import net from 'node:net';
import { once } from 'node:events';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '..');
const HOST = '127.0.0.1';
const PORT = 8123;
const BASE = `http://${HOST}:${PORT}`;
const SECRET = 'NEVER-LEAK';

let serverProc;

async function waitForServer(timeoutMs = 8000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      await getJson('/api/stats');
      return;
    } catch {
      await new Promise((r) => setTimeout(r, 120));
    }
  }
  throw new Error('server did not start in time');
}

before(async () => {
  serverProc = spawn('python3', ['-I', path.join(ROOT, 'server.py')], {
    cwd: ROOT,
    stdio: 'ignore',
  });
  serverProc.on('error', (err) => { throw err; });
  await waitForServer();
});

after(() => {
  serverProc.kill();
});

/* ---------- 合成负载（与 js/fixtures.js 同构，独立推导） ---------- */
function buildPayload(n) {
  const submitted = [];
  const expected = [];
  const secrets = [];
  for (let i = 0; i < n; i++) {
    const g = `g${i}`;
    submitted.push({ name: `${g}.note`, value: `note-${i}` });
    submitted.push({ name: `internal.${g}.score`, value: `${SECRET}-score-${i}` }); // 越权内部项
    submitted.push({ name: `${g}.channel`, value: 'on' });
    submitted.push({ name: `${g}.pick`, value: 'beta' });
    submitted.push({ name: `${g}.pick`, value: 'beta' });                            // 重复值
    submitted.push({ name: `${g}.legend_note`, value: `legend-ok-${i}` });
    submitted.push({ name: `${g}.hidden_token`, value: `${SECRET}-hidden-${i}` });   // 越权内部项

    expected.push({ name: `${g}.note`, value: `note-${i}` });
    expected.push({ name: `${g}.channel`, value: 'on' });
    expected.push({ name: `${g}.pick`, value: 'beta' });
    expected.push({ name: `${g}.pick`, value: 'beta' });
    expected.push({ name: `${g}.legend_note`, value: `legend-ok-${i}` });

    secrets.push(`${SECRET}-score-${i}`, `${SECRET}-hidden-${i}`);
  }
  return { submitted, expected, secrets };
}

/* ---------- HTTP 辅助 ---------- */
async function request(method, urlPath, body) {
  const resp = await fetch(BASE + urlPath, {
    method,
    headers: body ? { 'Content-Type': 'application/json' } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  const text = await resp.text();
  let json = null;
  try { json = text ? JSON.parse(text) : null; } catch { json = null; }
  return { status: resp.status, json, text, headers: resp.headers };
}
const postJson = (p, b) => request('POST', p, b);
const getJson = (p) => request('GET', p);

/* 故障注入下的原始 socket：发送完整请求后，服务端保存即断连，不应返回响应 */
function rawPostThenDrop(bodyObj) {
  return new Promise((resolve, reject) => {
    const body = Buffer.from(JSON.stringify(bodyObj));
    const head = Buffer.from(
      `POST /api/receipts HTTP/1.1\r\nHost: ${HOST}:${PORT}\r\n` +
      `Content-Type: application/json\r\nContent-Length: ${body.length}\r\nConnection: close\r\n\r\n`
    );
    const sock = net.createConnection({ host: HOST, port: PORT }, () => sock.write(Buffer.concat([head, body])));
    let received = Buffer.alloc(0);
    sock.on('data', (d) => { received = Buffer.concat([received, d]); });
    sock.on('close', () => {
      // 服务端在确认前断开：收到的字节里不得包含完整 HTTP 响应状态行
      const hasResponse = /^HTTP\/1\.[01] \d{3}/.test(received.toString('utf8'));
      hasResponse ? reject(new Error('故障注入下不应返回响应，实际: ' + received.toString('utf8').slice(0, 60))) : resolve();
    });
    sock.on('error', reject);
  });
}

for (const n of [32, 45]) {
  test(`端到端 ${n} 组：顺序读回 / 重复值 / 内部项为零 / 幂等 / 断连恢复 / 主动再发送`, async () => {
    await postJson('/api/reset', {});
    const { submitted, expected, secrets } = buildPayload(n);

    // 1) 正常提交
    const token = `t_${n}_primary`;
    const r1 = await postJson('/api/receipts', { clientToken: token, entries: submitted });
    assert.equal(r1.status, 200);
    assert.equal(r1.json.created, true);
    const receipt = r1.json.receipt;
    assert.deepEqual(receipt.entries, expected, '服务端须按原顺序读回每个合法键值对');
    assert.equal(receipt.entryCount, 5 * n);
    const betaCount = receipt.entries.filter((p) => p.value === 'beta').length;
    assert.equal(betaCount, 2 * n, '重复值个数必须正确');
    assert.equal(receipt.entries.filter((p) => p.name.startsWith('internal.')).length, 0, '内部项计数为 0');
    const storedText = JSON.stringify(receipt);
    for (const s of secrets) assert.ok(!storedText.includes(s), '秘密值泄漏: ' + s);

    // 2) 幂等：同 token 再 POST
    const before = (await getJson('/api/receipts')).json.receipts.length;
    const r2 = await postJson('/api/receipts', { clientToken: token, entries: submitted });
    const after = (await getJson('/api/receipts')).json.receipts.length;
    assert.equal(r2.json.created, false);
    assert.equal(r2.json.receipt.receiptId, receipt.receiptId);
    assert.equal(before, 1);
    assert.equal(after, 1, '同 token 重试不得新增回执');

    // 3) 断连：武装故障 → 原始 socket 发送（保存后断连）→ 一次 GET 恢复
    const faultToken = `t_${n}_fault`;
    await postJson('/api/fault/next', {});
    await rawPostThenDrop({ clientToken: faultToken, entries: submitted });
    const statsBefore = (await getJson('/api/stats')).json;
    const rec = await getJson(`/api/receipts/${faultToken}`);
    const statsAfter = (await getJson('/api/stats')).json;
    const extra =
      (statsAfter.tokenRequests[faultToken] || 0) - (statsBefore.tokenRequests[faultToken] || 0);
    assert.equal(rec.status, 200);
    assert.match(rec.json.receipt.receiptId, /^R-/);
    assert.deepEqual(rec.json.receipt.entries, expected, '恢复的回执内容须与提交一致');
    assert.equal(extra, 1, '恢复最多一次额外请求，实际: ' + extra);
    const receipts = (await getJson('/api/receipts')).json.receipts;
    assert.equal(receipts.filter((r) => r.clientToken === faultToken).length, 1, '服务端只新增一份故障回执');
    assert.notEqual(rec.json.receipt.receiptId, receipt.receiptId);

    // 4) 主动再发送完全相同内容（新 token）→ 第二个独立编号
    const totalBefore = (await getJson('/api/receipts')).json.receipts.length;
    const r3 = await postJson('/api/receipts', { clientToken: `t_${n}_resend`, entries: submitted });
    const totalAfter = (await getJson('/api/receipts')).json.receipts.length;
    assert.equal(r3.json.created, true);
    assert.notEqual(r3.json.receipt.receiptId, receipt.receiptId);
    assert.notEqual(r3.json.receipt.receiptId, rec.json.receipt.receiptId);
    assert.deepEqual(r3.json.receipt.entries, expected);
    assert.equal(totalAfter, totalBefore + 1, '主动再发送恰好新增一份回执');
  });
}

test('校验边界：坏 JSON / 缺 token / 非数组 / 超长 / 未知 token / 路径穿越', async () => {
  await postJson('/api/reset', {});
  const bad400 = async (label, obj) => {
    const r = await postJson('/api/receipts', obj);
    assert.equal(r.status, 400, label);
  };
  await bad400('缺少 clientToken', { entries: [] });
  await bad400('clientToken 非字符串', { clientToken: 123, entries: [] });
  await bad400('entries 非数组', { clientToken: 't', entries: {} });
  await bad400('条目 name 非法', { clientToken: 't', entries: [{ name: '', value: 'x' }] });
  await bad400('条目 value 非字符串', { clientToken: 't', entries: [{ name: 'a', value: 1 }] });
  await bad400('条目数超上限', { clientToken: 't', entries: Array(5000).fill({ name: 'a', value: 'x' }) });

  // 坏 JSON 原始请求
  const badJson = await fetch(BASE + '/api/receipts', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: '{not-json',
  });
  assert.equal(badJson.status, 400);

  const missing = await getJson('/api/receipts/t_does_not_exist');
  assert.equal(missing.status, 404);

  // 静态资源与路径穿越
  const home = await getJson('/');
  assert.equal(home.status, 200);
  assert.ok(home.text.includes('录入回执'));
  const coreJs = await getJson('/js/core.js');
  assert.ok(coreJs.headers.get('content-type').includes('javascript'));
  // 静态资源与路径穿越：客户端会把 /../server.py 规范化为 /server.py，
  // 服务端扩展名白名单必须拒绝下发 .py 源码（404），前端资源仍 200。
  const traversal = await request('GET', '/../server.py');
  assert.equal(traversal.status, 404, '源码文件不得经静态服务下发');
  assert.ok(!(traversal.text || '').includes('ThreadingHTTPServer'), '不得返回服务端源码');
});

test('静态服务：首页与脚本可通过 loopback 访问', async () => {
  const r = await getJson('/tests/browser-tests.html');
  assert.equal(r.status, 200);
});

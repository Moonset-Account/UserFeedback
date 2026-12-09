import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

import { createConvergenceGate, ConvergenceCode } from '../../src/core/convergence.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '..', '..');
const SERVER_PY = path.join(ROOT, 'server', 'mock_server.py');
const API_PORT = 8137;
const STATIC_PORT = 8138;
const API_BASE = `http://127.0.0.1:${API_PORT}`;
const STATIC_BASE = `http://127.0.0.1:${STATIC_PORT}`;

const PLATES = [
  { id: 'amber', name: '琥珀矿带图版', revision: 'R3' },
  { id: 'blue', name: '蓝河水系图版', revision: 'R1' },
  { id: 'green', name: '绿野林相图版', revision: 'R2' },
];

let apiServer;
let staticServer;
let serverStderr = '';

async function waitForUrl(url, { timeoutMs = 8000, intervalMs = 100 } = {}) {
  const deadline = Date.now() + timeoutMs;
  let lastError;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(url);
      if (response.ok || response.status === 404) return response;
    } catch (error) {
      lastError = error;
    }
    await new Promise((resolve) => setTimeout(resolve, intervalMs));
  }
  throw new Error(`等待 ${url} 超时: ${String(lastError)}`);
}

before(async () => {
  apiServer = spawn('python3', [SERVER_PY, '--host', '127.0.0.1', '--port', String(API_PORT)], {
    cwd: ROOT,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  apiServer.stderr.on('data', (chunk) => {
    serverStderr += String(chunk);
  });
  apiServer.stdout.on('data', () => {});

  staticServer = spawn('python3', ['-m', 'http.server', String(STATIC_PORT), '--bind', '127.0.0.1', '--directory', ROOT], {
    cwd: ROOT,
    stdio: ['ignore', 'ignore', 'pipe'],
  });

  await waitForUrl(`${API_BASE}/api/v1/health`);
  await waitForUrl(`${STATIC_BASE}/index.html`);
});

after(() => {
  apiServer?.kill('SIGTERM');
  staticServer?.kill('SIGTERM');
});

async function getJson(url, init) {
  const response = await fetch(url, init);
  const body = await response.json();
  return { response, body };
}

test('健康检查：服务身份与 450ms 窗口常量', async () => {
  const { response, body } = await getJson(`${API_BASE}/api/v1/health`);
  assert.equal(response.status, 200);
  assert.equal(body.service, 'plate-atlas-mock');
  assert.equal(body.windowMs, 450);
  assert.deepEqual(body.plates, ['amber', 'blue', 'green']);
});

test('目录：三张图版的图版名与修订编号完整', async () => {
  const { body } = await getJson(`${API_BASE}/api/v1/catalog`);
  assert.equal(body.convergenceWindowMs, 450);
  assert.equal(body.plates.length, 3);
  for (const expected of PLATES) {
    const plate = body.plates.find((p) => p.id === expected.id);
    assert.ok(plate, `缺少图版 ${expected.id}`);
    assert.equal(plate.name, expected.name);
    assert.equal(plate.revision, expected.revision);
    assert.match(plate.color, /^#[0-9a-fA-F]{6}$/);
  }
});

for (const plate of PLATES) {
  test(`合同 [${plate.id}]：坐标与注名是独立地址，响应携带同名同修订，数据引用完整`, async () => {
    const coordUrl = `${API_BASE}/api/v1/plates/${plate.id}/coordinates`;
    const annUrl = `${API_BASE}/api/v1/plates/${plate.id}/annotations`;

    const [coordResult, annResult] = await Promise.all([getJson(coordUrl), getJson(annUrl)]);
    const { response: cRes, body: coord } = coordResult;
    const { response: aRes, body: ann } = annResult;

    assert.equal(cRes.status, 200);
    assert.equal(aRes.status, 200);
    assert.equal(cRes.headers.get('x-plate-id'), plate.id);
    assert.equal(cRes.headers.get('x-plate-revision'), plate.revision);
    assert.equal(aRes.headers.get('x-plate-id'), plate.id);
    assert.equal(aRes.headers.get('x-plate-revision'), plate.revision);
    assert.equal(cRes.headers.get('x-convergence-window-ms'), '450');

    for (const env of [coord, ann]) {
      assert.equal(env.ok, true);
      assert.equal(env.plateId, plate.id);
      assert.equal(env.plateName, plate.name);
      assert.equal(env.revision, plate.revision);
      assert.equal(env.coordinateSystem, 'LOCAL-GRID-1000x640');
      assert.equal(env.synthetic, true);
    }
    assert.equal(coord.content, 'coordinates');
    assert.equal(ann.content, 'annotations');
    assert.ok(coord.features.length >= 8, '坐标要素不应为空');
    assert.ok(ann.labels.length >= 8, '注名不应为空');

    // 真实数据完整性：每条注名的 ref 都能在坐标要素 id 中找到。
    const featureIds = new Set(coord.features.map((f) => f.id));
    for (const label of ann.labels) {
      assert.ok(featureIds.has(label.ref), `注名 ${label.id} 引用了不存在的坐标要素 ${label.ref}`);
      assert.ok(typeof label.text === 'string' && label.text.length > 0);
      assert.ok(Number.isFinite(label.x) && Number.isFinite(label.y));
    }
  });
}

test('性能合同：一组两个请求并发，450ms 窗口内全部到齐；注名延迟真实存在', async () => {
  await getJson(`${API_BASE}/api/v1/_reset`);
  const t0 = performance.now();
  let coordMs = 0;
  let annMs = 0;

  const coordPromise = (async () => {
    const start = performance.now();
    const res = await fetch(`${API_BASE}/api/v1/plates/amber/coordinates`);
    await res.json();
    coordMs = performance.now() - start;
  })();
  const annPromise = (async () => {
    const start = performance.now();
    const res = await fetch(`${API_BASE}/api/v1/plates/amber/annotations`);
    await res.json();
    annMs = performance.now() - start;
  })();

  await Promise.all([coordPromise, annPromise]);
  const bothArrivedMs = performance.now() - t0;

  assert.ok(coordMs < 200, `坐标应快速返回，实际 ${coordMs}ms`);
  assert.ok(annMs >= 140, `注名应模拟较慢传输（默认约 160ms），实际 ${annMs}ms`);
  assert.ok(bothArrivedMs < 450, `两个请求应在 450ms 汇合窗口内到齐，实际 ${bothArrivedMs}ms`);
  // 输出实测值，便于核验性能余量（测试运行器会打印 stdout？用 console.log 会被收集）
  console.log(`[perf] amber pair: coords=${coordMs.toFixed(0)}ms annotations=${annMs.toFixed(0)}ms both=${bothArrivedMs.toFixed(0)}ms (window=450ms)`);
});

test('台账验收：只打开琥珀与蓝两张后，绿图版请求数为零且计数精确', async () => {
  await getJson(`${API_BASE}/api/v1/_reset`);
  await Promise.all([
    getJson(`${API_BASE}/api/v1/plates/amber/coordinates`),
    getJson(`${API_BASE}/api/v1/plates/amber/annotations`),
  ]);
  await Promise.all([
    getJson(`${API_BASE}/api/v1/plates/blue/coordinates`),
    getJson(`${API_BASE}/api/v1/plates/blue/annotations`),
  ]);

  const { body: ledger } = await getJson(`${API_BASE}/api/v1/_ledger`);
  assert.equal(ledger.counts['amber:coordinates'], 1);
  assert.equal(ledger.counts['amber:annotations'], 1);
  assert.equal(ledger.counts['blue:coordinates'], 1);
  assert.equal(ledger.counts['blue:annotations'], 1);
  assert.equal(ledger.counts['green:coordinates'] ?? 0, 0);
  assert.equal(ledger.counts['green:annotations'] ?? 0, 0);
  assert.equal(ledger.events.length, 4);
  for (const event of ledger.events) {
    assert.equal(event.status, '200');
    assert.ok(event.elapsedMs >= 0);
    assert.ok(PLATES.some((p) => p.id === event.plateId));
  }
});

test('边界故障 stale-revision：旧修订响应被汇合门拒绝为 IDENTITY_MISMATCH', async () => {
  const gate = createConvergenceGate({ windowMs: 450 });
  const expected = PLATES[0];
  const join = gate.join(
    {
      coordinates: getJson(`${API_BASE}/api/v1/plates/amber/coordinates?fault=stale-revision`).then((r) => r.body),
      annotations: getJson(`${API_BASE}/api/v1/plates/amber/annotations?fault=stale-revision`).then((r) => r.body),
    },
    expected,
  );
  await assert.rejects(join, (error) => error.code === ConvergenceCode.MISMATCH);
});

test('边界故障 split-revision：坐标 R3、注名 R9 被拒绝，绝不可能拼出图层', async () => {
  const gate = createConvergenceGate({ windowMs: 450 });
  const join = gate.join(
    {
      coordinates: getJson(`${API_BASE}/api/v1/plates/amber/coordinates?fault=split-revision`).then((r) => r.body),
      annotations: getJson(`${API_BASE}/api/v1/plates/amber/annotations?fault=split-revision`).then((r) => r.body),
    },
    PLATES[0],
  );
  await assert.rejects(join, (error) => {
    assert.equal(error.code, ConvergenceCode.MISMATCH);
    assert.ok(error.details.problems.some((p) => p.includes('R9-STALE')));
    return true;
  });
});

test('边界故障 slow-labels：注名 700ms 未到齐，450ms 汇合门超时', async () => {
  const controller = new AbortController();
  const gate = createConvergenceGate({ windowMs: 450 });
  const t0 = performance.now();
  const join = gate.join(
    {
      coordinates: getJson(`${API_BASE}/api/v1/plates/blue/coordinates`).then((r) => r.body),
      annotations: fetch(`${API_BASE}/api/v1/plates/blue/annotations?fault=slow-labels`, { signal: controller.signal })
        .then((r) => r.json()),
    },
    PLATES[1],
  );
  await assert.rejects(join, (error) => {
    assert.equal(error.code, ConvergenceCode.TIMEOUT);
    assert.ok(error.details.elapsed >= 440, `应在窗口附近超时，实测 ${error.details.elapsed}ms`);
    return true;
  });
  console.log(`[boundary] slow-labels gate timeout after ${(performance.now() - t0).toFixed(0)}ms`);
  controller.abort();
});

test('边界故障 slow-labels 服务端语义：坐标分支仍 200，注名分支延迟约 700ms 且信封合法', async () => {
  const coordStart = performance.now();
  const coord = await getJson(`${API_BASE}/api/v1/plates/amber/coordinates?fault=slow-labels`);
  const coordMs = performance.now() - coordStart;
  assert.equal(coord.response.status, 200, 'slow-labels 不应把坐标分支变成 400');
  assert.equal(coord.body.plateId, 'amber');
  assert.equal(coord.body.revision, 'R3');
  assert.ok(coordMs < 200, `坐标分支不应被 slow-labels 拖慢，实测 ${coordMs}ms`);

  const annStart = performance.now();
  const ann = await getJson(`${API_BASE}/api/v1/plates/amber/annotations?fault=slow-labels`);
  const annMs = performance.now() - annStart;
  assert.equal(ann.response.status, 200);
  assert.equal(ann.body.revision, 'R3', 'slow-labels 只改延迟，不改修订身份');
  assert.equal(ann.body.faultInjected, 'slow-labels');
  assert.ok(annMs >= 650, `注名分支应被延迟到超过 450ms 窗口，实测 ${annMs}ms`);
  console.log(`[boundary] slow-labels server: coords=${coordMs.toFixed(0)}ms ann=${annMs.toFixed(0)}ms`);
});

test('错误地址：未知图版与未知内容返回 404 信封', async () => {
  const unknownPlate = await fetch(`${API_BASE}/api/v1/plates/violet/coordinates`);
  assert.equal(unknownPlate.status, 404);
  const unknownPlateBody = await unknownPlate.json();
  assert.equal(unknownPlateBody.ok, false);

  const unknownKind = await fetch(`${API_BASE}/api/v1/plates/amber/geometry`);
  assert.equal(unknownKind.status, 404);
});

test('纯静态服务器：入口 HTML、ES 模块、CSS 与 JSON 数据均可直接打开', async () => {
  const index = await fetch(`${STATIC_BASE}/index.html`);
  assert.equal(index.status, 200);
  const html = await index.text();
  assert.ok(html.includes('图版浏览器'));
  assert.ok(html.includes('./src/ui/browser.js'));

  const moduleRes = await fetch(`${STATIC_BASE}/src/ui/browser.js`);
  assert.equal(moduleRes.status, 200);
  assert.match(moduleRes.headers.get('content-type'), /javascript/);

  const cssRes = await fetch(`${STATIC_BASE}/assets/styles.css`);
  assert.equal(cssRes.status, 200);
  assert.match(cssRes.headers.get('content-type'), /text\/css/);

  const greenAnn = await getJson(`${STATIC_BASE}/data/plates/green/annotations.json`);
  assert.equal(greenAnn.response.status, 200);
  assert.equal(greenAnn.body.plateId, 'green');
  assert.equal(greenAnn.body.revision, 'R2');

  // 静态服务器上不存在 /api/v1/health -> 前端探测后回退静态传输（404 是预期路径）。
  const healthOnStatic = await fetch(`${STATIC_BASE}/api/v1/health`);
  assert.equal(healthOnStatic.status, 404);
});

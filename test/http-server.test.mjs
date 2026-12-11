import test from 'node:test';
import assert from 'node:assert/strict';
import http from 'node:http';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createServer } from '../server.mjs';
import { BUILDS, DRAFT_CANARIES } from '../shared/fixture-constants.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

async function withServer(t, fn) {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'thumb-http-'));
  const captureFile = path.join(tmpDir, 'captured.jsonl');
  const server = createServer({ captureFile, log: () => {} });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const port = server.address().port;
  const base = `http://127.0.0.1:${port}`;
  t.after(async () => {
    await new Promise((resolve) => server.close(resolve));
    fs.rmSync(tmpDir, { recursive: true, force: true });
  });
  await fn({ base, port, captureFile });
}

function rawRequest(port, requestPath, method = 'GET') {
  return new Promise((resolve, reject) => {
    const req = http.request({ host: '127.0.0.1', port, path: requestPath, method }, (res) => {
      const chunks = [];
      res.on('data', (c) => chunks.push(c));
      res.on('end', () => resolve({ status: res.statusCode, headers: res.headers, body: Buffer.concat(chunks) }));
    });
    req.on('error', reject);
    req.end();
  });
}

test('HTTP：健康检查、公开入口、诊断页与静态资源 200', async (t) => {
  await withServer(t, async ({ base }) => {
    const health = await fetch(`${base}/api/health`).then((r) => r.json());
    assert.equal(health.ok, true);

    const pub = await fetch(`${base}/web/index.html`);
    assert.equal(pub.status, 200);
    assert.match(pub.headers.get('content-type'), /text\/html/);
    const pubHtml = await pub.text();
    assert.ok(pubHtml.includes('缩略图预览'));

    const diag = await fetch(`${base}/internal/diagnostic.html`);
    assert.equal(diag.status, 200);
    const appJs = await fetch(`${base}/web/public-app.js`);
    assert.equal(appJs.status, 200);
    assert.match(appJs.headers.get('content-type'), /text\/javascript/);
    const worker = await fetch(`${base}/web/workers/thumb-a.bundle.js`);
    assert.equal(worker.status, 200);
    assert.equal(worker.headers.get('content-length'), String((await worker.arrayBuffer()).byteLength));
  });
});

test('HTTP：两份定位资料可解析、字节各自≤1024 且合计≤2048，headline 坐标正确', async (t) => {
  await withServer(t, async ({ base }) => {
    let total = 0;
    for (const build of BUILDS) {
      const res = await fetch(`${base}${build.mapUrl}`);
      assert.equal(res.status, 200);
      const buf = await res.arrayBuffer();
      const bytes = buf.byteLength;
      assert.equal(Number(res.headers.get('content-length')), bytes);
      assert.ok(bytes <= 1024, `${build.id} map ${bytes} > 1024`);
      total += bytes;
      const doc = JSON.parse(new TextDecoder().decode(buf));
      assert.equal(doc.fp, build.fp);
      const w42 = doc.rows.find((r) => r.e === 'thumb-worker/renderThumbnail' && r.l === 42);
      assert.ok(w42);
      assert.equal(w42.n, build.id === 'A' ? 7 : 11);
      const m42 = doc.rows.find((r) => r.e === 'main/renderThumbnail' && r.l === 42);
      assert.equal(m42.n, build.id === 'A' ? 33 : 47);
    }
    assert.ok(total <= 2048, `合计 ${total} > 2048`);
  });
});

test('HTTP：收集端点只落盘三字段报告；多余字段被剥离；非法载荷 422', async (t) => {
  await withServer(t, async ({ base, captureFile }) => {
    const payload = {
      fp: BUILDS[0].fp,
      entry: 'thumb-worker/renderThumbnail',
      line: 42,
      sourceText: DRAFT_CANARIES[0], // 即使上游误带私有正文，收集器也不落盘
      stack: 'secret stack',
    };
    const res = await fetch(`${base}/api/reports`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(payload) });
    assert.equal(res.status, 200);
    const lines = fs.readFileSync(captureFile, 'utf8').trim().split('\n');
    assert.equal(lines.length, 1);
    const envelope = JSON.parse(lines[0]);
    assert.deepEqual(Object.keys(envelope.report).sort(), ['entry', 'fp', 'line']);
    assert.equal(envelope.report.sourceText, undefined);
    assert.equal(fs.readFileSync(captureFile, 'utf8').includes(DRAFT_CANARIES[0]), false);

    const bad = await fetch(`${base}/api/reports`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ fp: 'x', entry: 'e' }) });
    assert.equal(bad.status, 422);
  });
});

test('HTTP：路径穿越被拒（403/404），不会读到工作区外文件', async (t) => {
  await withServer(t, async ({ port }) => {
    const traversal = await rawRequest(port, '/%2e%2e/%2e%2e/etc/passwd');
    assert.ok([403, 404].includes(traversal.status), `got ${traversal.status}`);
    assert.ok(!traversal.body.toString().includes('root:'));
    const dotdot = await rawRequest(port, '/../../../etc/passwd');
    assert.ok([403, 404].includes(dotdot.status));
  });
});

test('静态边界：web/ 公开端文件不含内部资料路径或完整源稿标记', () => {
  const webDir = path.join(ROOT, 'web');
  const files = [];
  const walk = (dir) => {
    for (const name of fs.readdirSync(dir)) {
      const abs = path.join(dir, name);
      if (fs.statSync(abs).isDirectory()) walk(abs);
      else files.push(abs);
    }
  };
  walk(webDir);
  const forbiddenPatterns = [
    /internal\/maps/,
    /internal\/drafts/,
    /build-[ab]\.map\.json/,
    /DRAFT-JIA|DRAFT-YI/,
    /CANARY_JIA_7f3a91e0a2_PRIVATE_BODY|CANARY_YI_2b8d55f7c1_PRIVATE_BODY/,
  ];
  for (const file of files) {
    const text = fs.readFileSync(file, 'utf8');
    for (const re of forbiddenPatterns) {
      assert.ok(!re.test(text), `${path.relative(ROOT, file)} 命中公开端禁含模式 ${re}`);
    }
  }
});

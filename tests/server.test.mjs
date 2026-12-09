// 本地静态服务器测试：库级 HTTP 行为 + `node scripts/serve.mjs` CLI 冒烟。
import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { startStaticServer } from '../scripts/serve.mjs';

const here = resolve(fileURLToPath(import.meta.url), '..');
const root = resolve(here, '..');
const UNITS_BYTES = Buffer.byteLength(readFileSync(resolve(root, 'shared/units.js')));

test('静态服务器：入口、公共运行时、组件模块的状态/MIME/长度/缓存头正确', async () => {
  const server = await startStaticServer({ port: 0, quiet: true });
  try {
    const base = server.baseUrl;

    const index = await fetch(base + '/index.html');
    assert.equal(index.status, 200);
    assert.match(index.headers.get('content-type') || '', /text\/html/);

    const units = await fetch(base + '/shared/units.js');
    assert.equal(units.status, 200, 'shared/units.js 应可访问');
    assert.match(units.headers.get('content-type') || '', /javascript/, 'ES 模块必须是 JavaScript MIME');
    assert.equal(Number(units.headers.get('content-length')), UNITS_BYTES);
    assert.equal(units.headers.get('cache-control'), 'no-store');
    const unitsBody = await units.text();
    assert.equal(Buffer.byteLength(unitsBody), UNITS_BYTES, '响应正文必须与磁盘字节数一致');
    assert.ok(UNITS_BYTES <= 1536);

    const jia = await fetch(base + '/components/jia-metric/index.js');
    assert.equal(jia.status, 200);
    assert.match(jia.headers.get('content-type') || '', /javascript/);

    const yi = await fetch(base + '/components/yi-imperial/index.js');
    assert.equal(yi.status, 200);

    const missing = await fetch(base + '/does-not-exist.js');
    assert.equal(missing.status, 404);

    // 路径穿越不得读到根目录之外的文件。
    const traversal = await fetch(base + '/../../../../etc/passwd');
    assert.ok([403, 404].includes(traversal.status), `穿越请求应被拒绝，实际 ${traversal.status}`);

    const pkg = await fetch(base + '/package.json');
    assert.equal(pkg.status, 200);
    const pkgJson = await pkg.json();
    assert.equal(pkgJson.type, 'module');
  } finally {
    await server.close();
  }
});

test('CLI 冒烟：node scripts/serve.mjs --port=0 能启动并返回入口页', { timeout: 30000 }, async () => {
  const child = spawn(process.execPath, [resolve(root, 'scripts/serve.mjs'), '--port=0'], {
    cwd: root,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let stdout = '';
  let stderr = '';
  child.stdout.on('data', (d) => { stdout += d.toString(); });
  child.stderr.on('data', (d) => { stderr += d.toString(); });

  const port = await new Promise((resolvePort, rejectPort) => {
    const deadline = Date.now() + 15000;
    const timer = setInterval(() => {
      const m = stdout.match(/http:\/\/127\.0\.0\.1:(\d+)\//);
      if (m) { clearInterval(timer); resolvePort(Number(m[1])); }
      else if (Date.now() > deadline) { clearInterval(timer); rejectPort(new Error('CLI 未在 15s 内打印地址。stdout=' + stdout + ' stderr=' + stderr)); }
    }, 100);
  });

  try {
    const res = await fetch(`http://127.0.0.1:${port}/index.html`);
    assert.equal(res.status, 200);
    const html = await res.text();
    assert.match(html, /校准组件并排工作台/);
    assert.match(html, /"units":\s*"\.\/shared\/units\.js"/);
  } finally {
    child.kill('SIGTERM');
    await new Promise((r) => setTimeout(r, 300));
    try { child.kill('SIGKILL'); } catch { /* noop */ }
  }
});

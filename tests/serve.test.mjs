// 入口冒烟：按 README 里的命令启动 tools/serve.mjs（子进程），确认浏览器入口可用。
import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import http from 'node:http';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

function get(port, p) {
  return new Promise((resolve, reject) => {
    http.get({ host: '127.0.0.1', port, path: p, agent: false, headers: { Connection: 'close' } }, (res) => {
      const chunks = [];
      res.on('data', (c) => chunks.push(c));
      res.on('end', () => resolve({ status: res.statusCode, headers: res.headers, body: Buffer.concat(chunks).toString('utf8') }));
    }).on('error', reject);
  });
}

test('tools/serve.mjs 能在回环地址启动并提供入口、脚本与样例', async (t) => {
  const port = 8900 + Math.floor(Math.random() * 90);
  const child = spawn(process.execPath, [path.join(ROOT, 'tools/serve.mjs'), String(port)], {
    stdio: ['ignore', 'pipe', 'pipe'],
    cwd: ROOT,
  });
  let out = '';
  child.stdout.on('data', (d) => { out += d; });
  child.stderr.on('data', (d) => { out += d; });
  t.after(() => new Promise((resolve) => {
    child.kill('SIGKILL');
    if (child.exitCode !== null) resolve();
    else child.on('close', resolve);
  }));

  const start = Date.now();
  while (!out.includes(`http://127.0.0.1:${port}/`)) {
    if (Date.now() - start > 15000) throw new Error(`服务未就绪，输出：${out}`);
    await new Promise((r) => setTimeout(r, 100));
  }

  const page = await get(port, '/');
  assert.equal(page.status, 200);
  assert.match(page.headers['content-type'], /text\/html/);
  assert.match(page.body, /发布台/);
  assert.match(page.body, /Content-Security-Policy/);

  const app = await get(port, '/app.js');
  assert.equal(app.status, 200);
  assert.match(app.headers['content-type'], /javascript/);

  const index = await get(port, '/fixtures/index.json');
  assert.equal(index.status, 200);
  const parsed = JSON.parse(index.body);
  assert.equal(parsed.builds.length, 2);
  assert.ok(parsed.revision);

  const ui = await get(port, '/fixtures/build-a/assets/ui.js');
  assert.equal(ui.status, 200);
  assert.equal(Buffer.byteLength(ui.body), 128);
});

test('tools/serve.mjs 拒绝绑定非回环地址', async () => {
  const child = spawn(process.execPath, [path.join(ROOT, 'tools/serve.mjs'), '0'], {
    stdio: ['ignore', 'pipe', 'pipe'],
    cwd: ROOT,
    env: { ...process.env, HOST: '0.0.0.0' },
  });
  let out = '';
  child.stdout.on('data', (d) => { out += d; });
  child.stderr.on('data', (d) => { out += d; });
  const code = await new Promise((resolve) => child.on('close', resolve));
  assert.equal(code, 1);
  assert.match(out, /只允许绑定回环地址/);
});

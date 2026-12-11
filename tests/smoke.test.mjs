// 冒烟：真实启动本地服务，核对入口、样例资源可获取，内部材料不可获取。
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createServer } from '../tools/serve.mjs';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

let server;
let base;

before(async () => {
  server = createServer();
  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', resolve);
  });
  base = `http://127.0.0.1:${server.address().port}`;
});

after(async () => {
  await new Promise((resolve) => server.close(resolve));
});

test('冒烟：入口与全部随题资源可获取', async () => {
  const manifest = await (await fetch(base + '/data/manifest.json')).json();
  const targets = [
    '/',
    '/app/main.js',
    '/app/verify.js',
    '/app/registry.js',
    '/app/canonical.js',
    '/app/styles.css',
    '/data/manifest.json',
    '/data/notes.json',
    ...manifest.keys.map((k) => `/pub/${manifest.institution}/${k.fingerprint}.json`),
  ];
  for (const path of targets) {
    const res = await fetch(base + path);
    assert.equal(res.status, 200, `${path} 应可获取`);
    assert.ok((await res.arrayBuffer()).byteLength > 0, `${path} 不应为空`);
  }
});

test('冒烟：npm run serve 同款入口脚本可独立启动并响应', async () => {
  const child = spawn(process.execPath, [path.join(root, 'tools/serve.mjs'), '--port', '0'], {
    cwd: root,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let out = '';
  child.stdout.on('data', (d) => { out += d.toString(); });
  let err = '';
  child.stderr.on('data', (d) => { err += d.toString(); });
  try {
    const deadline = Date.now() + 10000;
    while (!/http:\/\/127\.0\.0\.1:\d+\//.test(out) && Date.now() < deadline) {
      await new Promise((r) => setTimeout(r, 50));
    }
    const match = out.match(/http:\/\/127\.0\.0\.1:(\d+)\//);
    assert.ok(match, `入口脚本应打印本地地址，实际输出：${out} ${err}`);
    const origin = `http://127.0.0.1:${match[1]}`;
    const res = await fetch(origin + '/');
    assert.equal(res.status, 200);
    assert.match(await res.text(), /轮换窗口/);
  } finally {
    child.kill('SIGTERM');
    await new Promise((resolve) => child.once('exit', resolve));
  }
});

test('冒烟：内部发签材料与管理文件不可获取', async () => {
  for (const denied of [
    '/fixtures/internal/signing-material.json',
    '/../fixtures/internal/signing-material.json',
    '/package.json',
    '/tools/serve.mjs',
  ]) {
    const res = await fetch(base + denied, { redirect: 'manual' });
    const text = await res.text();
    assert.equal(res.status, 404, `${denied} 应 404`);
    assert.equal(text.includes('privateJwk'), false, `${denied} 不得泄露私钥`);
  }
});

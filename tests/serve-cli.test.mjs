/**
 * serve-cli.test.mjs —— 以子进程启动 scripts/serve.mjs CLI，验证真实静态服务、
 * Range(206) 响应头/体与 JSONL 访问日志。与 audition.test.mjs 中的进程内服务器互补。
 */

import { test, after } from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import net from 'node:net';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, '..');
const cliPath = path.join(root, 'scripts', 'serve.mjs');

function getFreePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.listen(0, '127.0.0.1', () => {
      const { port } = server.address();
      server.close(() => resolve(port));
    });
    server.on('error', reject);
  });
}

async function waitForHttp(base, timeoutMs = 8000) {
  const deadline = Date.now() + timeoutMs;
  let lastError;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(`${base}/`);
      if (res.ok) return;
      lastError = new Error(`HTTP ${res.status}`);
    } catch (err) {
      lastError = err;
    }
    await new Promise((resolve) => setTimeout(resolve, 150));
  }
  throw new Error(`server did not become ready: ${lastError?.message ?? lastError}`);
}

test('serve.mjs CLI：首页、manifest、Range 206 与 JSONL 日志均正确', async () => {
  const port = await getFreePort();
  const base = `http://127.0.0.1:${port}`;
  const child = spawn(process.execPath, [cliPath, '--port', String(port), '--host', '127.0.0.1'], {
    cwd: root,
    env: process.env,
  });

  let output = '';
  child.stdout.on('data', (chunk) => { output += chunk.toString(); });
  child.stderr.on('data', (chunk) => { output += chunk.toString(); });

  try {
    await waitForHttp(base);

    const indexRes = await fetch(`${base}/`);
    assert.equal(indexRes.status, 200);
    const html = await indexRes.text();
    assert.ok(html.includes('相邻试听点'));
    assert.ok(html.includes('./assets/app.js'));

    const manifestRes = await fetch(`${base}/samples/manifest.json`);
    assert.equal(manifestRes.status, 200);
    const manifest = await manifestRes.json();
    assert.equal(manifest.coveredBytes, 4224);

    const rangeRes = await fetch(`${base}/samples/raw-audio.pcm`, {
      headers: { Range: 'bytes=100-199' },
    });
    assert.equal(rangeRes.status, 206);
    assert.equal(rangeRes.headers.get('content-range'), 'bytes 100-199/28800');
    assert.equal(rangeRes.headers.get('accept-ranges'), 'bytes');
    const body = new Uint8Array(await rangeRes.arrayBuffer());
    assert.equal(body.length, 100);

    // 非法 Range → 416
    const bad = await fetch(`${base}/samples/raw-audio.pcm`, { headers: { Range: 'bytes=99999-200000' } });
    assert.equal(bad.status, 416);

    await new Promise((resolve) => setTimeout(resolve, 250));
    assert.ok(output.includes('"path":"/samples/raw-audio.pcm"'), `日志应包含 PCM 请求：\n${output}`);
    assert.ok(output.includes('"status":206'));
    assert.ok(output.includes('"servedBytes":100'));
  } finally {
    child.kill('SIGTERM');
    await new Promise((resolve) => {
      const timer = setTimeout(resolve, 3000);
      child.on('exit', () => { clearTimeout(timer); resolve(); });
    });
  }
});

after(() => {
  // 确保没有遗留子进程（测试内已 kill；此处仅为运行器收尾）
});

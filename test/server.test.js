import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { setTimeout as delay } from 'node:timers/promises';
import { startServer } from '../server.js';

const ROOT = fileURLToPath(new URL('..', import.meta.url));

async function get(url) {
  const res = await fetch(url);
  return {
    status: res.status,
    type: res.headers.get('content-type'),
    body: await res.text(),
  };
}

test('静态服务可打开入口页与模块', async (t) => {
  const { server, url } = await startServer({ port: 0 });
  t.after(() => server.close());

  const index = await get(url);
  assert.equal(index.status, 200);
  assert.match(index.type, /text\/html/);
  assert.match(index.body, /同一地址/);
  assert.match(index.body, /app\.js/);

  const app = await get(new URL('app.js', url));
  assert.equal(app.status, 200);
  assert.match(app.type, /javascript/);

  const proof = await get(new URL('src/proof.js', url));
  assert.equal(proof.status, 200);

  const transport = await get(new URL('src/transport.js', url));
  assert.equal(transport.status, 200);

  const css = await get(new URL('styles.css', url));
  assert.equal(css.status, 200);
  assert.match(css.type, /text\/css/);
});

test('静态服务不越界，不返回外部文件', async (t) => {
  const { server, url } = await startServer({ port: 0 });
  t.after(() => server.close());
  const res = await fetch(new URL('../../../../../etc/hosts', url));
  assert.equal(res.status === 404 || res.status === 403, true);
});

test('静态入口只绑定 localhost，方法受限', async (t) => {
  const { server, url } = await startServer({ port: 0 });
  t.after(() => server.close());
  assert.match(url, /^http:\/\/127\.0\.0\.1:/);
  const res = await fetch(url, { method: 'POST' });
  assert.equal(res.status, 405);
});

test('node server.js 作为入口可启动并服务入口页', async (t) => {
  const port = 4371;
  const child = spawn(process.execPath, ['server.js'], {
    cwd: ROOT,
    env: { ...process.env, PORT: String(port) },
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  t.after(() => child.kill());

  let stdout = '';
  child.stdout.on('data', (d) => (stdout += d));

  let ok = false;
  for (let i = 0; i < 40 && !ok; i += 1) {
    await delay(100);
    try {
      const res = await fetch(`http://127.0.0.1:${port}/`);
      ok = res.status === 200 && (await res.text()).includes('同一地址');
    } catch {
      // 尚未监听，继续等
    }
  }
  assert.equal(ok, true, `服务未就绪，stdout=${stdout}`);
  assert.match(stdout, /127\.0\.0\.1/);
});

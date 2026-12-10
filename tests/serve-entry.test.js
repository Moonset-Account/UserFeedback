import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { setTimeout as delay } from 'node:timers/promises';
import { fileURLToPath } from 'node:url';
import { resolve } from 'node:path';

const ROOT = resolve(fileURLToPath(new URL('..', import.meta.url)));

function pickPort() {
  return 8300 + Math.floor(Math.random() * 300);
}

test('文档中的启动命令可直接打开浏览器入口', async () => {
  const port = pickPort();
  const child = spawn(process.execPath, ['tools/serve.js'], {
    cwd: ROOT,
    env: { ...process.env, PORT: String(port) },
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let out = '';
  child.stdout.on('data', (d) => { out += d; });
  child.stderr.on('data', (d) => { out += d; });

  try {
    let ready = false;
    for (let i = 0; i < 100; i++) {
      try {
        const r = await fetch(`http://127.0.0.1:${port}/`, { signal: AbortSignal.timeout(400) });
        if (r.ok) { ready = true; break; }
      } catch { /* retry */ }
      await delay(50);
    }
    assert.equal(ready, true, '启动后应可访问入口\n' + out.slice(-800));
    assert.match(out, new RegExp(`127\\.0\\.0\\.1:${port}`), '应打印可用于浏览器的本地地址');

    const html = await (await fetch(`http://127.0.0.1:${port}/`)).text();
    assert.match(html, /<title>校准台/);
    assert.match(html, /app\.js/);

    // 确认只监听回环：外网地址不应可达（不做外部探测，只校验启动输出/绑定参数）。
    assert.match(out, /仅绑定 127\.0\.0\.1/);
  } finally {
    child.kill('SIGTERM');
    await delay(120);
    if (!child.killed) child.kill('SIGKILL');
  }
});

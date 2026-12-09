// 验证 README 记载的静态服务入口 tools/serve.mjs 本身可启动并正确提供 web/：
// 由测试进程 spawn 真实的 node tools/serve.mjs <port>，再用 fetch 做 HTTP 核验。
import { describe, test, after } from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const serveScript = join(here, '..', 'tools', 'serve.mjs');
const PORT = 40000 + Math.floor(Math.random() * 20000);
const BASE = `http://127.0.0.1:${PORT}`;

async function waitForReady(url, timeoutMs = 8000) {
  const deadline = Date.now() + timeoutMs;
  let lastError = null;
  while (Date.now() < deadline) {
    try {
      const response = await fetch(url);
      if (response.ok) return response;
      lastError = new Error(`HTTP ${response.status}`);
    } catch (error) {
      lastError = error;
    }
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  throw new Error(`静态服务器未在 ${timeoutMs}ms 内就绪：${lastError?.message ?? lastError}`);
}

describe('本地 HTTP 静态服务入口 tools/serve.mjs', () => {
  let child = null;

  after(() => {
    if (child && !child.killed) child.kill('SIGTERM');
  });

  test('启动后入口页、精确字节包、404 行为均正确', { timeout: 30000 }, async () => {
    child = spawn(process.execPath, [serveScript, String(PORT)], {
      stdio: ['ignore', 'pipe', 'pipe']
    });
    let stderr = '';
    child.stderr.on('data', (chunk) => { stderr += chunk.toString('utf8'); });
    child.on('error', (error) => { throw error; });

    const indexResponse = await waitForReady(`${BASE}/index.html`);
    const html = await indexResponse.text();
    assert.match(html, /双厅交错展签/);
    assert.match(html, /<script type="module" src="\.\/app\.js"><\/script>/);

    const hall2 = await fetch(`${BASE}/i18n/hall2.fr-CA.js`);
    assert.equal(hall2.status, 200);
    assert.match(hall2.headers.get('content-type') ?? '', /javascript/);
    const hall2Body = Buffer.from(await hall2.arrayBuffer());
    assert.equal(hall2Body.length, 512);

    const common = await fetch(`${BASE}/i18n/common.fr-CA.js`);
    assert.equal(Buffer.from(await common.arrayBuffer()).length, 384);

    // 德语包文件由静态服务提供（磁盘上存在），但应用冷走读不会请求它。
    const de = await fetch(`${BASE}/i18n/de/de.main.js`);
    assert.equal(de.status, 200);
    assert.equal(Buffer.from(await de.arrayBuffer()).length, 600);

    const missing = await fetch(`${BASE}/i18n/no-such-package.js`);
    assert.equal(missing.status, 404);

    child.kill('SIGTERM');
    child = null;
    // 给退出一点时间，避免句柄泄漏影响后续测试文件。
    await new Promise((resolve) => setTimeout(resolve, 200));
    assert.equal(stderr.includes('Error'), false, `服务器 stderr 出现错误：${stderr}`);
  });
});

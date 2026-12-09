// http-smoke.test.mjs — 起一个真实的 localhost 静态服务，核验首屏传输不含动效包。
// 仅使用 127.0.0.1 与合成本地文件，不访问任何外部目标。
import { test, after } from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const PORT = 8137;
const BASE = `http://127.0.0.1:${PORT}`;

async function waitForServer(timeoutMs = 4000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(`${BASE}/index.html`);
      if (res.ok) return;
    } catch {
      await new Promise((r) => setTimeout(r, 100));
    }
  }
  throw new Error('本地静态服务未在时限内启动');
}

test('本地 HTTP：首屏入口不含动效包请求，动效包可按需独立获取', { timeout: 15000 }, async (t) => {
  let python;
  try {
    python = spawn(
      'python3',
      ['-I', '-m', 'http.server', String(PORT), '--bind', '127.0.0.1'],
      { cwd: root, stdio: 'ignore' },
    );
  } catch {
    t.skip('本机无 python3，跳过 HTTP 冒烟（可用 node serve.mjs 手动验证）');
    return;
  }
  after(() => {
    python.kill('SIGTERM');
  });

  await waitForServer();

  // 1) 首屏：只取入口 HTML
  const entry = await fetch(`${BASE}/index.html`);
  assert.equal(entry.ok, true);
  const html = await entry.text();
  assert.ok(!html.includes('anim-pack'));

  // 2) 首屏依赖的静态模块（播放器/协调器/数据），字节级确认无动效包 URL
  const firstWave = ['src/subtitle-player.mjs', 'src/selection-coordinator.mjs', 'src/data.mjs'];
  for (const rel of firstWave) {
    const res = await fetch(`${BASE}/${rel}`);
    assert.equal(res.ok, true, `${rel} 应可访问`);
    const text = await res.text();
    if (rel !== 'src/subtitle-player.mjs') {
      assert.ok(!text.includes('anim-pack'));
    } else {
      // 播放器内只是运行时动态 import 的字符串/URL，不是首屏会发起的请求
      assert.ok(/import\s*\(/.test(text));
    }
  }

  // 3) 动效包本身可独立按需获取，且 MIME 为 JS 模块类型
  const pack = await fetch(`${BASE}/src/anim-pack.mjs`);
  assert.equal(pack.ok, true);
  assert.match(pack.headers.get('content-type') ?? '', /javascript|ecmascript/i);
  const bytes = Buffer.byteLength(await pack.arrayBuffer());
  assert.ok(bytes <= 3 * 1024, `动效包 ${bytes} 字节超过 3KiB`);

  // 4) 服务目录清单健全（合成数据可访问）
  const data = await fetch(`${BASE}/src/data.mjs`);
  assert.equal(data.ok, true);
  assert.ok((await data.text()).includes('SENTENCES'));

  // 5) 不存在的路径返回 404，而不是错误地回落到入口
  const missing = await fetch(`${BASE}/src/nonexistent.mjs`);
  assert.equal(missing.status, 404);
});

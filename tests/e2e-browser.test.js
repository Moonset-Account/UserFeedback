// 可选的端到端浏览器核验（默认 npm test 不运行本文件）：
// 自行启动 python3 静态服务，再调用 scripts/headless-verify.mjs 驱动本机无头 Chrome。
// 无 Chrome/Chromium 时自动 skip；适合在装有浏览器的核验环境执行：
//   node --test tests/e2e-browser.test.js
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawn, execFile } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { promisify } from 'node:util';

const execFileP = promisify(execFile);
const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const PORT = Number(process.env.E2E_PORT || 8123);
const base = `http://127.0.0.1:${PORT}`;

const CHROME_CANDIDATES = [
  process.env.CHROME_BIN,
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
  '/usr/bin/google-chrome',
  '/usr/bin/google-chrome-stable',
  '/usr/bin/chromium',
  '/usr/bin/chromium-browser',
].filter(Boolean);

async function findChrome() {
  for (const bin of CHROME_CANDIDATES) {
    try {
      await execFileP(bin, ['--version'], { timeout: 5000 });
      return bin;
    } catch {
      // 下一个候选
    }
  }
  return null;
}

async function waitForHttp(url, timeoutMs = 10000) {
  const deadline = Date.now() + timeoutMs;
  let lastError;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(url, { signal: AbortSignal.timeout(1500) });
      if (res.status === 200) return true;
    } catch (err) {
      lastError = err;
    }
    await new Promise((r) => setTimeout(r, 250));
  }
  throw new Error(`静态服务未就绪：${url} ${lastError?.message ?? ''}`);
}

test('无头 Chrome：tests.html 23/23 通过，index 样例与两轮自动演示契约满足', async (t) => {
  const chrome = await findChrome();
  if (!chrome) {
    t.skip('未找到 Chrome/Chromium，跳过浏览器 E2E（可设置 CHROME_BIN）');
    return;
  }
  t.diagnostic?.(`使用浏览器：${chrome}`);

  const server = spawn('python3', ['-m', 'http.server', String(PORT), '--bind', '127.0.0.1', '--directory', root], {
    cwd: root,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let serverLog = '';
  server.stderr.on('data', (d) => {
    serverLog += d.toString();
  });

  try {
    await waitForHttp(`${base}/index.html`);

    // HTTP 静态资源与关键标记核验
    const httpCheck = await execFileP('node', [join(root, 'scripts', 'check-http.mjs'), base], {
      cwd: root,
      timeout: 60000,
    });
    console.log(httpCheck.stdout);
    assert.match(httpCheck.stdout, /HTTP 核验通过/, 'check-http 应全部通过');

    const { stdout, stderr } = await execFileP('node', [join(root, 'scripts', 'headless-verify.mjs'), base], {
      cwd: root,
      timeout: 150000,
      maxBuffer: 64 * 1024 * 1024,
    });
    console.log(stdout);
    if (stderr) console.error(stderr);
    assert.match(stdout, /测试总数为 23/, '浏览器测试总数应为 23');
    assert.match(stdout, /全部用例通过/, '浏览器内套件应全部通过');
    assert.match(stdout, /无头浏览器核验全部通过/, 'headless-verify 应报告全部通过');
  } catch (err) {
    console.error('静态服务日志：\n', serverLog);
    if (err.stdout) console.error('headless 输出：\n', err.stdout);
    if (err.stderr) console.error('headless 错误：\n', err.stderr);
    throw err;
  } finally {
    server.kill('SIGTERM');
  }
}, { timeout: 200000 });

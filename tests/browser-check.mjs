// 真实浏览器端到端核验：
//   直接运行：node tests/browser-check.mjs
//   作为测试：tests/browser.test.mjs 调用 runBrowserCheck()
// 优先使用本机已安装的 Playwright / 已缓存浏览器；本脚本不会联网安装任何东西。
// 返回 status: 'pass' | 'fail' | 'skip'（skip 表示本机缺少 Playwright/浏览器）。
import { startServer } from './serve.mjs';
import { createRequire } from 'node:module';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));

function log(msg) { console.log(msg); }

async function loadPlaywright() {
  try {
    const pw = await import('playwright');
    if (pw.chromium) return pw;
  } catch { /* fall through */ }
  const require = createRequire(import.meta.url);
  const candidates = [
    '/usr/local/lib/node_modules/playwright',
    '/usr/local/lib/node_modules/playwright-core',
    '/opt/homebrew/lib/node_modules/playwright',
    path.join(process.env.HOME || '', '.npm-global/lib/node_modules/playwright')
  ];
  for (const c of candidates) {
    try {
      const pw = await import(c);
      if (pw.chromium) return pw;
    } catch { /* try next */ }
    try {
      const pw = require(c);
      if (pw && pw.chromium) return pw;
    } catch { /* try next */ }
  }
  return null;
}

// 在页面脚本之前注入：在原型层统计所有画布绘制方法，并按 canvas.id 归因。
const SPY_INIT = `
(() => {
  const methods = ['putImageData','drawImage','fillRect','strokeRect','fillText','strokeText'];
  const entries = [];
  const counts = {};
  for (const m of methods) {
    const proto = CanvasRenderingContext2D.prototype;
    const orig = proto[m];
    proto[m] = function (...args) {
      counts[m] = (counts[m] || 0) + 1;
      entries.push({
        method: m,
        canvasId: this.canvas ? (this.canvas.id || '') : '',
        at: performance.now()
      });
      return orig.apply(this, args);
    };
  }
  window.__paintSpy = {
    counts,
    mark: () => entries.length,
    since: (n) => entries.slice(n),
    all: () => entries.slice()
  };
})();
`;

function attachConsoleGuard(page, bucket) {
  page.on('console', (msg) => {
    if (msg.type() === 'error') bucket.push('console.error: ' + msg.text());
  });
  page.on('pageerror', (err) => bucket.push('pageerror: ' + (err && err.message ? err.message : String(err))));
}

async function waitForVerifyResult(page, timeoutMs = 30000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    const r = await page.evaluate(() => window.__VERIFY_RESULT__ || null);
    if (r) return r;
    await new Promise((r) => setTimeout(r, 200));
  }
  throw new Error('等待 tests/verify.html 的 __VERIFY_RESULT__ 超时');
}

export async function runBrowserCheck(options = {}) {
  const port = Number(options.port || process.env.PORT || 8137);
  const verbose = options.verbose !== false;
  const out = (msg) => { if (verbose) log(msg); };

  const server = await startServer(port);
  const BASE = server.url;
  out(`[server] ${BASE} (root: ${path.resolve(__dirname, '..')})`);

  const pw = await loadPlaywright();
  if (!pw) {
    await server.close();
    return {
      status: 'skip',
      reason: '未找到可用的 Playwright 模块；可用浏览器打开 tests/verify.html 或运行 npm test。',
      base: BASE
    };
  }

  let browser;
  try {
    browser = await pw.chromium.launch({ headless: true });
  } catch (e) {
    await server.close();
    return {
      status: 'skip',
      reason: 'Chromium 启动失败：' + (e && e.message ? e.message.split('\n')[0] : String(e)),
      base: BASE
    };
  }

  const failures = [];
  const consoleErrors = [];
  let report = {};

  try {
    // ---------- A. 直接核验入口页 + 原型层绘制计数 ----------
    const page = await browser.newPage();
    attachConsoleGuard(page, consoleErrors);
    await page.addInitScript(SPY_INIT);
    await page.goto(BASE + 'index.html', { waitUntil: 'load' });
    await page.waitForFunction(() => window.TileRoller && window.TileRoller.ready, { timeout: 10000 });
    await page.evaluate(() => window.TileRoller.ready);

    const sample = await page.evaluate(() => {
      const c = document.getElementById('output-canvas');
      const ctx = c.getContext('2d');
      const d = ctx.getImageData(0, 0, c.width, 1).data;
      return {
        width: c.width, height: c.height,
        first3Reds: [d[0], d[4], d[8]],
        alphaOk: [3, 7, 11].every((i) => d[i] === 255)
      };
    });
    out('[A] 默认样例画布读回: ' + JSON.stringify(sample));
    if (JSON.stringify(sample.first3Reds) !== JSON.stringify([160, 100, 130])) {
      failures.push('样例首三红度不符: ' + JSON.stringify(sample.first3Reds));
    }

    const mark = await page.evaluate(() => window.__paintSpy.mark());
    await page.evaluate(() => window.TileRoller.setOrigin(-2, 1));
    const calls = await page.evaluate((m) => window.__paintSpy.since(m), mark);
    const outputCalls = calls.filter((c) => c.canvasId === 'output-canvas');
    out('[A] 一次换原点后输出画布绘制调用: ' + JSON.stringify(outputCalls));
    if (outputCalls.length !== 1 || outputCalls[0].method !== 'putImageData') {
      failures.push('输出画布绘制预算违反: ' + JSON.stringify(outputCalls));
    }
    const budget = await page.evaluate(() => window.TileRoller.getDrawBudget());
    if (budget.lastOriginChangeCalls !== 1) {
      failures.push('应用内绘制计数异常: ' + JSON.stringify(budget));
    }

    // 真实输入事件路径（ox=4 与 ox=-2 相差两个 3 列周期，相位相同）
    const eventCheck = await page.evaluate(() => {
      const input = document.getElementById('origin-x');
      input.value = '4';
      input.dispatchEvent(new Event('input', { bubbles: true }));
      const c = document.getElementById('output-canvas');
      const d = c.getContext('2d').getImageData(0, 0, c.width, 1).data;
      return { ox: window.TileRoller.getState().ox, reds: [d[0], d[4], d[8]] };
    });
    out('[A] 输入事件 ox=4（与 -2 同相位）: ' + JSON.stringify(eventCheck));
    if (eventCheck.ox !== 4 || JSON.stringify(eventCheck.reds) !== JSON.stringify([160, 100, 130])) {
      failures.push('真实输入事件路径核验失败: ' + JSON.stringify(eventCheck));
    }

    const perf = await page.evaluate(() => window.TileRoller.benchmark(200));
    out('[A] 画布提交+读回性能 200 次: ' + JSON.stringify(perf));
    if (perf.avgMs > 5) failures.push('画布性能异常 avgMs=' + perf.avgMs);

    await page.close();

    // ---------- B. 浏览器内完整断言套件 ----------
    const testPage = await browser.newPage();
    attachConsoleGuard(testPage, consoleErrors);
    await testPage.goto(BASE + 'tests/verify.html', { waitUntil: 'load' });
    const result = await waitForVerifyResult(testPage);
    out(`[B] verify.html 套件：${result.passed} passed / ${result.failed} failed / ${result.total} total`);
    for (const r of result.results) {
      if (!r.ok) out('    ✗ ' + r.name + '\n      ' + (r.detail || '').split('\n').slice(0, 4).join('\n      '));
    }
    if (result.failed > 0) failures.push('verify.html 有 ' + result.failed + ' 条断言失败');
    await testPage.close();

    if (consoleErrors.length) {
      out('[console] 浏览器错误/页面异常:\n  ' + consoleErrors.join('\n  '));
      failures.push('浏览器控制台存在错误（' + consoleErrors.length + ' 条）');
    }

    report = {
      at: new Date().toISOString(),
      base: BASE,
      sample,
      outputCallsAfterOriginChange: outputCalls,
      budget,
      eventCheck,
      perf,
      verify: { passed: result.passed, failed: result.failed, total: result.total, results: result.results },
      consoleErrors,
      failures
    };
    fs.writeFileSync(path.join(__dirname, 'browser-check-result.json'), JSON.stringify(report, null, 2));
    out('[report] 已写入 tests/browser-check-result.json');
  } finally {
    await browser.close();
    await server.close();
  }

  return {
    status: failures.length ? 'fail' : 'pass',
    failures,
    report
  };
}

const invokedDirectly = process.argv[1] &&
  path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);

if (invokedDirectly) {
  runBrowserCheck().then((r) => {
    if (r.status === 'skip') {
      log('[skip] ' + r.reason);
      process.exit(2);
    }
    if (r.status === 'fail') {
      log('\n结果：FAIL\n- ' + r.failures.join('\n- '));
      process.exit(1);
    }
    log('\n结果：PASS（入口样例、绘制预算、事件路径、浏览器套件、控制台均通过）');
    process.exit(0);
  }).catch((e) => {
    console.error('browser-check 运行异常：', e);
    process.exit(1);
  });
}

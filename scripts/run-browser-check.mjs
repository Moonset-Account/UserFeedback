// scripts/run-browser-check.mjs
// 零依赖浏览器核验器：
//   1) 启动 scripts/serve.py（本机回环静态服务）；
//   2) 启动本机已安装的 Chrome/Chromium（headless，独立临时 profile），通过 CDP 连接；
//   3) 打开 tests/browser-tests.html，读取 window.__TEST_REPORT__（真实 Cache API 断言）；
//   4) 再打开 index.html，模拟点击「执行退场」并校验 DOM、缓存键、审计计数与结果横幅。
// 不安装任何依赖、不访问外网；Chrome 不可用时打印 SKIP 并以 0 退出（测试页仍可人工打开）。

import { spawn } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve, dirname } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import net from 'node:net';

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const SKIP = process.env.SKIP_BROWSER_CHECK === '1';

function log(msg) { console.log(`[browser-check] ${msg}`); }
function fail(msg) { console.error(`[browser-check] FAIL: ${msg}`); }

function getFreePort() {
  return new Promise((resolvePort, reject) => {
    const server = net.createServer();
    server.listen(0, '127.0.0.1', () => {
      const port = server.address().port;
      server.close(() => resolvePort(port));
    });
    server.on('error', reject);
  });
}

async function waitForHttp(url, { timeoutMs = 20000, intervalMs = 250, accept = (r) => r.ok } = {}) {
  const deadline = Date.now() + timeoutMs;
  let lastErr = null;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(url, { signal: AbortSignal.timeout(2000) });
      if (accept(res)) return res;
    } catch (err) { lastErr = err; }
    await new Promise((r) => setTimeout(r, intervalMs));
  }
  throw new Error(`等待 ${url} 超时：${lastErr?.message ?? 'unknown'}`);
}

function findChrome() {
  const candidates = [
    process.env.CHROME_BIN,
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    '/usr/bin/google-chrome',
    '/usr/bin/google-chrome-stable',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
    '/opt/google/chrome/chrome',
  ].filter(Boolean);
  return candidates.find((p) => {
    try { return existsSync(p); } catch { return false; }
  }) ?? null;
}

class CdpClient {
  constructor(wsUrl) {
    this.wsUrl = wsUrl;
    this.ws = null;
    this.nextId = 1;
    this.pending = new Map();
    this.eventListeners = new Map();
    this.consoleLines = [];
    this.exceptions = [];
  }

  async connect() {
    this.ws = new WebSocket(this.wsUrl);
    await new Promise((resolveOpen, rejectOpen) => {
      this.ws.addEventListener('open', resolveOpen, { once: true });
      this.ws.addEventListener('error', (e) => rejectOpen(new Error(`WebSocket 连接失败: ${e.message ?? e.type ?? 'error'}`)), { once: true });
    });
    this.ws.addEventListener('message', (event) => {
      let msg;
      try { msg = JSON.parse(event.data); } catch { return; }
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) reject(new Error(`CDP ${msg.method ?? ''} 错误: ${JSON.stringify(msg.error)}`));
        else resolve(msg.result);
        return;
      }
      if (msg.method) this.emit(msg.method, msg.params ?? {});
    });
    this.on('Runtime.consoleAPICalled', (params) => {
      const text = (params.args ?? []).map((a) => a.value ?? a.description ?? a.type).join(' ');
      this.consoleLines.push(`[console.${params.type}] ${text}`);
    });
    this.on('Runtime.exceptionThrown', (params) => {
      const detail = params.exceptionDetails;
      this.exceptions.push(detail?.exception?.description ?? detail?.text ?? JSON.stringify(detail));
    });
    await this.send('Runtime.enable');
    await this.send('Page.enable');
  }

  on(method, handler) {
    if (!this.eventListeners.has(method)) this.eventListeners.set(method, new Set());
    this.eventListeners.get(method).add(handler);
  }

  emit(method, params) {
    this.eventListeners.get(method)?.forEach((h) => { try { h(params); } catch { /* listener errors isolated */ } });
  }

  send(method, params = {}) {
    const id = this.nextId += 1;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }

  async navigate(url) {
    const loaded = new Promise((resolve) => {
      const handler = () => { this.off('Page.loadEventFired', handler); resolve(); };
      this.on('Page.loadEventFired', handler);
    });
    await this.send('Page.navigate', { url });
    await loaded;
    // 给 module 脚本与首帧渲染一点时间。
    await new Promise((r) => setTimeout(r, 300));
  }

  off(method, handler) {
    this.eventListeners.get(method)?.delete(handler);
  }

  async evaluate(expression, { awaitPromise = false, timeoutMs = 30000 } = {}) {
    const result = await this.send('Runtime.evaluate', {
      expression,
      awaitPromise,
      returnByValue: true,
      timeout: timeoutMs,
    });
    if (result.exceptionDetails) {
      const detail = result.exceptionDetails;
      throw new Error(`页面求值异常：${detail.exception?.description ?? detail.text ?? JSON.stringify(detail)}`);
    }
    return result.result?.value;
  }

  async close() {
    try { this.ws?.close(); } catch { /* ignore */ }
  }
}

async function pollUntil(fn, { timeoutMs = 45000, intervalMs = 400, label } = {}) {
  const deadline = Date.now() + timeoutMs;
  let lastError;
  while (Date.now() < deadline) {
    try {
      const value = await fn();
      if (value) return value;
    } catch (err) { lastError = err; }
    await new Promise((r) => setTimeout(r, intervalMs));
  }
  throw new Error(`轮询超时：${label ?? 'condition'}${lastError ? `（${lastError.message}）` : ''}`);
}

function assert(cond, message) {
  if (!cond) throw new Error(message);
}

async function captureScreenshot(cdp, filePath) {
  const { data } = await cdp.send('Page.captureScreenshot', {
    format: 'png',
    captureBeyondViewport: true,
  });
  mkdirSync(dirname(filePath), { recursive: true });
  writeFileSync(filePath, Buffer.from(data, 'base64'));
  log(`截图已保存：${relative(ROOT, filePath)}`);
}

function relative(from, to) {
  return to.startsWith(from) ? to.slice(from.length + 1) : to;
}

async function runBrowserCheck() {
  if (SKIP) { log('SKIP_BROWSER_CHECK=1，跳过浏览器核验。'); return { skipped: true, exitCode: 0 }; }

  const chromeBin = findChrome();
  if (!chromeBin) {
    log('未找到 Chrome/Chromium/Edge，跳过真实浏览器核验。');
    log('可手动启动：python3 scripts/serve.py 8123 后打开 http://localhost:8123/tests/browser-tests.html');
    return { skipped: true, exitCode: 0 };
  }
  log(`浏览器：${chromeBin}`);

  const appPort = await getFreePort();
  const cdpPort = await getFreePort();
  const baseUrl = `http://127.0.0.1:${appPort}`;
  const testUrl = `${baseUrl}/tests/browser-tests.html`;
  const indexUrl = `${baseUrl}/index.html`;

  // 1) 静态服务器
  const pyBin = process.env.PYTHON_BIN || 'python3';
  const server = spawn(pyBin, [join(ROOT, 'scripts', 'serve.py'), String(appPort), ROOT, '127.0.0.1'], {
    cwd: ROOT,
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let serverLog = '';
  server.stdout.on('data', (d) => { serverLog += d.toString(); });
  server.stderr.on('data', (d) => { serverLog += d.toString(); });

  const profileDir = mkdtempSync(join(tmpdir(), 'cache-box-cdp-'));
  let chrome;
  let cdp;
  let exitCode = 0;
  const failures = [];

  try {
    await waitForHttp(`${baseUrl}/index.html`, { label: 'static server' });
    await waitForHttp(testUrl);
    log(`静态服务就绪：${baseUrl}`);

    // 2) 启动 Chrome
    chrome = spawn(chromeBin, [
      '--headless=new',
      `--remote-debugging-port=${cdpPort}`,
      `--user-data-dir=${profileDir}`,
      '--no-first-run',
      '--no-default-browser-check',
      '--disable-extensions',
      '--disable-background-networking',
      '--disable-sync',
      '--disable-component-update',
      '--disable-default-apps',
      '--no-proxy-server',
      '--window-size=1280,1100',
      'about:blank',
    ], { stdio: ['ignore', 'pipe', 'pipe'] });
    let chromeLog = '';
    chrome.stdout.on('data', (d) => { chromeLog += d.toString(); });
    chrome.stderr.on('data', (d) => { chromeLog += d.toString(); });
    chrome.on('exit', (code) => { if (code !== 0 && code !== null) chromeLog += `\n[chrome exited code=${code}]`; });

    const versionInfo = await waitForHttp(`http://127.0.0.1:${cdpPort}/json/version`, {
      timeoutMs: 20000,
      accept: (r) => r.ok,
    });
    await versionInfo.text().catch(() => {});
    const targetsRes = await fetch(`http://127.0.0.1:${cdpPort}/json/list`);
    const targets = await targetsRes.json();
    const pageTarget = targets.find((t) => t.type === 'page' && t.webSocketDebuggerUrl) ?? targets.find((t) => t.webSocketDebuggerUrl);
    if (!pageTarget) throw new Error('Chrome CDP 未提供 page target');

    cdp = new CdpClient(pageTarget.webSocketDebuggerUrl);
    await cdp.connect();
    log('CDP 已连接');

    // 3) 浏览器测试页
    await cdp.navigate(testUrl);
    const report = await pollUntil(async () => {
      const value = await cdp.evaluate('window.__TEST_REPORT__ ?? null');
      if (value && (value.fatal || typeof value.total === 'number')) return value;
      return null;
    }, { timeoutMs: 60000, label: 'browser-tests report' });

    console.log('\n===== tests/browser-tests.html 真实浏览器结果 =====');
    for (const r of report.results ?? []) {
      console.log(`${r.status === 'pass' ? 'PASS' : 'FAIL'}  ${r.name}  (${r.durationMs.toFixed(1)}ms)`);
      if (r.status === 'fail') console.log(r.message?.split('\n').map((l) => `       ${l}`).join('\n'));
    }
    console.log(`\n汇总：${report.passed}/${report.total} 通过，${report.failed} 失败；耗时 ${report.durationMs}ms`);
    if (report.perfSeedMs != null) console.log(`性能：首次装载 ${report.perfSeedMs}ms；性能用例中“重新装载+全量核验” ${report.perfSeedAndVerifyMs}ms`);
    if (report.failed > 0 || report.fatal) {
      failures.push(`浏览器测试页有 ${report.failed ?? 'fatal'} 项失败`);
      exitCode = 1;
    }
    await captureScreenshot(cdp, join(ROOT, 'docs', 'screenshots', 'browser-tests.png'));

    // 4) 主入口 UI 端到端场景
    log('开始主入口 index.html 的 UI 退场场景…');
    await cdp.navigate(indexUrl);
    await pollUntil(async () => {
      const ready = await cdp.evaluate('!!(window.CacheBox && document.body.dataset.boot === "ready")');
      return ready ? true : null;
    }, { timeoutMs: 30000, label: 'index.html boot' });
    await captureScreenshot(cdp, join(ROOT, 'docs', 'screenshots', 'index-initial.png'));

    const ui = await cdp.evaluate(`(async () => {
      const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
      const waitFor = async (fn, timeoutMs, label) => {
        const deadline = Date.now() + timeoutMs;
        let last;
        while (Date.now() < deadline) {
          try { const v = await fn(); if (v) return v; } catch (e) { last = e; }
          await sleep(150);
        }
        throw new Error('waitFor timeout: ' + label + (last ? ' / ' + last.message : ''));
      };
      const out = {};
      out.origin = location.origin;
      out.beforeKeys = await caches.keys();
      out.cardsBefore = document.querySelectorAll('.ns-card').length;
      out.sampleRowsBefore = document.querySelectorAll('#sample-tbody tr').length;
      out.initialSampleStatuses = [...document.querySelectorAll('#sample-tbody tr')].map((tr) => tr.lastElementChild.textContent.trim());
      out.bootText = document.getElementById('boot-text').textContent;
      out.secureText = document.getElementById('secure-text').textContent;

      document.getElementById('btn-exit').click();
      await waitFor(() => ['done', 'failed', 'error'].includes(document.body.dataset.exit), 20000, 'exit flow');
      out.exitDataset = document.body.dataset.exit;
      await sleep(400);

      out.afterKeys = await caches.keys();
      out.exitDisabled = document.getElementById('btn-exit').disabled;
      out.bannerClass = document.getElementById('result-banner').className;
      out.bannerText = document.getElementById('result-banner').textContent.replace(/\\s+/g, ' ').trim().slice(0, 500);
      out.auditText = document.getElementById('audit-log').textContent;
      out.goneCards = [...document.querySelectorAll('.ns-card.is-gone')].map((c) => c.dataset.ns);
      out.sampleStatuses = [...document.querySelectorAll('#sample-tbody tr')].map((tr) => tr.lastElementChild.textContent.trim());
      out.exitChipText = document.getElementById('exit-text').textContent;
      out.bootChipAfterExit = document.getElementById('boot-text').textContent;
      out.bootChipState = document.getElementById('chip-boot').dataset.state;

      const outcome = await window.CacheBox.verifyExitOutcome();
      out.outcome = {
        ok: outcome.ok,
        targetNamespaceAbsent: outcome.targetNamespaceAbsent,
        targetAllUnreadable: outcome.targetAllUnreadable,
        survivorsAllExact: outcome.survivorsAllExact,
      };
      out.audit = window.CacheBox.getAudit();
      out.staffEntryChecks = [];
      for (const ns of window.CacheBox.manifest) {
        if (ns.id === 'ex-staff') {
          for (const e of ns.entries) {
            const r = await window.CacheBox.readEntry('ex-staff', e);
            out.staffEntryChecks.push({ path: e.path, readable: r.readable, reason: r.reason });
          }
        }
      }
      out.finalKeys = await caches.keys();
      return out;
    })()`, { awaitPromise: true, timeoutMs: 45000 });

    console.log('\n===== index.html UI 退场场景 =====');
    console.log(JSON.stringify(ui, null, 2));

    // 断言 UI 场景
    assert(ui.beforeKeys.includes('ex-public') && ui.beforeKeys.includes('ex-staff')
      && ui.beforeKeys.includes('ex-public-2025') && ui.beforeKeys.includes('ex-stafford'),
      `退场前四个命名空间齐全，实际 ${JSON.stringify(ui.beforeKeys)}`);
    assert(ui.cardsBefore === 4, `应渲染 4 张命名空间卡片，实际 ${ui.cardsBefore}`);
    assert(ui.sampleRowsBefore === 3, `样例表应有 3 行，实际 ${ui.sampleRowsBefore}`);
    assert(ui.exitDataset === 'done', `退场流程 dataset 应为 done，实际 ${ui.exitDataset}`);
    assert(!ui.afterKeys.includes('ex-staff'), `退场后 keys 不含 ex-staff：${JSON.stringify(ui.afterKeys)}`);
    for (const id of ['ex-public', 'ex-public-2025', 'ex-stafford']) {
      assert(ui.afterKeys.includes(id), `退场后 ${id} 仍在`);
      assert(ui.finalKeys.includes(id), `最终 keys 中 ${id} 仍在`);
    }
    assert(ui.exitDisabled === true, '退场后按钮应禁用，防止重复点击');
    assert(ui.bannerClass.includes('pass'), `结果横幅应为 pass：${ui.bannerClass}`);
    assert(/caches\.delete/.test(ui.auditText) && /\[ex-staff\]/.test(ui.auditText), '审计日志包含一次 ex-staff 删除记录');
    assert(ui.audit.deleteOperations === 1, `审计原生删除事件应为 1，实际 ${ui.audit.deleteOperations}`);
    assert(JSON.stringify(ui.audit.nativeDeleteTargets) === JSON.stringify(['ex-staff']), '审计删除目标仅 ex-staff');
    assert(ui.goneCards.includes('ex-staff'), `ex-staff 卡片应标记为已删除：${JSON.stringify(ui.goneCards)}`);
    assert(ui.sampleStatuses[0]?.includes('仍原字节可读'), `样例行 ex-public 应保留：${ui.sampleStatuses[0]}`);
    assert(ui.sampleStatuses[1]?.includes('不可读'), `样例行 ex-staff 应不可读：${ui.sampleStatuses[1]}`);
    assert(ui.sampleStatuses[2]?.includes('仍原字节可读'), `样例行 ex-stafford 应保留：${ui.sampleStatuses[2]}`);
    assert(ui.initialSampleStatuses[1]?.includes('退场目标'), `退场前 ex-staff 行应标注“退场目标”：${ui.initialSampleStatuses[1]}`);
    assert(ui.bootChipAfterExit.includes('退场已完成'), `退场后顶部启动芯片应恢复完成态，实际：${ui.bootChipAfterExit}`);
    assert(ui.bootChipState === 'ok', `退场后启动芯片 data-state 应为 ok，实际 ${ui.bootChipState}`);
    assert(ui.outcome.ok === true, `verifyExitOutcome.ok 应为 true：${JSON.stringify(ui.outcome)}`);
    assert(ui.staffEntryChecks.every((c) => !c.readable && c.reason === 'namespace-absent'),
      'ex-staff 全部 URL 均 namespace-absent');
    log('UI 退场场景全部断言通过。');
    await captureScreenshot(cdp, join(ROOT, 'docs', 'screenshots', 'index-after-exit.png'));

    if (cdp.exceptions.length) {
      failures.push(`浏览器运行期异常：\n${cdp.exceptions.slice(0, 5).join('\n')}`);
      exitCode = 1;
    }
  } catch (err) {
    failures.push(err?.stack ? err.stack : String(err));
    exitCode = 1;
  } finally {
    try { await cdp?.close(); } catch { /* ignore */ }
    if (chrome) {
      try { chrome.kill('SIGTERM'); } catch { /* ignore */ }
      setTimeout(() => { try { chrome.kill('SIGKILL'); } catch { /* ignore */ } }, 2000).unref();
    }
    try { server.kill('SIGTERM'); } catch { /* ignore */ }
    setTimeout(() => { try { server.kill('SIGKILL'); } catch { /* ignore */ } }, 1000).unref();
    try { rmSync(profileDir, { recursive: true, force: true }); } catch { /* ignore */ }
    // 保留排障日志到临时文件，失败时路径会打印。
    if (exitCode !== 0) {
      const logPath = join(ROOT, '.browser-check-debug.log');
      writeFileSync(logPath, [
        '--- server log ---', serverLog,
        '--- chrome log ---', chromeLog ?? '(no chrome log)',
        '--- failures ---', failures.join('\n\n'),
      ].join('\n'));
      log(`排障日志已写入 ${logPath}`);
    }
  }

  if (failures.length) {
    console.error('\n===== 浏览器核验失败 =====');
    for (const f of failures) console.error(f);
    return { skipped: false, exitCode: exitCode || 1, failures };
  }
  console.log('\n[browser-check] 全部真实浏览器核验通过 ✅');
  return { skipped: false, exitCode: 0 };
}

// 作为脚本直接运行时（npm run test:browser）执行；被 tests/browser-cdp.test.mjs 导入时不自动运行。
const invokedDirectly = process.argv[1]
  && import.meta.url === pathToFileURL(resolve(process.argv[1])).href;
if (invokedDirectly) {
  runBrowserCheck()
    .then((result) => process.exit(result.exitCode ?? 0))
    .catch((err) => {
      console.error('[browser-check] 运行器致命错误：', err);
      process.exit(1);
    });
}

export { runBrowserCheck };

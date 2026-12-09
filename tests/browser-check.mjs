// tests/browser-check.mjs
// 零依赖真实浏览器核验运行器：
//  1. 用 scripts/serve.mjs 在随机端口启动仅绑定 127.0.0.1 的静态服务；
//  2. 启动本机 Google Chrome / Chromium（headless，独立临时 profile），
//     通过内置 WebSocket 实现最小 CDP 客户端（不安装任何 npm 包）；
//  3. 打开 tests/browser-tests.html，轮询 window.__BROWSER_TEST_RESULT__；
//  4. 采集页面异常/控制台错误；
//  5. 用 Accessibility.getFullAXTree 核对 aria-describedby 在无障碍树中的描述；
//  6. 打印核验报告并以退出码表达成败。
//
// 用法：node tests/browser-check.mjs
// 可选：CHROME_BIN=/path/to/browser node tests/browser-check.mjs

import { spawn } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync, existsSync, accessSync, constants, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { startServer } from '../scripts/serve.mjs';

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const WORKSPACE_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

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
  ].filter(Boolean);
  for (const bin of candidates) {
    try {
      if (existsSync(bin)) {
        accessSync(bin, constants.X_OK);
        return bin;
      }
    } catch { /* 尝试下一个 */ }
  }
  return null;
}

class Cdp {
  constructor(wsUrl) {
    this.ws = new WebSocket(wsUrl);
    this.nextId = 0;
    this.pending = new Map();
    this.handlers = [];
  }
  connect() {
    return new Promise((resolve, reject) => {
      this.ws.addEventListener('open', () => resolve());
      this.ws.addEventListener('error', () => reject(new Error('CDP WebSocket 连接失败')));
      this.ws.addEventListener('message', (event) => {
        let msg;
        try { msg = JSON.parse(event.data); } catch { return; }
        if (msg.id && this.pending.has(msg.id)) {
          const { resolve, reject } = this.pending.get(msg.id);
          this.pending.delete(msg.id);
          if (msg.error) reject(new Error(`CDP ${msg.method || ''} 错误: ${JSON.stringify(msg.error)}`));
          else resolve(msg.result);
        } else if (msg.method) {
          for (const handler of this.handlers) {
            try { handler(msg); } catch { /* 监听器异常不影响主流程 */ }
          }
        }
      });
    });
  }
  onEvent(handler) { this.handlers.push(handler); }
  send(method, params = {}, sessionId) {
    const id = ++this.nextId;
    const payload = { id, method, params };
    if (sessionId) payload.sessionId = sessionId;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify(payload));
    });
  }
  close() { try { this.ws.close(); } catch { /* noop */ } }
}

async function waitForDebugPort(profileDir, timeoutMs = 60000) {
  const portFile = path.join(profileDir, 'DevToolsActivePort');
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const text = readFileSync(portFile, 'utf8');
      const port = Number(text.split('\n')[0].trim());
      if (port > 0) return port;
    } catch { /* 文件尚未写出 */ }
    await sleep(200);
  }
  throw new Error('等待 Chrome DevToolsActivePort 超时');
}

async function fetchVersion(port, timeoutMs = 30000) {
  const deadline = Date.now() + timeoutMs;
  let lastError;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(`http://127.0.0.1:${port}/json/version`);
      if (res.ok) return await res.json();
    } catch (err) { lastError = err; }
    await sleep(250);
  }
  throw new Error(`无法连接 Chrome CDP 端点: ${lastError?.message || 'timeout'}`);
}

function axText(value) {
  if (!value) return '';
  if (typeof value === 'string') return value;
  return value.value ?? '';
}

async function evalIn(cdp, sessionId, expression) {
  const r = await cdp.send('Runtime.evaluate', {
    expression, returnByValue: true, awaitPromise: true,
  }, sessionId);
  if (r.exceptionDetails) {
    throw new Error(`${r.exceptionDetails.text} ${r.exceptionDetails.exception?.description || ''}`);
  }
  return r.result.value;
}

async function pollUntil(cdp, sessionId, expression, predicate, timeoutMs = 25000) {
  const deadline = Date.now() + timeoutMs;
  let last = null;
  while (Date.now() < deadline) {
    last = await evalIn(cdp, sessionId, expression);
    if (predicate(last)) return last;
    await sleep(300);
  }
  throw new Error(`轮询条件超时；最后状态: ${JSON.stringify(last).slice(0, 600)}`);
}

const APP_STATE_EXPR = `(() => {
  const v = document.getElementById('verdict');
  const frame = document.getElementById('previewFrame');
  let mathCount = -1, altCount = -1;
  try {
    const idoc = frame.contentDocument;
    if (idoc) {
      mathCount = idoc.querySelectorAll('math.pex-frac').length;
      altCount = idoc.querySelectorAll('.pex-alt').length;
    }
  } catch (e) { /* 跨文档时忽略 */ }
  const rows = [...document.querySelectorAll('#linkTableBody tr')].map((tr) => ({
    id: tr.children[1] && tr.children[1].textContent,
    reading: tr.children[3] && tr.children[3].textContent,
    pill: (tr.children[5] && tr.children[5].textContent || '').trim(),
  }));
  const source = document.getElementById('sourceView') ? document.getElementById('sourceView').textContent : '';
  return {
    verdictClass: v ? v.className : '',
    verdictText: v ? v.textContent.trim() : '',
    rowCount: rows.length,
    firstRow: rows[0] || null,
    allPillsOk: rows.length > 0 && rows.every((r) => r.pill.startsWith('✓')),
    source,
    leakBadge: document.getElementById('leakBadge') ? document.getElementById('leakBadge').textContent : '',
    stats: document.getElementById('sourceStats') ? document.getElementById('sourceStats').textContent : '',
    mathCount, altCount,
    sample: document.querySelector('input[name=sample]:checked') ? document.querySelector('input[name=sample]:checked').value : null,
    mode: document.querySelector('input[name=mode]:checked') ? document.querySelector('input[name=mode]:checked').value : null,
  };
})()`;

/** 对浏览器入口 index.html 做真实点击/切换的端到端冒烟。 */
async function runAppSmoke(cdp, baseUrl) {
  const checks = [];
  const add = (id, pass, detail) => checks.push({ id, pass: Boolean(pass), detail: String(detail || '') });

  const { targetId } = await cdp.send('Target.createTarget', { url: 'about:blank' });
  const { sessionId } = await cdp.send('Target.attachToTarget', { targetId, flatten: true });
  await cdp.send('Page.enable', {}, sessionId);
  await cdp.send('Runtime.enable', {}, sessionId);
  await cdp.send('Emulation.setDeviceMetricsOverride', {
    width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false,
  }, sessionId);
  await cdp.send('Page.navigate', { url: `${baseUrl}index.html` }, sessionId);

  let s = await pollUntil(cdp, sessionId, APP_STATE_EXPR,
    (x) => x.verdictClass.includes('pass') && x.rowCount === 24 && x.allPillsOk
      && x.mathCount === 24 && x.altCount === 3, 35000);
  add('app-初始-mixed24-typographic 总判定通过', s.verdictClass.includes('pass'), s.verdictText);
  add('app-初始-24 行且逐式 pill 全✓', s.rowCount === 24 && s.allPillsOk,
    `${s.rowCount} 行；首行 ${JSON.stringify(s.firstRow)}`);
  add('app-初始-iframe 真实 math=24 共享说明=3', s.mathCount === 24 && s.altCount === 3,
    `math=${s.mathCount} alt=${s.altCount}`);
  add('app-初始-源码无校勘字样且徽标 0 命中',
    !s.source.includes('校勘') && !s.source.includes('CANARY-COLLATION') && s.leakBadge.includes('0 命中'),
    s.leakBadge);
  add('app-初始-源码保留 mfrac 与 1/4', s.source.includes('<mfrac>') && s.source.includes('1/4'), '源码含真实分式与所选读法');

  // 初始全绿状态截图（便于人工可视化核验真实排版与面板）。
  try {
    const shot = await cdp.send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: true }, sessionId);
    const shotPath = path.join(WORKSPACE_ROOT, 'dist', 'app-workbench.png');
    writeFileSync(shotPath, Buffer.from(shot.data, 'base64'));
    console.log(`[browser-check] 工作台截图已保存：${shotPath}`);
  } catch (err) {
    console.warn(`[browser-check] 截图失败（不影响核验）：${err.message}`);
  }

  await evalIn(cdp, sessionId, `document.querySelector('input[name=mode][value=plain]').click()`);
  s = await pollUntil(cdp, sessionId, APP_STATE_EXPR,
    (x) => x.mode === 'plain' && x.verdictClass.includes('pass')
      && x.firstRow && x.firstRow.reading === '1 of 4' && x.altCount === 3, 20000);
  add('app-切换-纯文本读法首式为 1 of 4',
    s.mode === 'plain' && s.firstRow.reading === '1 of 4' && s.verdictClass.includes('pass'),
    `首式读法=${s.firstRow && s.firstRow.reading}；${s.verdictText}`);
  add('app-纯文本-源码含 1 of 4 且无排版串 1/4',
    s.source.includes('1 of 4') && !s.source.includes('1/4'), '两种读法未混存');

  await evalIn(cdp, sessionId, `document.querySelector('input[name=sample][value=mixed-37]').click()`);
  s = await pollUntil(cdp, sessionId, APP_STATE_EXPR,
    (x) => x.sample === 'mixed-37' && x.rowCount === 37 && x.altCount === 3
      && x.verdictClass.includes('pass') && x.allPillsOk, 20000);
  add('app-切换-37 式混排仍为 3 份说明且全关联',
    s.rowCount === 37 && s.altCount === 3 && s.allPillsOk,
    `${s.rowCount} 行 alt=${s.altCount}；${s.stats}`);

  await evalIn(cdp, sessionId, `document.querySelector('input[name=mode][value=typographic]').click()`);
  await sleep(200);
  await evalIn(cdp, sessionId, `document.querySelector('input[name=sample][value=swap-first-value]').click()`);
  s = await pollUntil(cdp, sessionId, APP_STATE_EXPR,
    (x) => x.sample === 'swap-first-value' && x.rowCount === 24
      && x.verdictClass.includes('pass') && x.allPillsOk
      && x.firstRow && x.firstRow.reading === '1', 20000);
  add('app-调换样例-首式指回自带读法 1 且全表✓',
    s.firstRow && s.firstRow.reading === '1' && s.allPillsOk && s.verdictClass.includes('pass'),
    `首式读法=${s.firstRow && s.firstRow.reading} pill=${s.firstRow && s.firstRow.pill}；alt=${s.altCount}`);
  add('app-调换样例-源码仍无内部校勘字样',
    !s.source.includes('校勘') && !s.source.includes('CANARY-COLLATION'), '调换扰动不影响数据最小化');

  try { await cdp.send('Target.closeTarget', { targetId }); } catch { /* noop */ }
  return { checks, pass: checks.every((c) => c.pass) };
}

async function main() {
  const chromeBin = findChrome();
  if (!chromeBin) {
    console.error('✗ 未找到本机 Chrome/Chromium；可设置 CHROME_BIN 环境变量指定浏览器路径。');
    process.exit(2);
  }
  console.log(`[browser-check] 使用浏览器：${chromeBin}`);

  const server = await startServer({ port: 0 });
  const testUrl = `${server.url}tests/browser-tests.html`;
  console.log(`[browser-check] 静态服务：${server.url}（仅 127.0.0.1）`);
  console.log(`[browser-check] 测试页：${testUrl}`);

  const profileDir = mkdtempSync(path.join(os.tmpdir(), 'pex-chrome-'));
  let chrome;
  let chromeStderr = '';
  const cleanup = async () => {
    try { chrome?.kill('SIGTERM'); } catch { /* noop */ }
    await sleep(800);
    try { chrome?.kill('SIGKILL'); } catch { /* noop */ }
    rmSync(profileDir, { recursive: true, force: true });
    await server.close();
  };

  try {
    chrome = spawn(chromeBin, [
      '--headless=new',
      '--disable-gpu',
      '--no-first-run',
      '--no-default-browser-check',
      '--disable-extensions',
      '--disable-popup-blocking',
      '--window-size=1440,1000',
      '--remote-debugging-port=0',
      `--user-data-dir=${profileDir}`,
      'about:blank',
    ], { stdio: ['ignore', 'pipe', 'pipe'] });
    chrome.stderr.on('data', (chunk) => { chromeStderr += chunk.toString(); });
    chrome.on('exit', (code) => { if (code !== 0 && code !== null) console.warn(`[browser-check] Chrome 退出码 ${code}`); });

    const dbgPort = await waitForDebugPort(profileDir);
    const version = await fetchVersion(dbgPort);
    const cdp = new Cdp(version.webSocketDebuggerUrl);
    await cdp.connect();

    const pageExceptions = [];
    const consoleErrors = [];
    cdp.onEvent((msg) => {
      if (msg.method === 'Runtime.exceptionThrown') {
        const d = msg.params?.exceptionDetails;
        pageExceptions.push(`${d?.text || 'exception'} ${d?.exception?.description || ''}`.trim());
      }
      if (msg.method === 'Runtime.consoleAPICalled' && msg.params?.type === 'error') {
        consoleErrors.push(msg.params.args.map((a) => a.value || a.description || a.type || '').join(' '));
      }
    });

    const { targetId } = await cdp.send('Target.createTarget', { url: 'about:blank' });
    const { sessionId } = await cdp.send('Target.attachToTarget', { targetId, flatten: true });
    await cdp.send('Page.enable', {}, sessionId);
    await cdp.send('Runtime.enable', {}, sessionId);
    await cdp.send('DOM.enable', {}, sessionId);
    await cdp.send('Accessibility.enable', {}, sessionId);

    await cdp.send('Page.navigate', { url: testUrl }, sessionId);

    let result = null;
    const deadline = Date.now() + 120000;
    while (Date.now() < deadline) {
      const evaluated = await cdp.send('Runtime.evaluate', {
        expression: 'window.__BROWSER_TEST_RESULT__',
        returnByValue: true,
      }, sessionId);
      const value = evaluated?.result?.value;
      if (value && value.done) { result = value; break; }
      await sleep(500);
    }

    if (!result) {
      console.error('✗ 浏览器测试页在 120s 内未产出结果。Chrome stderr 摘要：\n', chromeStderr.slice(-2000));
      await cleanup();
      process.exit(1);
    }

    // ---- CDP 无障碍树探针 ----
    const axProbeResult = await cdp.send('Runtime.evaluate', {
      expression: 'window.__AX_PROBE__',
      returnByValue: true,
    }, sessionId);
    const axProbe = axProbeResult?.result?.value || null;
    const axChecks = [];
    if (axProbe?.ready) {
      const axTree = await cdp.send('Accessibility.getFullAXTree', {}, sessionId);
      const doc = await cdp.send('DOM.getDocument', { depth: 0 }, sessionId);
      for (const probe of axProbe.formulas) {
        let axNode = null;
        let backendId = null;
        try {
          const q = await cdp.send('DOM.querySelector', { nodeId: doc.root.nodeId, selector: probe.mathSelector }, sessionId);
          if (q.nodeId) {
            const described = await cdp.send('DOM.describeNode', { nodeId: q.nodeId }, sessionId);
            backendId = described.node?.backendNodeId;
            axNode = (axTree.nodes || []).find((n) => n.backendDOMNodeId === backendId) || null;
          }
        } catch (err) {
          axChecks.push({ id: probe.id, expected: probe.expectedReading, pass: false, detail: `AX 探针异常: ${err.message}` });
          continue;
        }
        const axName = axText(axNode?.name);
        const axDescription = axText(axNode?.description);
        const combined = `${axName} | ${axDescription}`;
        const pass = combined.includes(probe.expectedReading);
        axChecks.push({
          id: probe.id,
          expected: probe.expectedReading,
          pass,
          axRole: axText(axNode?.role),
          axName,
          axDescription,
          detail: pass ? `AX 树描述含所选读法「${probe.expectedReading}」`
            : `AX 树未找到该读法（role=${axText(axNode?.role) || '?'} name=「${axName}」 description=「${axDescription}」 backend=${backendId}）`,
        });
      }
    }

    // ---- 工作台入口 index.html 端到端冒烟（独立目标页）----
    const appSmoke = await runAppSmoke(cdp, server.url);

    cdp.close();
    await cleanup();

    // ---- 报告 ----
    console.log('\n================ 浏览器核验报告 ================');
    console.log(`UA: ${result.userAgent}`);
    console.log(`耗时: ${result.durationMs}ms；37 式平均导出: ${result.perfAvgMs37}ms`);
    let caseFailures = 0;
    for (const c of result.cases) {
      const mark = c.ok ? '✓' : '✗';
      if (!c.ok) caseFailures += 1;
      console.log(`${mark} ${c.id.padEnd(26)} 结构 ${c.pure.passed}/${c.pure.total}  DOM/排版 ${c.live.passed}/${c.live.total}  ${c.exportMs}ms`);
      for (const f of [...c.pure.failed, ...c.live.failed]) {
        console.log(`    ✗ [${f.id}] ${f.label}\n      ${f.detail}`);
      }
      if (c.liveError) console.log(`    ✗ liveError: ${c.liveError}`);
    }
    console.log('\n-- 页面内 window.onerror / Promise 异常 --');
    console.log(result.pageErrors.length ? result.pageErrors.join('\n') : '无');
    console.log('-- CDP Runtime.exceptionThrown --');
    console.log(pageExceptions.length ? pageExceptions.join('\n') : '无');
    if (consoleErrors.length) {
      console.log('-- 控制台 error 级别消息（仅供参考）--');
      console.log([...new Set(consoleErrors)].slice(0, 10).join('\n'));
    }
    console.log('\n-- 无障碍树（AX）逐式探针 --');
    let axFailures = 0;
    for (const a of axChecks) {
      if (!a.pass) axFailures += 1;
      console.log(`${a.pass ? '✓' : '✗'} ${a.id} 期望「${a.expected}」 ${a.detail}`);
    }
    if (!axChecks.length) console.log('（未获得 AX 探针数据）');

    console.log('\n-- 浏览器入口 index.html 端到端冒烟（真实点击切换）--');
    let appFailures = 0;
    for (const a of appSmoke.checks) {
      if (!a.pass) appFailures += 1;
      console.log(`${a.pass ? '✓' : '✗'} ${a.id}${a.detail ? ` — ${a.detail}` : ''}`);
    }

    const hardFailures = caseFailures + pageExceptions.length + axFailures + appFailures + (result.ok ? 0 : 1);
    console.log('================================================');
    if (hardFailures === 0) {
      console.log('✓ 真实浏览器核验全部通过：工作台入口、渲染、逐式关联、去重上限、源码洁净、AX 描述均符合题面。');
      process.exit(0);
    }
    console.error(`✗ 浏览器核验存在 ${hardFailures} 项硬失败（场景失败 ${caseFailures}，页面异常 ${pageExceptions.length}，AX 失败 ${axFailures}，入口冒烟 ${appFailures}，套件总状态 ${result.ok ? 'ok' : 'fail'}）。`);
    process.exit(1);
  } catch (err) {
    console.error('[browser-check] 运行器异常：', err);
    if (chromeStderr) console.error('Chrome stderr 尾部：\n', chromeStderr.slice(-2000));
    await cleanup();
    process.exit(2);
  }
}

main();

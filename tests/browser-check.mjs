#!/usr/bin/env node
/* ============================================================
 * 校样页 · 零依赖真实浏览器核验器
 *
 * 不安装任何 npm 包：使用 Node 内置 http/WebSocket 与本机
 * Google Chrome / Chromium 的 Chrome DevTools Protocol 完成：
 *   - 启动只服务 web/ 的本地静态服务器（127.0.0.1 随机端口）；
 *   - 每个场景启动独立临时 profile 的 headless Chrome；
 *   - 用 getComputedStyle 逐张读取真实计算色；
 *   - 用 Network 域统计样式请求（最多 3 份、archive 零请求）；
 *   - 用 Fetch 域强制 mark/warning 的响应到达顺序，验证任意到达；
 *   - 覆盖 n=24 / n=37 边界、两种到达顺序、真实按钮点击、性能。
 *
 * 运行：node tests/browser-check.mjs
 * 可选：CHROME_BIN=/path/to/chrome node tests/browser-check.mjs
 * 退出码 0 = 全部通过；非 0 = 有断言失败或环境缺失。
 * ============================================================ */

import { spawn, execFileSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import net from 'node:net';
import http from 'node:http';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, '..');
const WEB_DIR = path.join(ROOT, 'web');

/* ---------------- 合成调色板（测试独立持有，须与 web/styles/*.css 一致） ---------------- */

const PALETTE = {
  base: { text: '#1e40af', edge: '#0d9488' },
  mark: { text: '#b45309', edge: '#7e22ce' },
  warning: { text: '#dc2626', edge: '#15803d' },
  archive: { text: '#6b7280', edge: '#9ca3af' },
};
const TEXT_ORDER = ['warning', 'mark', 'base'];
const EDGE_ORDER = ['base', 'mark', 'warning'];

function hexToRgb(hex) {
  const m = /^#?([0-9a-f]{6})$/i.exec(hex);
  if (!m) throw new Error('bad hex: ' + hex);
  const n = Number.parseInt(m[1], 16);
  return `rgb(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255})`;
}
const rgbOf = (hex) => hexToRgb(hex);

/** 题面约定的逐张期望两色（测试侧独立模型）。 */
function expectedRows(n, loaded) {
  const textWinner = TEXT_ORDER.find((g) => loaded.includes(g));
  const edgeWinner = EDGE_ORDER.find((g) => loaded.includes(g));
  const rows = [];
  for (let i = 1; i <= n; i += 1) {
    const even = i % 2 === 0;
    rows.push({
      index: i,
      parity: even ? 'even' : 'odd',
      forced: even,
      text: rgbOf(PALETTE[textWinner].text),
      edge: even ? rgbOf(PALETTE[edgeWinner].edge) : rgbOf(PALETTE[textWinner].text),
    });
  }
  return rows;
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/* ---------------- 极简断言统计 ---------------- */

const stats = { checks: 0, failures: [] };
function check(name, cond, detail) {
  stats.checks += 1;
  if (cond) {
    console.log(`  \u2713 ${name}`);
  } else {
    stats.failures.push({ name, detail });
    console.log(`  \u2717 ${name}${detail ? `\n      ${String(detail).slice(0, 600)}` : ''}`);
  }
}

/* ---------------- 本地静态服务器 ---------------- */

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon',
};

function startStaticServer() {
  const requestLog = [];
  const server = http.createServer((req, res) => {
    let url;
    try {
      url = new URL(req.url, 'http://127.0.0.1');
    } catch {
      res.writeHead(400);
      return res.end('bad url');
    }
    requestLog.push({ method: req.method, path: url.pathname });
    let rel = decodeURIComponent(url.pathname.replace(/^\/+/, ''));
    if (rel === '') rel = 'index.html';
    const filePath = path.normalize(path.join(WEB_DIR, rel));
    if (!filePath.startsWith(WEB_DIR + path.sep) && filePath !== WEB_DIR) {
      res.writeHead(403);
      return res.end('forbidden');
    }
    fs.readFile(filePath, (err, data) => {
      if (err) {
        res.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
        return res.end('not found: ' + rel);
      }
      res.writeHead(200, {
        'Content-Type': MIME[path.extname(filePath).toLowerCase()] || 'application/octet-stream',
        'Cache-Control': 'no-store',
      });
      res.end(data);
    });
  });
  return new Promise((resolve, reject) => {
    server.on('error', reject);
    server.listen(0, '127.0.0.1', () => {
      resolve({ server, port: server.address().port, requestLog });
    });
  });
}

function httpGetText(url) {
  return new Promise((resolve, reject) => {
    http
      .get(url, (res) => {
        let data = '';
        res.setEncoding('utf8');
        res.on('data', (c) => (data += c));
        res.on('end', () => resolve({ status: res.statusCode, headers: res.headers, body: data }));
      })
      .on('error', reject);
  });
}

function getFreePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.on('error', reject);
    srv.listen(0, '127.0.0.1', () => {
      const p = srv.address().port;
      srv.close(() => resolve(p));
    });
  });
}

/* ---------------- Chrome 启动 + CDP 客户端 ---------------- */

function findChrome() {
  if (process.env.CHROME_BIN && fs.existsSync(process.env.CHROME_BIN)) return process.env.CHROME_BIN;
  const candidates = [
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Google Chrome Canary.app/Contents/MacOS/Google Chrome Canary',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    '/usr/bin/google-chrome',
    '/usr/bin/google-chrome-stable',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
    '/opt/google/chrome/chrome',
    'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
    'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
  ];
  const hit = candidates.find((p) => fs.existsSync(p));
  if (hit) return hit;

  // 兜底：扫描 Playwright 浏览器缓存中的完整 Chromium（仅在本机已存在时使用，不下载）。
  const cacheRoots = [
    path.join(os.homedir(), 'Library', 'Caches', 'ms-playwright'),
    path.join(os.homedir(), '.cache', 'ms-playwright'),
    '/ms-playwright',
  ];
  for (const root of cacheRoots) {
    let entries = [];
    try {
      entries = fs.readdirSync(root);
    } catch {
      continue;
    }
    const dirs = entries
      .filter((name) => /^chromium-\d+/.test(name) || /^chromium_headless_shell-\d+/.test(name))
      .sort()
      .reverse();
    for (const dir of dirs) {
      const full = path.join(root, dir);
      const macChromium = path.join(full, 'chrome-mac', 'Chromium.app', 'Contents', 'MacOS', 'Chromium');
      const macHeadlessShell = path.join(full, 'chrome-mac', 'headless_shell');
      const linuxChromium = path.join(full, 'chrome-linux', 'chrome');
      const linuxHeadlessShell = path.join(full, 'chrome-linux', 'headless_shell');
      const winChromium = path.join(full, 'chrome-win', 'chrome.exe');
      for (const exe of [macChromium, linuxChromium, winChromium, macHeadlessShell, linuxHeadlessShell]) {
        if (fs.existsSync(exe)) return exe;
      }
    }
  }
  return null;
}

function chromeMajorVersion(chromeBin) {
  try {
    const out = execFileSync(chromeBin, ['--version'], { encoding: 'utf8' }).trim();
    const m = /(\d+)\./.exec(out);
    return m ? Number(m[1]) : 0;
  } catch {
    return 0;
  }
}

async function launchBrowser() {
  const chromeBin = findChrome();
  if (!chromeBin) {
    throw new Error('未找到 Chrome/Chromium；请设置环境变量 CHROME_BIN 指向浏览器可执行文件。');
  }
  const major = chromeMajorVersion(chromeBin);
  const port = await getFreePort();
  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'proof-cdp-'));
  const headlessFlag = major >= 112 ? '--headless=new' : '--headless';
  const args = [
    headlessFlag,
    `--remote-debugging-port=${port}`,
    `--user-data-dir=${userDataDir}`,
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--disable-sync',
    '--disable-translate',
    '--disable-default-apps',
    '--mute-audio',
    '--disable-gpu',
    '--remote-allow-origins=*',
    '--window-size=1280,960',
  ];
  if (process.platform === 'linux') args.push('--no-sandbox', '--disable-dev-shm-usage');

  const proc = spawn(chromeBin, args, { stdio: ['ignore', 'pipe', 'pipe'] });
  let stderrTail = '';
  proc.stderr.on('data', (d) => {
    stderrTail = (stderrTail + d.toString()).slice(-4000);
  });
  proc.on('exit', (code) => {
    if (code !== 0 && code !== null) stderrTail += `\n[chrome exited code ${code}]`;
  });

  // 等待 DevTools HTTP 端点就绪。
  const versionUrl = `http://127.0.0.1:${port}/json/version`;
  let versionInfo = null;
  const deadline = Date.now() + 20000;
  let lastErr = null;
  while (Date.now() < deadline) {
    try {
      versionInfo = await httpGetText(versionUrl);
      if (versionInfo.status === 200) {
        versionInfo = JSON.parse(versionInfo.body);
        break;
      }
    } catch (e) {
      lastErr = e;
    }
    await sleep(200);
  }
  if (!versionInfo || !versionInfo.webSocketDebuggerUrl) {
    throw new Error(`Chrome DevTools 端点未就绪（${chromeBin}）。${lastErr?.message || ''}\n${stderrTail}`);
  }

  const ws = new WebSocket(versionInfo.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    ws.addEventListener('open', resolve, { once: true });
    ws.addEventListener('error', () => reject(new Error('CDP WebSocket 连接失败')) , { once: true });
  });

  let nextId = 0;
  const pending = new Map();
  const listeners = new Set();
  ws.addEventListener('message', (ev) => {
    let msg;
    try {
      msg = JSON.parse(typeof ev.data === 'string' ? ev.data : Buffer.from(ev.data).toString());
    } catch {
      return;
    }
    if (msg.id != null && pending.has(msg.id)) {
      const { resolve, reject } = pending.get(msg.id);
      pending.delete(msg.id);
      if (msg.error) reject(new Error(`CDP ${msg.method || ''} error: ${msg.error.message || JSON.stringify(msg.error)}`));
      else resolve(msg.result);
      return;
    }
    if (msg.method) {
      for (const h of [...listeners]) {
        try {
          h(msg);
        } catch {
          /* 事件处理器异常不应中断连接 */
        }
      }
    }
  });
  ws.addEventListener('close', () => {
    for (const { reject } of pending.values()) reject(new Error('CDP 连接已关闭'));
    pending.clear();
  });

  const send = (method, params = {}, sessionId) =>
    new Promise((resolve, reject) => {
      const id = (nextId += 1);
      pending.set(id, { resolve, reject });
      ws.send(JSON.stringify({ id, method, params, ...(sessionId ? { sessionId } : {}) }));
      setTimeout(() => {
        if (pending.has(id)) {
          pending.delete(id);
          reject(new Error(`CDP 超时: ${method}`));
        }
      }, 30000);
    });

  const onEvent = (method, handler) => {
    const h = (msg) => {
      if (msg.method === method) handler(msg.params, msg);
    };
    listeners.add(h);
    return () => listeners.delete(h);
  };

  const close = async () => {
    try {
      ws.close();
    } catch {}
    try {
      proc.kill('SIGTERM');
      await Promise.race([
        new Promise((r) => proc.on('exit', r)),
        sleep(3000),
      ]);
      if (!proc.killed) proc.kill('SIGKILL');
    } catch {}
    try {
      fs.rmSync(userDataDir, { recursive: true, force: true });
    } catch {}
  };

  return {
    chromeBin,
    chromeVersion: versionInfo.Browser || 'unknown',
    send,
    onEvent,
    close,
    stderrTail: () => stderrTail,
  };
}

/** 一个场景 = 一个新标签页 + 一组网络记录 + 页面求值助手。 */
async function openScenario(browser, baseUrl, label) {
  const { targetId } = await browser.send('Target.createTarget', { url: 'about:blank' });
  const { sessionId } = await browser.send('Target.attachToTarget', { targetId, flatten: true });
  const send = (method, params) => browser.send(method, params, sessionId);

  await send('Page.enable');
  await send('Runtime.enable');
  await send('Network.enable');

  const cssResponses = [];
  const allRequests = [];
  const responseOrder = [];
  browser.onEvent('Network.requestWillBeSent', (p) => {
    allRequests.push({ url: p.request.url, type: p.type || '', requestId: p.requestId });
  });
  browser.onEvent('Network.responseReceived', (p) => {
    responseOrder.push(p.response.url);
    if (p.response.mimeType === 'text/css' || /\.css(\?|$)/i.test(p.response.url)) {
      cssResponses.push({
        url: p.response.url,
        status: p.response.status,
        mimeType: p.response.mimeType,
        order: cssResponses.length,
      });
    }
  });

  const evalJs = async (expression, { awaitPromise = true } = {}) => {
    const r = await send('Runtime.evaluate', {
      expression,
      awaitPromise,
      returnByValue: true,
      timeout: 30000,
    });
    if (r.exceptionDetails) {
      const desc = r.exceptionDetails.exception?.description || r.exceptionDetails.text || 'unknown';
      throw new Error(`[${label}] 页面 JS 异常: ${desc}`);
    }
    return r.result?.value;
  };

  const navigate = async (pathWithQuery) => {
    const loaded = new Promise((resolve) => {
      const off = browser.onEvent('Page.loadEventFired', () => {
        off();
        resolve();
      });
    });
    await send('Page.navigate', { url: `${baseUrl}${pathWithQuery}` });
    await loaded;
    await evalJs('window.ProofLab ? window.ProofLab.ready.then(()=>true) : Promise.reject(new Error("ProofLab missing"))');
    // 轮询直到基础组计算色真正生效（不依赖 load 事件时序）。
    await waitForCondition(
      () =>
        evalJs(`(() => {
          const rows = window.ProofLab.readAll();
          const exp = window.ProofLab.expectedAll(new Set(['base']));
          if (rows.length !== exp.length) return false;
          return rows.every((r, k) =>
            r.text === window.ProofLab.rgbString(exp[k].text) &&
            r.edge === window.ProofLab.rgbString(exp[k].edge));
        })()`),
      { timeout: 10000, interval: 40, name: 'base colors applied' },
    );
  };

  const waitForCondition = async (fn, { timeout = 15000, interval = 60, name = '' } = {}) => {
    const deadline = Date.now() + timeout;
    let lastErr;
    while (Date.now() < deadline) {
      try {
        const v = await fn();
        if (v) return v;
      } catch (e) {
        lastErr = e;
      }
      await sleep(interval);
    }
    throw new Error(`[${label}] 等待条件超时: ${name}${lastErr ? ` (${lastErr.message})` : ''}`);
  };

  return {
    label,
    send,
    evalJs,
    navigate,
    waitForCondition,
    cssResponses,
    allRequests,
    responseOrder,
    async close() {
      try {
        await send('Page.close');
      } catch {}
    },
  };
}

/* ---------------- 领域断言 ---------------- */

function assertColorTable(scene, check, n, loaded, stageLabel) {
  return scene.evalJs('window.ProofLab.readAll()').then((rows) => {
    check(`[${stageLabel}] readAll 返回 ${n} 张`, Array.isArray(rows) && rows.length === n,
      `got ${Array.isArray(rows) ? rows.length : typeof rows}`);
    const expected = expectedRows(n, loaded);
    const problems = [];
    for (const exp of expected) {
      const r = rows.find((x) => x.index === exp.index);
      if (!r) {
        problems.push(`#${exp.index} 未读到`);
        continue;
      }
      if (r.text !== exp.text) problems.push(`#${exp.index} 字色 ${r.text} != 期望 ${exp.text}`);
      if (r.edge !== exp.edge) problems.push(`#${exp.index} 边线 ${r.edge} != 期望 ${exp.edge}`);
      if (exp.forced && r.forced !== true) problems.push(`#${exp.index} 缺少强制标记`);
      if (!exp.forced && r.forced !== false) problems.push(`#${exp.index} 不应带强制标记`);
      if (exp.forced && r.borderTopWidth !== '4px') problems.push(`#${exp.index} 强制边线宽度=${r.borderTopWidth}（期望 4px）`);
      if (!exp.forced && r.borderTopWidth !== '2px') problems.push(`#${exp.index} 奇数边线宽度=${r.borderTopWidth}（期望 2px）`);
    }
    check(`[${stageLabel}] 逐张两色与约定完全一致（${loaded.join('+')}）`, problems.length === 0, problems.slice(0, 10).join('\n  '));
    return rows;
  });
}

function assertNetworkContract(scene, check, expectedCssBasenames, stageLabel) {
  const cssNames = scene.cssResponses.map((r) => path.basename(new URL(r.url).pathname));
  const cssOk = scene.cssResponses.length <= 3 && expectedCssBasenames.every((f) => cssNames.includes(f))
    && cssNames.filter((f) => f === 'archive.css').length === 0;
  check(`[${stageLabel}] 样式响应≤3 且为 ${expectedCssBasenames.join(',')}，无 archive`, cssOk,
    `实际 CSS 响应: ${JSON.stringify(cssNames)}；状态: ${scene.cssResponses.map((r) => `${path.basename(new URL(r.url).pathname)}:${r.status}`).join(', ')}`);
  const archiveHits = scene.allRequests.filter((r) => /archive/i.test(r.url));
  check(`[${stageLabel}] 全部网络请求中零 archive（含预取/fetch）`, archiveHits.length === 0,
    archiveHits.map((r) => r.url).join(', '));
  const prefetches = scene.allRequests.filter((r) => /rel=prefetch|prefetch/i.test(r.url));
  // prefetch 不会作为普通请求出现；DOM 侧再查 link。
  return { cssNames, archiveHits, prefetches };
}

async function assertDomNoArchive(scene, check, stageLabel) {
  const info = await scene.evalJs(`(() => ({
    archiveLinks: document.querySelectorAll('link[href*="archive"]').length,
    prefetchLinks: document.querySelectorAll('link[rel="prefetch"]').length,
    stylesheetLinks: Array.from(document.querySelectorAll('link[rel="stylesheet"]')).map(l => l.getAttribute('href')),
    archiveButtonDisabled: document.getElementById('open-archive').disabled,
    cardCount: document.querySelectorAll('.proof').length,
    summaryText: document.getElementById('verify-summary').textContent,
  }))()`);
  check(`[${stageLabel}] DOM 中无 archive 链接、无 prefetch、存档按钮禁用`,
    info.archiveLinks === 0 && info.prefetchLinks === 0 && info.archiveButtonDisabled === true,
    JSON.stringify(info, null, 2));
  return info;
}

/* ---------------- 场景定义 ---------------- */

async function scenarioColdBoundary(browser, baseUrl, n, check) {
  const scene = await openScenario(browser, baseUrl, `cold-n${n}`);
  try {
    await scene.navigate(`/index.html?n=${n}`);
    const lab = await scene.evalJs('window.ProofLab.state');
    check(`冷页 ?n=${n}：ProofLab.count === ${n}`, lab.count === n, `count=${lab.count}`);
    const domCount = await scene.evalJs('document.querySelectorAll(".proof").length');
    check(`冷页 ?n=${n}：DOM 渲染 ${n} 张卡片`, domCount === n, `dom=${domCount}`);

    await assertColorTable(scene, check, n, ['base'], `冷页基线 n=${n}`);
    assertNetworkContract(scene, check, ['base.css'], `冷页 n=${n}`);
    await assertDomNoArchive(scene, check, `冷页 n=${n}`);

    // 性能：挂载耗时 + 全量逐张读取耗时（阈值宽松，面向共享 CI）。
    const perf = await scene.evalJs(`(() => {
      const t0 = performance.now();
      const rows = window.ProofLab.readAll();
      const readMs = performance.now() - t0;
      return { mountMs: window.ProofLab.state.mountMs, readMs, rows: rows.length };
    })()`);
    check(`性能 n=${n}：渲染挂载 < 1000ms（实测 ${perf.mountMs.toFixed(1)}ms）`, perf.mountMs < 1000);
    check(`性能 n=${n}：${n} 张逐张 getComputedStyle 读取 < 500ms（实测 ${perf.readMs.toFixed(1)}ms）`,
      perf.readMs < 500 && perf.rows === n);
    console.log(`    性能数据 n=${n}: mount=${perf.mountMs.toFixed(2)}ms readAll=${perf.readMs.toFixed(2)}ms`);
  } finally {
    await scene.close();
  }
}

async function realClick(scene, selector) {
  await scene.evalJs(`document.querySelector(${JSON.stringify(selector)}).scrollIntoView({block:'center'})`);
  await sleep(80);
  const rect = await scene.evalJs(`(() => {
    const r = document.querySelector(${JSON.stringify(selector)}).getBoundingClientRect();
    return { x: r.x + r.width / 2, y: r.y + r.height / 2 };
  })()`);
  await scene.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: rect.x, y: rect.y });
  await scene.send('Input.dispatchMouseEvent', {
    type: 'mousePressed', x: rect.x, y: rect.y, button: 'left', buttons: 1, clickCount: 1,
  });
  await scene.send('Input.dispatchMouseEvent', {
    type: 'mouseReleased', x: rect.x, y: rect.y, button: 'left', buttons: 0, clickCount: 1,
  });
}

async function scenarioUiClicksMarkFirst(browser, baseUrl, check) {
  const n = 30;
  const scene = await openScenario(browser, baseUrl, 'ui-click-mark-first');
  try {
    await scene.navigate(`/index.html?n=${n}`);
    await scene.waitForCondition(() => scene.evalJs('window.ProofLab.state.snapshotCount >= 1'), { name: 'base snapshot' });

    // 真实鼠标点击「标记」按钮（正常入口）。
    await realClick(scene, '#open-mark');
    await scene.waitForCondition(() => scene.evalJs('window.ProofLab.state.snapshotCount >= 2'), { name: 'mark snapshot' });
    const btnMark = await scene.evalJs(`({disabled: document.getElementById('open-mark').disabled, text: document.getElementById('open-mark').textContent})`);
    check('点击后标记按钮变为已打开（disabled）', btnMark.disabled === true, JSON.stringify(btnMark));
    await assertColorTable(scene, check, n, ['base', 'mark'], '点击标记后 {B+M}');
    assertNetworkContract(scene, check, ['base.css', 'mark.css'], '标记打开后');

    // 再真实点击「警示」。
    await realClick(scene, '#open-warning');
    await scene.waitForCondition(() => scene.evalJs('window.ProofLab.state.snapshotCount >= 3'), { name: 'warning snapshot' });
    const btnWarn = await scene.evalJs(`({disabled: document.getElementById('open-warning').disabled, text: document.getElementById('open-warning').textContent})`);
    check('点击后警示按钮变为已打开（disabled）', btnWarn.disabled === true, JSON.stringify(btnWarn));
    await assertColorTable(scene, check, n, ['base', 'mark', 'warning'], '两组全开 {B+M+W}');
    const net = assertNetworkContract(scene, check, ['base.css', 'mark.css', 'warning.css'], '两组全开');
    await assertDomNoArchive(scene, check, '两组全开');

    // 页面自检面板必须报告全部符合。
    const summary = await scene.evalJs('document.getElementById("verify-summary").textContent');
    check('页面自检面板报告全部符合（含 ✓ 与 30）', summary.includes('✓') && summary.includes('30'), summary);

    // 重复点击已禁用按钮不应产生新样式请求/快照。
    const before = await scene.evalJs('window.ProofLab.state.snapshotCount');
    await scene.evalJs('document.getElementById("open-mark").click()'); // disabled 按钮 .click() 不触发事件
    await sleep(200);
    const after = await scene.evalJs('window.ProofLab.state.snapshotCount');
    check('已打开组重复点击不增加快照/请求', before === after, `before=${before} after=${after}`);
    return net;
  } finally {
    await scene.close();
  }
}

async function scenarioApiWarningFirst(browser, baseUrl, check) {
  const n = 27;
  const scene = await openScenario(browser, baseUrl, 'api-warning-first');
  try {
    await scene.navigate(`/index.html?n=${n}`);
    await scene.waitForCondition(() => scene.evalJs('window.ProofLab.state.snapshotCount >= 1'), { name: 'base snapshot' });

    // 顺序一：先警示（强字色、弱边线）。
    await scene.evalJs('window.ProofLab.openGroup("warning")', { awaitPromise: true });
    await assertColorTable(scene, check, n, ['base', 'warning'], '先到警示 {B+W}');
    assertNetworkContract(scene, check, ['base.css', 'warning.css'], '警示到达后');

    // 后到标记（字色弱于警示 → 字色不得倒退；边线强于警示但弱于基础 → 偶数边线仍为 E_B）。
    await scene.evalJs('window.ProofLab.openGroup("mark")', { awaitPromise: true });
    await assertColorTable(scene, check, n, ['base', 'warning', 'mark'], '后到标记 {B+W+M}');
    assertNetworkContract(scene, check, ['base.css', 'warning.css', 'mark.css'], '标记到达后');
    await assertDomNoArchive(scene, check, '逆序到达最终');

    // 逐快照核验“每到一组”的历史记录：每个快照对应其 loaded 集合的约定表。
    const snaps = await scene.evalJs('window.ProofLab.snapshots()');
    check('历史快照共 3 个（基线+两次到达）', Array.isArray(snaps) && snaps.length === 3, `len=${snaps?.length}`);
    const bySeq = new Map(snaps.map((s) => [s.seq, s]));
    const stageOf = { 0: ['base'], 1: ['base', 'warning'], 2: ['base', 'warning', 'mark'] };
    let snapProblems = [];
    for (const seq of [0, 1, 2]) {
      const s = bySeq.get(seq);
      if (!s) { snapProblems.push(`缺少 seq=${seq}`); continue; }
      const exp = expectedRows(n, stageOf[seq]);
      for (const e of exp) {
        const r = s.rows.find((x) => x.index === e.index);
        if (!r || r.text !== e.text || r.edge !== e.edge) {
          snapProblems.push(`seq=${seq} #${e.index}: ${r ? `${r.text}/${r.edge}` : 'missing'} != ${e.text}/${e.edge}`);
        }
      }
      if (s.pass !== n) snapProblems.push(`seq=${seq} 页面自检 pass=${s.pass}/${s.total}`);
    }
    check('每个到达快照的逐张两色都符合当时约定（颜色不倒退）', snapProblems.length === 0, snapProblems.slice(0, 10).join('\n  '));
  } finally {
    await scene.close();
  }
}

/**
 * 并发打开两组，并用 Fetch 域在请求阶段卡住其中一个，
 * 强制 CSS 响应的实际到达顺序为 forcedFirst。
 */
async function scenarioRaceOrder(browser, baseUrl, check, forcedFirst) {
  const scene = await openScenario(browser, baseUrl, `race-${forcedFirst}-first`);
  try {
    // 默认（无 n）冷页随机数量，题面要求落在 24–37。
    await scene.navigate('/index.html');
    const lab0 = await scene.evalJs('window.ProofLab.state');
    check(`随机冷页数量在 24–37 之间（实测 ${lab0.count}）`, lab0.count >= 24 && lab0.count <= 37);
    await scene.waitForCondition(() => scene.evalJs('window.ProofLab.state.snapshotCount >= 1'), { name: 'base snapshot' });
    const n = lab0.count;

    // 开启请求拦截，按 forcedFirst 控制放行顺序。
    await scene.send('Fetch.enable', {
      patterns: [{ urlPattern: '*styles/mark.css*' }, { urlPattern: '*styles/warning.css*' }],
    });
    const heldSecond = forcedFirst === 'mark' ? 'warning' : 'mark';
    const offPaused = browser.onEvent('Fetch.requestPaused', async (p) => {
      const url = p.request.url;
      const group = url.includes('/mark.css') ? 'mark' : url.includes('/warning.css') ? 'warning' : null;
      if (!group) {
        try { await scene.send('Fetch.continueRequest', { requestId: p.requestId }); } catch {}
        return;
      }
      try {
        if (group === forcedFirst) {
          await scene.send('Fetch.continueRequest', { requestId: p.requestId });
        } else {
          // 后到组延迟 700ms 再放行，确保响应顺序确定。
          await sleep(700);
          await scene.send('Fetch.continueRequest', { requestId: p.requestId });
        }
      } catch (e) {
        console.log(`    Fetch 放行异常(${group}): ${e.message}`);
      }
    });

    // 同一轮求值中并发触发两个打开动作（真实 <link> 注入 + 网络请求）。
    const done = await scene.evalJs(
      'Promise.all([window.ProofLab.openGroup("mark"), window.ProofLab.openGroup("warning")]).then(()=>"BOTH_DONE")',
      { awaitPromise: true },
    );
    check('并发打开两组均完成加载与快照', done === 'BOTH_DONE', String(done));

    offPaused();
    try { await scene.send('Fetch.disable'); } catch {}

    await assertColorTable(scene, check, n, ['base', 'mark', 'warning'],
      `竞态最终（强制 ${forcedFirst} 先到达）`);

    const snaps = await scene.evalJs('window.ProofLab.snapshots()');
    const arrivalSeq = snaps.filter((s) => s.seq >= 1).map((s) => s.arrived);
    check(`实际到达顺序被网络闸门强制为 ${forcedFirst} 先`, arrivalSeq[0] === forcedFirst && arrivalSeq.length === 2,
      `arrivalSeq=${JSON.stringify(arrivalSeq)}`);

    // 两个中间快照分别对应“只到了第一组”和“两组都到”。
    const firstSnap = snaps.find((s) => s.arrived === forcedFirst);
    const secondSnap = snaps.find((s) => s.arrived === heldSecond);
    const snapProblems = [];
    for (const [s, loaded] of [
      [firstSnap, ['base', forcedFirst]],
      [secondSnap, ['base', 'mark', 'warning']],
    ]) {
      if (!s) { snapProblems.push('缺少快照'); continue; }
      const exp = expectedRows(n, loaded);
      for (const e of exp) {
        const r = s.rows.find((x) => x.index === e.index);
        if (!r || r.text !== e.text || r.edge !== e.edge) {
          snapProblems.push(`arrived=${s.arrived} #${e.index}: ${r ? `${r.text}/${r.edge}` : 'missing'} != ${e.text}/${e.edge}`);
        }
      }
    }
    check('任意到达顺序下，每到一组的中间快照都符合当时约定（无倒退）', snapProblems.length === 0,
      snapProblems.slice(0, 10).join('\n  '));

    const net = assertNetworkContract(scene, check, ['base.css', 'mark.css', 'warning.css'],
      `竞态 ${forcedFirst}-first 网络`);
    // 响应接收顺序中，附加两组的先后应与闸门一致。
    const extraOrder = net.cssNames.filter((f) => f === 'mark.css' || f === 'warning.css');
    check(`CSS 响应到达顺序为 ${forcedFirst}.css 在前`, extraOrder[0] === `${forcedFirst}.css`,
      `cssNames=${JSON.stringify(net.cssNames)}`);
    await assertDomNoArchive(scene, check, `竞态 ${forcedFirst}-first`);
  } finally {
    try { await scene.send('Fetch.disable'); } catch {}
    await scene.close();
  }
}

async function scenarioArchiveServedButUnused(staticInfo, check) {
  // 存档文件真实存在于静态服务器（可直接访问），但页面流程从不请求它。
  const r = await httpGetText(`${staticInfo.url}/styles/archive.css`);
  check('存档样式文件在服务器上真实存在且返回 200', r.status === 200, `status=${r.status}`);
  check('archive.css 内含存档合成色值', r.body.includes(PALETTE.archive.text) && r.body.includes(PALETTE.archive.edge),
    '未找到存档色令牌');
  const index = await httpGetText(`${staticInfo.url}/index.html`);
  check('入口 HTML 只引用 base.css 一个样式表',
    /<link[^>]*rel="stylesheet"[^>]*href="styles\/base\.css"/.test(index.body)
      && !/archive\.css|mark\.css|warning\.css/.test(index.body),
    'index.html 中出现了额外样式引用');
  const appJs = await httpGetText(`${staticInfo.url}/js/app.js`);
  check('app.js 对 archive 有禁用守卫（openGroup 拒绝 archive）',
    appJs.body.includes("id === 'archive'") && appJs.body.includes('存档组未启用'),
    '缺少 archive 禁用逻辑');
}

/* ---------------- 主流程 ---------------- */

async function main() {
  console.log('=== 校样页浏览器核验（零依赖 CDP + 本机 Chrome）===');
  if (!fs.existsSync(WEB_DIR)) {
    console.error(`找不到 web 目录: ${WEB_DIR}`);
    process.exit(2);
  }
  const staticInfo = await startStaticServer();
  staticInfo.url = `http://127.0.0.1:${staticInfo.port}`;
  console.log(`静态服务器: ${staticInfo.url}  (root=${WEB_DIR})`);
  console.log(`浏览器探测: ${findChrome() || '未找到（请设置 CHROME_BIN）'}`);

  const run = async (name, fn) => {
    console.log(`\n--- 场景: ${name} ---`);
    const b = await launchBrowser(); // 每场景独立 profile，杜绝缓存/状态串扰
    try {
      await fn(b);
    } catch (e) {
      check(`场景 ${name} 执行未抛异常`, false, e.stack || e.message);
      console.log(b.stderrTail?.().slice(-1500));
    } finally {
      await b.close();
    }
  };

  try {
    await scenarioArchiveServedButUnused(staticInfo, check);
    await run('冷页面边界 n=24（下界）', (b) => scenarioColdBoundary(b, staticInfo.url, 24, check));
    await run('冷页面边界 n=37（上界）+ 性能', (b) => scenarioColdBoundary(b, staticInfo.url, 37, check));
    await run('真实按钮点击 · 标记先于警示（n=30）', (b) => scenarioUiClicksMarkFirst(b, staticInfo.url, check));
    await run('API 顺序 · 警示先于标记（n=27，含历史快照）', (b) => scenarioApiWarningFirst(b, staticInfo.url, check));
    await run('网络竞态 · 强制 mark 先到达（随机 n）', (b) => scenarioRaceOrder(b, staticInfo.url, check, 'mark'));
    await run('网络竞态 · 强制 warning 先到达（随机 n）', (b) => scenarioRaceOrder(b, staticInfo.url, check, 'warning'));
  } finally {
    await new Promise((r) => staticInfo.server.close(r));
  }

  console.log('\n=== 核验汇总 ===');
  console.log(`断言数: ${stats.checks}；失败: ${stats.failures.length}`);
  if (stats.failures.length) {
    console.log('\n失败项:');
    for (const f of stats.failures) console.log(`- ${f.name}${f.detail ? `\n  ${String(f.detail).slice(0, 800)}` : ''}`);
    console.log('\nRESULT: FAIL');
    process.exit(1);
  }
  console.log('RESULT: PASS —— 全部正常/边界/顺序/网络/性能断言通过。');
  process.exit(0);
}

main().catch((e) => {
  console.error('核验器自身致命错误:', e);
  process.exit(2);
});

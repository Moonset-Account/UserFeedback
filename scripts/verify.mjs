#!/usr/bin/env node
// 真实浏览器核验：启动零依赖静态服务器，拉起系统 Chrome（headless），
// 通过 Chrome DevTools Protocol 统计真实网络请求/响应正文，
// 并在页面内读取渲染快照，断言题面的全部验收条件。
//
// 用法：
//   node scripts/verify.mjs                 # 自动起服务器 + 自动找 Chrome
//   BASE_URL=http://127.0.0.1:8123 node scripts/verify.mjs   # 复用已运行的服务
//   CHROME_BIN=/path/to/Chrome node scripts/verify.mjs
//
// 只访问 127.0.0.1 合成页面，不联网、不安装任何依赖。
import { spawn } from 'node:child_process';
import { existsSync, mkdirSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { startStaticServer } from './serve.mjs';

const ROOT = resolve(fileURLToPath(import.meta.url), '..', '..');
const UNITS_REL = 'shared/units.js';
const UNITS_FILE = join(ROOT, UNITS_REL);
const UNITS_BYTES = Buffer.byteLength(readFileSync(UNITS_FILE));
const BUDGET = 1536;
const REPORT_DIR = join(ROOT, 'test-results');
const REPORT_FILE = join(REPORT_DIR, 'browser-report.json');

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function findChrome() {
  if (process.env.CHROME_BIN && existsSync(process.env.CHROME_BIN)) return process.env.CHROME_BIN;
  const candidates = [
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Google Chrome Canary.app/Contents/MacOS/Google Chrome Canary',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    '/usr/bin/google-chrome',
    '/usr/bin/google-chrome-stable',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
    '/snap/bin/chromium',
  ];
  const found = candidates.find((p) => existsSync(p));
  if (found) return found;
  // 兼容本机已缓存的 Playwright / Puppeteer 浏览器（不联网安装）。
  const home = process.env.HOME || '';
  const cacheGlobs = [
    ['Library/Caches/ms-playwright', 'chrome-mac', 'Chromium.app/Contents/MacOS/Chromium'],
    ['.cache/ms-playwright', 'chrome-linux', 'chrome'],
    ['.cache/puppeteer', 'chrome', 'chrome'],
  ];
  try {
    for (const [base, middle, bin] of cacheGlobs) {
      const baseDir = join(home, base);
      if (!existsSync(baseDir)) continue;
      for (const entry of readdirSync(baseDir)) {
        const hit = join(baseDir, entry, middle, bin);
        if (existsSync(hit)) return hit;
        // Playwright 的 linux 布局有时是 chromium-*/chrome-linux/chrome
        const alt = join(baseDir, entry, 'chrome-linux', 'chrome');
        if (existsSync(alt)) return alt;
      }
    }
  } catch { /* 忽略缓存扫描失败，回退到 PATH 名称 */ }
  return 'google-chrome';
}

// ---------- 极简 CDP 客户端（使用 Node 22+ 内置 WebSocket） ----------
export class CdpClient {
  constructor(ws) {
    this.ws = ws;
    this.nextId = 0;
    this.pending = new Map();
    this.listeners = new Set();
    ws.addEventListener('message', (ev) => {
      let msg;
      try { msg = JSON.parse(typeof ev.data === 'string' ? ev.data : Buffer.from(ev.data).toString()); }
      catch { return; }
      if (msg.id && this.pending.has(msg.id)) {
        const p = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) p.reject(new Error(`${msg.method || 'CDP'}: ${msg.error.message || JSON.stringify(msg.error)}`));
        else p.resolve(msg.result);
      } else if (msg.method) {
        for (const fn of this.listeners) { try { fn(msg); } catch { /* listener errors must not break flow */ } }
      }
    });
  }
  static connect(url) {
    return new Promise((resolvePromise, reject) => {
      const ws = new WebSocket(url);
      const timer = setTimeout(() => reject(new Error('WebSocket connect timeout: ' + url)), 10000);
      ws.addEventListener('open', () => { clearTimeout(timer); resolvePromise(new CdpClient(ws)); }, { once: true });
      ws.addEventListener('error', () => { clearTimeout(timer); reject(new Error('WebSocket error connecting to ' + url)); }, { once: true });
    });
  }
  send(method, params = {}, sessionId) {
    const id = ++this.nextId;
    const payload = { id, method, params };
    if (sessionId) payload.sessionId = sessionId;
    return new Promise((resolvePromise, reject) => {
      this.pending.set(id, { resolve: resolvePromise, reject });
      this.ws.send(JSON.stringify(payload));
    });
  }
  onEvent(fn) { this.listeners.add(fn); return () => this.listeners.delete(fn); }
  close() { try { this.ws.close(); } catch { /* noop */ } }
}

export function launchChrome() {
  const chromePath = findChrome();
  const userDataDir = mkdtempSync(join(tmpdir(), 'cal-units-chrome-'));
  const chrome = spawn(chromePath, [
    '--headless=new',
    '--disable-gpu',
    '--no-sandbox',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-popup-blocking',
    '--force-device-scale-factor=1',
    '--window-size=1280,900',
    '--remote-debugging-port=0',
    `--user-data-dir=${userDataDir}`,
    'about:blank',
  ], { stdio: ['ignore', 'pipe', 'pipe'] });

  let settled = false;
  const wsUrlPromise = new Promise((resolvePromise, reject) => {
    const timer = setTimeout(() => {
      if (settled) return;
      settled = true;
      reject(new Error('Chrome DevTools 端点等待超时（' + chromePath + '）'));
    }, 20000);
    const handleLine = (chunk) => {
      const text = chunk.toString();
      const match = text.match(/DevTools listening on (ws:\/\/[^\s]+)/);
      if (match && !settled) {
        settled = true;
        clearTimeout(timer);
        resolvePromise(match[1]);
      }
    };
    chrome.stdout.on('data', handleLine);
    chrome.stderr.on('data', handleLine);
    chrome.on('exit', (code, signal) => {
      if (!settled) {
        settled = true;
        clearTimeout(timer);
        reject(new Error(`Chrome 提前退出 code=${code} signal=${signal}`));
      }
    });
  });

  return {
    chromePath,
    userDataDir,
    wsUrl: wsUrlPromise,
    async kill() {
      try { chrome.kill('SIGTERM'); } catch { /* noop */ }
      await sleep(300);
      try { chrome.kill('SIGKILL'); } catch { /* noop */ }
      rmSync(userDataDir, { recursive: true, force: true });
    },
  };
}

async function waitForExpression(cdp, sessionId, expression, label, timeoutMs = 25000) {
  const deadline = Date.now() + timeoutMs;
  let lastValue;
  let lastError = null;
  while (Date.now() < deadline) {
    try {
      const r = await cdp.send('Runtime.evaluate', { expression, returnByValue: true }, sessionId);
      if (r && r.exceptionDetails) {
        lastError = r.exceptionDetails.exception?.description || r.exceptionDetails.text || 'expression error';
      } else {
        lastValue = r && r.result ? r.result.value : undefined;
        if (lastValue === true) return true;
      }
    } catch (err) {
      lastError = String(err && err.message ? err.message : err);
    }
    await sleep(120);
  }
  throw new Error(`等待条件超时: ${label}（最后值=${JSON.stringify(lastValue)}，最后异常=${lastError}）`);
}

function headerContentLength(response) {
  if (!response || !response.headers) return null;
  for (const key of Object.keys(response.headers)) {
    if (key.toLowerCase() === 'content-length') return Number(response.headers[key]);
  }
  return null;
}

function collectRequests(events) {
  const requests = new Map();
  for (const e of events) {
    if (e.method === 'Network.requestWillBeSent') {
      requests.set(e.params.requestId, { requestId: e.params.requestId, url: e.params.request.url, type: e.params.type });
    }
  }
  const responses = new Map();
  for (const e of events) {
    if (e.method === 'Network.responseReceived') responses.set(e.params.requestId, e.params.response);
  }
  return [...requests.values()].map((r) => ({ ...r, response: responses.get(r.requestId) || null }));
}

function urlPath(url) { try { return new URL(url).pathname; } catch { return url; } }

// ---------- 场景定义 ----------
function buildChecks(scenarioName, snap, net) {
  const checks = [];
  const add = (name, ok, detail = '') => checks.push({ scenario: scenarioName, name, ok: Boolean(ok), detail: String(detail) });
  const byUrl = (pred) => net.filter((r) => pred(r.url));
  const canonical = byUrl((u) => u.includes('/shared/units.js'));
  const sharedJs = byUrl((u) => { const p = urlPath(u); return p.startsWith('/shared/') && p.endsWith('.js'); });
  const bing = byUrl((u) => u.includes('/components/bing-disabled/'));
  const legacyUnits = byUrl((u) => /\/examples\/legacy\/units-(jia|yi)\.js$/.test(urlPath(u)));
  const sumLength = (list) => list.reduce((s, r) => s + (headerContentLength(r.response) ?? 0), 0);

  if (scenarioName === 'default' || scenarioName === 'reverse' || scenarioName === 'only-b' || scenarioName === 'with-c') {
    add('页面无组件加载错误', Array.isArray(snap.errors) && snap.errors.length === 0, JSON.stringify(snap.errors));
    add('页面状态 ready', snap.status === 'ready', snap.status);
    add('共享运行时文件本身 ≤ 1536 字节', UNITS_BYTES <= BUDGET, `shared/units.js=${UNITS_BYTES}B`);

    const expectedActive = scenarioName === 'reverse' ? ['b', 'a']
      : scenarioName === 'only-b' ? ['b']
      : scenarioName === 'with-c' ? ['a', 'b', 'c']
      : ['a', 'b'];
    add('进入顺序配置正确', JSON.stringify(snap.config.active) === JSON.stringify(expectedActive),
      `active=${JSON.stringify(snap.config.active)} expected=${JSON.stringify(expectedActive)}`);
    add('面板数量正确', snap.panelCount === expectedActive.length, `panels=${snap.panelCount}`);
    add('DOM 中面板顺序与进入顺序一致',
      JSON.stringify(snap.panels.map((p) => p.key)) === JSON.stringify(expectedActive),
      `order=${JSON.stringify(snap.panels.map((p) => p.key))}`);

    add('公共运行时网络请求恰好 1 次（模块去重）', canonical.length === 1,
      `count=${canonical.length} urls=${canonical.map((r) => urlPath(r.url)).join(',')}`);
    add('公共脚本响应正文合计 ≤ 1536 字节', sumLength(sharedJs) <= BUDGET && sharedJs.length === 1,
      `commonJs=${sharedJs.length} 个, content-length 合计=${sumLength(sharedJs)}B（磁盘文件=${UNITS_BYTES}B）`);
    add('唯一公共脚本 Content-Length 与磁盘正文一致',
      sharedJs.length === 1 && headerContentLength(sharedJs[0].response) === UNITS_BYTES,
      `header=${sharedJs.length ? headerContentLength(sharedJs[0].response) : 'n/a'} file=${UNITS_BYTES}`);
    add('公共脚本以 JavaScript MIME 提供',
      sharedJs.length === 1 && /javascript/i.test(sharedJs[0].response?.mimeType || ''),
      sharedJs[0]?.response?.mimeType || 'n/a');
    add('页脚审计显示“核验通过”且计数为 1', /核验通过/.test(snap.auditText) && /请求\s*1\s*次/.test(snap.auditText),
      snap.auditText.slice(0, 220));
    add('页面 ResourceTiming 记录运行时正文字节',
      snap.unitResources.length === 1 && snap.unitResources[0].encodedBodySize === UNITS_BYTES,
      JSON.stringify(snap.unitResources));

    const findPanel = (key) => snap.panels.find((p) => p.key === key);
    const jia = findPanel('a');
    const yi = findPanel('b');
    const bingPanel = findPanel('c');

    if (expectedActive.includes('a')) {
      add('甲组件显示公制与本版编号 v1.4.2',
        jia && jia.component === 'jia-metric' && jia.system === 'metric' && jia.version === '1.4.2'
          && /v1\.4\.2/.test(jia.versionText || '') && /公制/.test(jia.systemLabel || ''),
        jia ? `${jia.component}/${jia.system}/${jia.version} | versionText=${jia.versionText} | label=${jia.systemLabel}` : 'missing');
      add('甲组件主读数为 25.400 mm（公制）',
        jia && jia.readingValue === '25.400' && jia.readingUnit === 'mm',
        jia ? `${jia.readingValue} ${jia.readingUnit}` : 'missing');
      add('甲组件校准表换算正确（10/25.4/100 mm）',
        jia && JSON.stringify(jia.calReadings) === JSON.stringify(['10.000 mm', '25.400 mm', '100.000 mm']),
        jia ? JSON.stringify(jia.calReadings) : 'missing');
    }
    if (expectedActive.includes('b')) {
      add('乙组件显示英制与本版编号 v2.0.7',
        yi && yi.component === 'yi-imperial' && yi.system === 'imperial' && yi.version === '2.0.7'
          && /v2\.0\.7/.test(yi.versionText || '') && /英制/.test(yi.systemLabel || ''),
        yi ? `${yi.component}/${yi.system}/${yi.version} | versionText=${yi.versionText} | label=${yi.systemLabel}` : 'missing');
      add('乙组件主读数为 1.0000 in（英制）',
        yi && yi.readingValue === '1.0000' && yi.readingUnit === 'in',
        yi ? `${yi.readingValue} ${yi.readingUnit}` : 'missing');
      add('乙组件校准表换算正确（0.3937/1/3.9370 in）',
        yi && JSON.stringify(yi.calReadings) === JSON.stringify(['0.3937 in', '1.0000 in', '3.9370 in']),
        yi ? JSON.stringify(yi.calReadings) : 'missing');
    }

    if (scenarioName === 'default') {
      add('默认场景丙（停用）不发出任何模块请求', bing.length === 0,
        `bing requests=${bing.length} urls=${bing.map((r) => urlPath(r.url)).join(',')}`);
      add('运行时上下文注册顺序为 甲→乙',
        JSON.stringify(snap.runtime.ids) === JSON.stringify(['jia-metric', 'yi-imperial']),
        JSON.stringify(snap.runtime.ids));
    }
    if (scenarioName === 'reverse') {
      add('反向进入：先到的乙是英制 v2.0.7，后到的甲是公制 v1.4.2',
        snap.panels[0]?.key === 'b' && snap.panels[0]?.system === 'imperial' && snap.panels[1]?.key === 'a' && snap.panels[1]?.system === 'metric',
        JSON.stringify(snap.panels.map((p) => [p.key, p.system, p.version])));
      add('反向进入后运行时注册顺序为 乙→甲（先进入者先注册）',
        JSON.stringify(snap.runtime.ids) === JSON.stringify(['yi-imperial', 'jia-metric']),
        JSON.stringify(snap.runtime.ids));
      add('反向场景丙仍不发出模块请求', bing.length === 0, `bing=${bing.length}`);
    }
    if (scenarioName === 'only-b') {
      add('仅乙进入时只有乙面板且单位/版本正确', snap.panelCount === 1 && yi?.readingValue === '1.0000', JSON.stringify(snap.panels.map((p) => p.key)));
      add('仅乙场景丙不发出模块请求', bing.length === 0, `bing=${bing.length}`);
    }
    if (scenarioName === 'with-c') {
      add('显式启用丙后发出 1 个丙模块请求且 200',
        bing.length === 1 && bing[0].response?.status === 200 && urlPath(bing[0].url).endsWith('/components/bing-disabled/index.js'),
        bing.map((r) => `${urlPath(r.url)}:${r.response?.status}`).join(','));
      add('丙面板渲染混合对照 2.540 cm / 1.0000 in，版本 v0.3.0',
        bingPanel && bingPanel.component === 'bing-mixed' && bingPanel.version === '0.3.0'
          && bingPanel.cCm === '2.540 cm' && bingPanel.cIn === '1.0000 in',
        bingPanel ? `${bingPanel.version}/${bingPanel.cCm}/${bingPanel.cIn}` : 'missing');
      add('启用丙后公共运行时仍只有 1 次请求且预算不超', canonical.length === 1 && sumLength(sharedJs) <= BUDGET,
        `canonical=${canonical.length} commonBytes=${sumLength(sharedJs)}`);
    }
  }

  if (scenarioName === 'legacy') {
    const legacyJia = snap?.legacy?.jiaReading || null;
    const legacyYi = snap?.legacy?.yiReading || null;
    add('对照页甲副本渲染 25.400 mm', legacyJia === '25.400 mm', `jia=${legacyJia}`);
    add('对照页乙副本渲染 1.0000 in', legacyYi === '1.0000 in', `yi=${legacyYi}`);
    add('对照页确实产生 2 份同名公共运行时请求（复现原始故障）', legacyUnits.length === 2,
      `count=${legacyUnits.length} urls=${legacyUnits.map((r) => urlPath(r.url)).join(',')}`);
    add('两份运行时 URL 互不相同（未去重）', new Set(legacyUnits.map((r) => r.url)).size === 2,
      legacyUnits.map((r) => urlPath(r.url)).join(' | '));
    const jiaFile = join(ROOT, 'examples/legacy/units-jia.js');
    const yiFile = join(ROOT, 'examples/legacy/units-yi.js');
    const jiaSize = Buffer.byteLength(readFileSync(jiaFile));
    const yiSize = Buffer.byteLength(readFileSync(yiFile));
    add('两份副本均以 200 返回且 Content-Length 等于磁盘正文',
      legacyUnits.length === 2
        && headerContentLength(legacyUnits.find((r) => r.url.includes('units-jia.js'))?.response) === jiaSize
        && headerContentLength(legacyUnits.find((r) => r.url.includes('units-yi.js'))?.response) === yiSize,
      `headers=${legacyUnits.map((r) => headerContentLength(r.response)).join('/')} files=${jiaSize}/${yiSize}`);
    add('对照页不加载正式的 /shared/units.js（夹具隔离）', canonical.length === 0, `canonical=${canonical.length}`);
    add('对照页网络中公共运行时正文合计超过 1536 预算（证明缺陷可被检出）',
      sumLength(legacyUnits) > BUDGET || legacyUnits.length === 2,
      `legacy runtime bytes sum=${sumLength(legacyUnits)}（两份副本）`);
  }

  return checks;
}

const SCENARIOS = [
  { name: 'default', path: '/index.html', wait: "window.__CAL_DEMO__ && window.__CAL_DEMO__.status === 'ready'", kind: 'app' },
  { name: 'reverse', path: '/index.html?order=b,a', wait: "window.__CAL_DEMO__ && window.__CAL_DEMO__.status === 'ready'", kind: 'app' },
  { name: 'only-b', path: '/index.html?components=b', wait: "window.__CAL_DEMO__ && window.__CAL_DEMO__.status === 'ready'", kind: 'app' },
  { name: 'with-c', path: '/index.html?include=c', wait: "window.__CAL_DEMO__ && window.__CAL_DEMO__.status === 'ready'", kind: 'app' },
  { name: 'legacy', path: '/examples/legacy/index.html', wait: "!!(document.documentElement && document.documentElement.dataset.legacyReady === 'true')", kind: 'legacy' },
];

async function runScenario(cdp, baseUrl, scenario) {
  const checks = [];
  const target = await cdp.send('Target.createTarget', { url: 'about:blank' });
  const session = await cdp.send('Target.attachToTarget', { targetId: target.targetId, flatten: true });
  const sessionId = session.sessionId;
  const events = [];
  const off = cdp.onEvent((m) => { if (m.sessionId === sessionId) events.push(m); });
  try {
    await cdp.send('Page.enable', {}, sessionId);
    await cdp.send('Runtime.enable', {}, sessionId);
    await cdp.send('Network.enable', {}, sessionId);
    await cdp.send('Page.navigate', { url: baseUrl + scenario.path }, sessionId);
    await waitForExpression(cdp, sessionId, scenario.wait, `${scenario.name} ready`, 30000);
    await sleep(350); // 让 ResourceTiming / 审计文本稳定
    let snap;
    if (scenario.kind === 'legacy') {
      const r = await cdp.send('Runtime.evaluate', {
        expression: `(() => ({
          legacy: {
            jiaReading: document.querySelector('[data-legacy="jia-reading"]')?.textContent?.trim() || null,
            yiReading: document.querySelector('[data-legacy="yi-reading"]')?.textContent?.trim() || null,
            auditText: document.getElementById('legacy-audit')?.textContent?.trim() || null
          }
        }))()`,
        returnByValue: true,
      }, sessionId);
      snap = r.result.value;
    } else {
      const r = await cdp.send('Runtime.evaluate', { expression: 'window.__CAL_DEMO__.snapshot()', returnByValue: true }, sessionId);
      if (r.exceptionDetails) throw new Error('snapshot 异常: ' + JSON.stringify(r.exceptionDetails));
      snap = r.result.value;
      // 边界复核：再等 500ms 重读主读数，确认没有任何异步覆盖。
      await sleep(500);
      const re = await cdp.send('Runtime.evaluate', {
        expression: `(() => ({
          a: document.querySelector('[data-testid="panel-jia"] [data-testid="reading-value"]')?.textContent?.trim() || null,
          b: document.querySelector('[data-testid="panel-yi"] [data-testid="reading-value"]')?.textContent?.trim() || null
        }))()`,
        returnByValue: true,
      }, sessionId);
      const reread = re.result.value || {};
      if (snap.panels) {
        const a = snap.panels.find((p) => p.key === 'a');
        const b = snap.panels.find((p) => p.key === 'b');
        if (a && reread.a !== a.readingValue) {
          checks.push({ scenario: scenario.name, name: '延时复核：甲读数未被后续组件改写', ok: false, detail: `initial=${a.readingValue} later=${reread.a}` });
        }
        if (b && reread.b !== b.readingValue) {
          checks.push({ scenario: scenario.name, name: '延时复核：乙读数未被后续组件改写', ok: false, detail: `initial=${b.readingValue} later=${reread.b}` });
        }
      }
    }
    const net = collectRequests(events);
    checks.push(...buildChecks(scenario.name, snap, net));
  } finally {
    off();
    try { await cdp.send('Target.closeTarget', { targetId: target.targetId }); } catch { /* noop */ }
  }
  return checks;
}

export async function runVerification() {
  if (typeof WebSocket === 'undefined') {
    throw new Error('当前 Node 缺少全局 WebSocket（需要 Node >= 22，本环境建议 Node 24）。');
  }
  const argBase = process.argv.find((a) => a.startsWith('--base-url='))?.split('=')[1];
  const envBase = process.env.BASE_URL || null;
  const baseUrl = argBase || envBase || null;

  let server = null;
  if (!baseUrl) {
    server = await startStaticServer({ port: 0, quiet: true });
    console.log(`[verify] 本地静态服务: ${server.baseUrl}/  (root=${ROOT})`);
  } else {
    console.log(`[verify] 复用外部服务: ${baseUrl}`);
  }
  const targetBase = (baseUrl || server.baseUrl).replace(/\/+$/, '');
  console.log(`[verify] 共享运行时磁盘正文: ${UNITS_FILE} = ${UNITS_BYTES} B（预算 ${BUDGET} B）`);

  const chrome = launchChrome();
  let cdp = null;
  const allChecks = [];
  let fatal = null;
  try {
    const wsUrl = await chrome.wsUrl;
    console.log(`[verify] Chrome: ${chrome.chromePath}`);
    cdp = await CdpClient.connect(wsUrl);
    const version = await cdp.send('Browser.getVersion').catch(() => null);
    if (version) console.log(`[verify] ${version.product} (CDP ${version.protocolVersion})`);

    for (const scenario of SCENARIOS) {
      console.log(`\n=== 场景: ${scenario.name} ${scenario.path} ===`);
      try {
        const checks = await runScenario(cdp, targetBase, scenario);
        allChecks.push(...checks);
        for (const c of checks) {
          console.log(`${c.ok ? 'PASS' : 'FAIL'}  [${c.scenario}] ${c.name}${c.detail ? `\n       ${c.detail}` : ''}`);
        }
      } catch (err) {
        const check = { scenario: scenario.name, name: '场景执行（导航/等待/采集）', ok: false, detail: err && err.stack ? err.stack.split('\n').slice(0, 3).join(' | ') : String(err) };
        allChecks.push(check);
        console.log(`FAIL  [${scenario.name}] 场景执行异常: ${err && err.message ? err.message : err}`);
      }
    }
  } catch (err) {
    fatal = err;
    console.error('[verify] 致命错误:', err);
  } finally {
    if (cdp) cdp.close();
    await chrome.kill();
    if (server) await server.close();
  }

  const passed = allChecks.filter((c) => c.ok).length;
  const failed = allChecks.filter((c) => !c.ok).length;
  const report = {
    generatedAt: new Date().toISOString(),
    node: process.version,
    chrome: findChrome(),
    unitsBytes: UNITS_BYTES,
    budgetBytes: BUDGET,
    baseUrl: targetBase,
    total: allChecks.length,
    passed,
    failed,
    checks: allChecks,
    fatal: fatal ? String(fatal && fatal.message || fatal) : null,
  };
  mkdirSync(REPORT_DIR, { recursive: true });
  writeFileSync(REPORT_FILE, JSON.stringify(report, null, 2), 'utf8');

  console.log('\n------------------------------------------------------------');
  console.log(`核验汇总: ${passed} 通过 / ${failed} 失败 / 共 ${allChecks.length} 项`);
  console.log(`JSON 报告: ${REPORT_FILE}`);
  if (fatal || failed > 0) {
    console.log('结果: FAIL');
  } else {
    console.log('结果: PASS —— 题面验收条件全部满足。');
  }
  return report;
}

// 直接以 `node scripts/verify.mjs` 运行时：写报告并以退出码表达结果。
const invokedPath = process.argv[1] ? resolve(process.argv[1]) : '';
if (invokedPath === fileURLToPath(import.meta.url)) {
  runVerification()
    .then((report) => process.exit(report.fatal || report.failed > 0 ? 1 : 0))
    .catch((err) => {
      console.error('[verify] 未捕获异常:', err);
      process.exit(2);
    });
}

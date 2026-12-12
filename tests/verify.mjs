#!/usr/bin/env node
/* ============================================================
 * 晨钟日报 · 阅读窗艺术指导 —— 真实浏览器核验（零第三方依赖）
 *
 * 运行：
 *   node tests/verify.mjs                # 自动启动内置静态服务 + 查找本机 Chrome/Chromium
 *   npm test                             # 同上
 *   BASE_URL=http://127.0.0.1:8000 node tests/verify.mjs   # 核验已在运行的服务
 *   node tests/verify.mjs --base-url=http://127.0.0.1:8000
 *
 * 核验内容（对应题面公开样例 + 边界）：
 *   1. 静态资源：红签 SVG 恰为 4096 B / 20×32，绿签 SVG 恰为 12288 B / 80×20；
 *   2. 冷开 ?w=240 / ?w=280：网络瀑布只有红签一个封面请求、正文 4096 B；
 *   3. 封面解码前后 #articleTitle 位置 spread ≤ 1 CSS px（rAF 采样 + LayoutShift）；
 *   4. 扩张到 340 / 380（含真实鼠标点击）：切换绿签、像素主色为绿、
 *      渲染比例分别为 340:85 / 380:95；
 *   5. 折回原宽：红签恢复、像素主色为红、原题签仍在；
 *   6. 边界 299→窄、300→宽、301→宽；滑块键盘与右缘拖拽均可跨越断点；
 *   7. 整次访问封面 200 响应正文（按 URL 去重）合计恰为 16384 B ≤ 16 KiB，
 *      服务端实际发送的封面正文同样 ≤ 16 KiB（折回走缓存/304）；
 *   8. 无页面异常、无 console error；并保存关键截图到 tests/artifacts/。
 *
 * 退出码：0 全部通过；1 有用例失败；2 未找到可用浏览器。
 * ============================================================ */
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import net from 'node:net';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { startServer } from '../serve.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(__dirname, '..');
const ARTIFACT_DIR = path.join(__dirname, 'artifacts');

const RED_FILE = 'cover-red-vertical-20x32.svg';
const GREEN_FILE = 'cover-green-horizontal-80x20.svg';
const RED_PART = '/assets/' + RED_FILE;
const GREEN_PART = '/assets/' + GREEN_FILE;
const RED_BYTES = 4096;
const GREEN_BYTES = 12288;
const BUDGET_BYTES = 16 * 1024;
const BREAKPOINT = 300;

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const isCoverUrl = (u) => typeof u === 'string' && u.includes('/assets/cover-');
const pad = (n) => String(n).padStart(2, '0');
const stamp = () => {
  const d = new Date();
  return `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}-${pad(d.getHours())}${pad(d.getMinutes())}${pad(d.getSeconds())}`;
};

/* ---------------- 极简测试框架 ---------------- */
const checks = [];
async function check(name, fn) {
  const t0 = Date.now();
  try {
    await fn();
    const ms = Date.now() - t0;
    checks.push({ name, ok: true, ms });
    console.log(`  ✓ ${name}  [${ms}ms]`);
  } catch (err) {
    checks.push({ name, ok: false, error: err && err.stack ? err.stack : String(err) });
    console.log(`  ✗ ${name}`);
    console.log(String(err && err.message ? err.message : err).split('\n').map((l) => '      ' + l).join('\n'));
  }
}
function assert(cond, msg) { if (!cond) throw new Error(msg || '断言失败'); }
function assertNear(actual, expected, tol, msg) {
  if (typeof actual !== 'number' || Math.abs(actual - expected) > tol) {
    throw new Error(`${msg || '数值接近'}：期望≈${expected}（容差${tol}），实际=${actual}`);
  }
}

/* ---------------- 浏览器发现 ---------------- */
function listDirSafe(dir) {
  try { return fs.readdirSync(dir); } catch { return []; }
}
function findBrowser() {
  const env = [
    process.env.CHROME_BIN,
    process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH,
    process.env.PUPPETEER_EXECUTABLE_PATH,
    process.env.BROWSER_PATH
  ].filter(Boolean);
  const home = os.homedir();
  const fixed = [
    ...env,
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Google Chrome Canary.app/Contents/MacOS/Google Chrome Canary',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    '/Applications/Brave Browser.app/Contents/MacOS/Brave Browser',
    path.join(home, 'Applications/Google Chrome.app/Contents/MacOS/Google Chrome'),
    '/usr/bin/google-chrome',
    '/usr/bin/google-chrome-stable',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
    '/opt/google/chrome/chrome'
  ];
  for (const c of fixed) { try { if (c && fs.existsSync(c)) return c; } catch { /* ignore */ } }

  // Playwright 缓存：macOS / Linux
  const pwRoots = [
    process.env.PLAYWRIGHT_BROWSERS_PATH,
    path.join(home, 'Library/Caches/ms-playwright'),
    path.join(home, '.cache/ms-playwright')
  ].filter(Boolean);
  for (const root of pwRoots) {
    for (const entry of listDirSafe(root)) {
      const base = path.join(root, entry);
      const candidates = [
        path.join(base, 'chrome-mac/Chromium.app/Contents/MacOS/Chromium'),
        path.join(base, 'chrome-mac/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing'),
        path.join(base, 'chrome-linux/chrome'),
        path.join(base, 'chrome-linux/headless_shell'),
        path.join(base, 'chrome-headless-shell-mac-' + entry.replace('chromium_headless_shell-', ''), 'chrome-headless-shell'),
        path.join(base, 'chrome-headless-shell-linux-' + entry.replace('chromium_headless_shell-', ''), 'chrome-headless-shell')
      ];
      for (const c of candidates) { try { if (fs.existsSync(c)) return c; } catch { /* ignore */ } }
      // 兜底：递归两层找可执行的 chrome / Chromium
      for (const sub of listDirSafe(base)) {
        for (const deep of [
          path.join(base, sub, 'chrome'),
          path.join(base, sub, 'Chromium'),
          path.join(base, sub, 'chrome-headless-shell'),
          path.join(base, sub, 'Google Chrome for Testing')
        ]) { try { if (fs.existsSync(deep)) return deep; } catch { /* ignore */ } }
      }
    }
  }
  return null;
}

function getFreePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.listen(0, '127.0.0.1', () => {
      const p = srv.address().port;
      srv.close(() => resolve(p));
    });
    srv.on('error', reject);
  });
}

async function waitForDevTools(port, getStderr, timeoutMs = 25000) {
  const t0 = Date.now();
  let lastErr = '';
  while (Date.now() - t0 < timeoutMs) {
    try {
      const r = await fetch(`http://127.0.0.1:${port}/json/version`);
      if (r.ok) return await r.json();
    } catch (e) { lastErr = e && e.message ? e.message : String(e); }
    await sleep(120);
  }
  throw new Error(`Chrome DevTools 端口未就绪（${lastErr}）。浏览器输出尾部：\n${getStderr().slice(-1200)}`);
}

/* ---------------- 极简 CDP 客户端（全局 WebSocket，Node 22+ 内置） ---------------- */
class CdpSession {
  constructor(wsUrl) {
    this.ws = new WebSocket(wsUrl);
    this.nextId = 1;
    this.pending = new Map();
    this.handlers = new Map();
    this.openPromise = new Promise((resolve, reject) => {
      this.ws.addEventListener('open', () => resolve());
      this.ws.addEventListener('error', () => reject(new Error('CDP WebSocket 连接失败')));
    });
  }
  async ready() {
    await this.openPromise;
    this.ws.addEventListener('message', (ev) => this._onMessage(ev));
  }
  _onMessage(ev) {
    let msg;
    try { msg = JSON.parse(ev.data); } catch { return; }
    if (msg.id != null) {
      const p = this.pending.get(msg.id);
      if (!p) return;
      this.pending.delete(msg.id);
      if (msg.error) p.reject(new Error(`CDP ${msg.error.message || 'error'} ${JSON.stringify(msg.error.data || {})}`));
      else p.resolve(msg.result || {});
    } else if (msg.method) {
      const set = this.handlers.get(msg.method);
      if (set) for (const fn of [...set]) { try { fn(msg.params || {}); } catch (e) { console.error('CDP handler:', e); } }
    }
  }
  send(method, params = {}) {
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }
  on(method, fn) {
    if (!this.handlers.has(method)) this.handlers.set(method, new Set());
    this.handlers.get(method).add(fn);
    return () => this.handlers.get(method) && this.handlers.get(method).delete(fn);
  }
  close() { try { this.ws.close(); } catch { /* ignore */ } }
}

const SAMPLER_SOURCE = `(() => {
  if (window.__sampler) return;
  window.__sampler = { frames: [], shifts: [] };
  const tick = () => {
    try {
      const t = document.getElementById('articleTitle');
      const im = document.getElementById('coverImg');
      if (t) {
        const r = t.getBoundingClientRect();
        window.__sampler.frames.push({
          top: Math.round(r.top * 1000) / 1000,
          complete: !!(im && im.complete),
          nw: im ? im.naturalWidth : 0
        });
      }
    } catch (e) {}
    requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
  try {
    const po = new PerformanceObserver((list) => {
      for (const e of list.getEntries()) window.__sampler.shifts.push({ value: e.value, hadRecentInput: e.hadRecentInput });
    });
    po.observe({ type: 'layout-shift', buffered: true });
  } catch (e) {}
})();`;

const COLD_METRIC_EXPR = `(() => {
  const f = ((window.__sampler && window.__sampler.frames) || []).filter((x) => x.top != null);
  if (!f.length) return { error: 'no-samples' };
  const tops = f.map((x) => x.top);
  const med = (a) => { if (!a.length) return null; const s = [...a].sort((x, y) => x - y); return s[Math.floor(s.length / 2)]; };
  const pre = f.filter((x) => !x.complete || x.nw === 0).map((x) => x.top);
  const post = f.filter((x) => x.complete && x.nw > 0).map((x) => x.top);
  const preMed = med(pre), postMed = med(post);
  const nonInputShift = ((window.__sampler && window.__sampler.shifts) || [])
    .filter((s) => !s.hadRecentInput)
    .reduce((a, s) => a + s.value, 0);
  return {
    frameCount: f.length,
    spread: Math.max.apply(null, tops) - Math.min.apply(null, tops),
    preMedian: preMed, postMedian: postMed,
    decodeDelta: (preMed != null && postMed != null) ? Math.abs(preMed - postMed) : null,
    coldLayoutShiftSum: Math.round(nonInputShift * 10000) / 10000
  };
})()`;

function createNetworkTracker(cdp) {
  const coverRequests = [];
  const coverResponses = [];
  cdp.on('Network.requestWillBeSent', (p) => {
    if (isCoverUrl(p.request && p.request.url)) {
      coverRequests.push({ url: p.request.url, requestId: p.requestId, type: p.type });
    }
  });
  cdp.on('Network.responseReceived', (p) => {
    if (isCoverUrl(p.response && p.response.url)) {
      coverResponses.push({
        requestId: p.requestId,
        url: p.response.url,
        status: p.response.status,
        mimeType: p.response.mimeType,
        headers: p.response.headers || {},
        fromCache: !!(p.response.fromDiskCache || p.response.fromPrefetchCache)
      });
    }
  });
  cdp.on('Network.loadingFailed', (p) => {
    if (coverRequests.some((r) => r.requestId === p.requestId)) {
      coverResponses.push({ requestId: p.requestId, url: coverRequests.find((r) => r.requestId === p.requestId).url, failed: true, error: p.errorText });
    }
  });
  return {
    coverRequests,
    coverResponses,
    async bodies() {
      const out = [];
      for (const r of coverResponses) {
        if (r.failed) { out.push({ url: r.url, status: 0, bytes: null, mimeType: '', failed: true }); continue; }
        let bytes = null;
        try {
          const rb = await cdp.send('Network.getResponseBody', { requestId: r.requestId });
          bytes = rb.base64Encoded ? Buffer.from(rb.body, 'base64').length : Buffer.byteLength(rb.body || '', 'utf8');
        } catch {
          const cl = Number(r.headers['content-length'] ?? r.headers['Content-Length']);
          if (Number.isFinite(cl)) bytes = cl;
        }
        out.push({ url: r.url, status: r.status, bytes, mimeType: r.mimeType, fromCache: r.fromCache });
      }
      return out;
    }
  };
}

async function launchContext(baseUrl, prefix) {
  const browserBin = findBrowser();
  if (!browserBin) {
    const e = new Error('NO_BROWSER');
    e.code = 'NO_BROWSER';
    throw e;
  }
  const cdpPort = await getFreePort();
  const userDir = fs.mkdtempSync(path.join(os.tmpdir(), 'cover-verify-'));
  const isHeadlessShell = /headless[_-]shell/i.test(browserBin);
  const args = [
    `--remote-debugging-port=${cdpPort}`,
    `--user-data-dir=${userDir}`,
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--force-device-scale-factor=1',
    '--window-size=1280,900',
    'about:blank'
  ];
  if (!isHeadlessShell) args.splice(2, 0, '--headless=new');

  const child = spawn(browserBin, args, { stdio: ['ignore', 'pipe', 'pipe'] });
  let stderr = '';
  child.stderr.on('data', (d) => { stderr += d.toString(); if (stderr.length > 12000) stderr = stderr.slice(-12000); });
  child.on('exit', (code) => { if (code !== 0 && code !== null) stderr += `\n[browser exited code=${code}]`; });

  let cdp = null;
  const logs = { errors: [], exceptions: [] };
  try {
    await waitForDevTools(cdpPort, () => stderr);
    const list = await (await fetch(`http://127.0.0.1:${cdpPort}/json/list`)).json();
    const pageTarget = list.find((t) => t.type === 'page' && t.webSocketDebuggerUrl) || list[0];
    if (!pageTarget || !pageTarget.webSocketDebuggerUrl) throw new Error('浏览器中没有可用的 page 目标');

    cdp = new CdpSession(pageTarget.webSocketDebuggerUrl);
    await cdp.ready();
    await cdp.send('Page.enable');
    await cdp.send('Runtime.enable');
    await cdp.send('Network.enable');
    await cdp.send('Emulation.setDeviceMetricsOverride', { width: 1280, height: 900, deviceScaleFactor: 1, mobile: false });

    const net = createNetworkTracker(cdp);
    cdp.on('Runtime.consoleAPICalled', (p) => {
      if (p.type === 'error') {
        logs.errors.push(p.args.map((a) => a.value !== undefined ? String(a.value) : (a.description || JSON.stringify(a.preview || {}))).join(' '));
      }
    });
    cdp.on('Runtime.exceptionThrown', (p) => {
      logs.exceptions.push(p.exceptionDetails?.exception?.description || p.exceptionDetails?.text || 'uncaught exception');
    });
    await cdp.send('Page.addScriptToEvaluateOnNewDocument', { source: SAMPLER_SOURCE });

    const evalJs = async (expression) => {
      const r = await cdp.send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true, userGesture: true });
      if (r.exceptionDetails) {
        throw new Error('页面脚本异常: ' + (r.exceptionDetails.exception?.description || r.exceptionDetails.text));
      }
      return r.result ? r.result.value : undefined;
    };
    const waitFor = async (expression, { timeout = 12000, label = expression.slice(0, 60) } = {}) => {
      const t0 = Date.now();
      let last;
      while (Date.now() - t0 < timeout) {
        try { last = await evalJs(expression); if (last) return last; } catch (e) { last = e.message; }
        await sleep(60);
      }
      throw new Error(`等待页面条件超时（${label}） last=${String(last).slice(0, 200)}`);
    };
    const rectOf = async (selector) => evalJs(`(() => {
      const el = document.querySelector(${JSON.stringify(selector)});
      if (!el) return null;
      const r = el.getBoundingClientRect();
      return { x: r.x, y: r.y, width: r.width, height: r.height };
    })()`);
    const clickSelector = async (selector) => {
      const r = await rectOf(selector);
      assert(r && r.width > 0 && r.height > 0, `点击目标不可见: ${selector}`);
      const x = r.x + r.width / 2, y = r.y + r.height / 2;
      await cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y });
      await cdp.send('Input.dispatchMouseEvent', { type: 'mousePressed', x, y, button: 'left', buttons: 1, clickCount: 1 });
      await cdp.send('Input.dispatchMouseEvent', { type: 'mouseReleased', x, y, button: 'left', buttons: 0, clickCount: 1 });
      await sleep(80);
    };
    const dragSelectorBy = async (selector, dx) => {
      const r = await rectOf(selector);
      assert(r && r.width > 0, `拖拽目标不可见: ${selector}`);
      const x0 = r.x + r.width / 2, y = r.y + r.height / 2;
      await cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: x0, y });
      await cdp.send('Input.dispatchMouseEvent', { type: 'mousePressed', x: x0, y, button: 'left', buttons: 1, clickCount: 1 });
      const steps = 12;
      for (let i = 1; i <= steps; i++) {
        await cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: x0 + (dx * i) / steps, y, buttons: 1 });
        await sleep(12);
      }
      await cdp.send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: x0 + dx, y, button: 'left', buttons: 0, clickCount: 1 });
      await sleep(120);
    };
    const keyPress = async (key, code, vkc) => {
      await cdp.send('Input.dispatchKeyEvent', { type: 'rawKeyDown', key, code, windowsVirtualKeyCode: vkc, nativeVirtualKeyCode: vkc });
      await cdp.send('Input.dispatchKeyEvent', { type: 'keyUp', key, code, windowsVirtualKeyCode: vkc, nativeVirtualKeyCode: vkc });
      await sleep(80);
    };
    const sampleCover = () => evalJs(`(async () => {
      const img = document.getElementById('coverImg');
      if (!img || !img.complete || !img.naturalWidth) return { ok: false };
      try { await img.decode(); } catch (e) {}
      const c = document.createElement('canvas');
      c.width = img.naturalWidth; c.height = img.naturalHeight;
      const ctx = c.getContext('2d');
      ctx.drawImage(img, 0, 0);
      const data = ctx.getImageData(0, 0, c.width, c.height).data;
      let r = 0, g = 0, b = 0, n = 0;
      for (let i = 0; i < data.length; i += 4) { r += data[i]; g += data[i + 1]; b += data[i + 2]; n++; }
      const px = (x, y) => { const i = (y * c.width + x) * 4; return [data[i], data[i + 1], data[i + 2]]; };
      const rr = img.getBoundingClientRect();
      return {
        ok: true,
        natural: [img.naturalWidth, img.naturalHeight],
        avg: [Math.round(r / n), Math.round(g / n), Math.round(b / n)],
        center: px(Math.floor(c.width / 2), Math.floor(c.height / 2)),
        rect: { width: rr.width, height: rr.height },
        src: img.getAttribute('src'),
        alt: img.alt
      };
    })()`);
    const clipToFile = async (selector, file) => {
      const r = await rectOf(selector);
      if (!r) return null;
      const shot = await cdp.send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: true, clip: { x: r.x, y: r.y, width: r.width, height: r.height, scale: 1 } });
      fs.writeFileSync(file, Buffer.from(shot.data, 'base64'));
      return file;
    };
    const navigate = async (url) => {
      const loaded = new Promise((resolve) => {
        const off = cdp.on('Page.loadEventFired', () => { off(); resolve(); });
        setTimeout(() => { off(); resolve(); }, 20000);
      });
      await cdp.send('Page.navigate', { url });
      await loaded;
    };

    const ctx = {
      baseUrl, prefix, cdp, net, logs, evalJs, waitFor, sleep,
      clickSelector, dragSelectorBy, keyPress, sampleCover, clipToFile, navigate,
      artifact: (name) => path.join(ARTIFACT_DIR, `${prefix}-${name}.png`)
    };
    return {
      ctx,
      async close() {
        try { cdp.close(); } catch { /* ignore */ }
        try { child.kill('SIGTERM'); } catch { /* ignore */ }
        await sleep(250);
        try { child.kill('SIGKILL'); } catch { /* ignore */ }
        try { fs.rmSync(userDir, { recursive: true, force: true }); } catch { /* ignore */ }
      }
    };
  } catch (e) {
    try { cdp && cdp.close(); } catch { /* ignore */ }
    try { child.kill('SIGKILL'); } catch { /* ignore */ }
    try { fs.rmSync(userDir, { recursive: true, force: true }); } catch { /* ignore */ }
    if (e && e.code === 'NO_BROWSER') throw e;
    throw new Error(`浏览器上下文启动失败: ${e.message}\n${stderr.slice(-800)}`);
  }
}

/* ---------------- 可复用断言段 ---------------- */
async function assertColdNarrow(ctx, width, shotName) {
  await ctx.waitFor(`document.getElementById('coverImg').complete && document.getElementById('coverImg').naturalWidth === 20`, { label: '红签解码' });
  await ctx.sleep(280);
  const state = await ctx.evalJs('window.readingWindow.getState()');
  assert(state.variant === 'narrow', `冷开应为 narrow，实际 ${state.variant}`);
  assertNear(state.containerWidth, width, 0.6, '容器宽度');
  assert(state.src.includes(RED_FILE), `默认 src 应为红签，实际 ${state.src}`);

  const sample = await ctx.sampleCover();
  assert(sample.ok, '红签像素采样失败（图片未解码或画布被污染）');
  assert(sample.natural[0] === 20 && sample.natural[1] === 32, `红签固有尺寸应为 20×32，实际 ${sample.natural.join('×')}`);
  assertNear(sample.rect.width, width, 1.2, '红签渲染宽度=栏宽');
  assertNear(sample.rect.height, (width * 32) / 20, 1.6, '红签渲染高度=宽度×32/20');
  assert(sample.avg[0] > 130 && sample.avg[0] > sample.avg[1] * 1.7 && sample.avg[0] > sample.avg[2] * 1.7,
    `红签主色应为红色，平均 RGB=${sample.avg.join(',')}`);

  const cls = await ctx.evalJs(COLD_METRIC_EXPR);
  assert(!cls.error, 'CLS 采样无帧: ' + cls.error);
  assert(cls.frameCount >= 2, `rAF 采样帧数过少: ${cls.frameCount}`);
  assert(cls.spread <= 1, `封面解码前后标题纵向 spread=${cls.spread}px（要求≤1）`);
  if (cls.decodeDelta != null) assert(cls.decodeDelta <= 1, `解码前后标题中位位置差=${cls.decodeDelta}px（要求≤1）`);
  assert(cls.coldLayoutShiftSum <= 0.01, `冷开 LayoutShift 总和=${cls.coldLayoutShiftSum}（要求≤0.01）`);

  const bodies = await ctx.net.bodies();
  const cover200 = bodies.filter((b) => b.status === 200);
  assert(cover200.length === 1, `冷开应只有 1 个 200 封面响应，实际 ${cover200.length}: ${JSON.stringify(bodies)}`);
  assert(cover200[0].url.includes(RED_PART), `冷开唯一封面请求必须是红签，实际 ${cover200[0].url}`);
  assert(cover200[0].bytes === RED_BYTES, `红签正文应为 ${RED_BYTES} B，实际 ${cover200[0].bytes}`);
  assert((cover200[0].mimeType || '').includes('svg'), `红签 MIME 应为 image/svg+xml，实际 ${cover200[0].mimeType}`);
  assert(ctx.net.coverRequests.length === 1 && ctx.net.coverRequests[0].url.includes(RED_PART),
    `冷开网络瀑布封面请求应仅红签一条，实际 ${ctx.net.coverRequests.map((r) => r.url.split('/').pop()).join(',')}`);

  const meter = await ctx.evalJs(`document.getElementById('budgetText').textContent`);
  assert(meter.includes('4096'), `预算表应显示 4096 B，实际 "${meter}"`);

  await ctx.clipToFile('#readingWindow', ctx.artifact(shotName));
  return { state, sample, cls, coldBodies: bodies };
}

async function assertExpandWide(ctx, width, shotName) {
  await ctx.clickSelector(`.width-btn[data-width="${width}"]`);
  await ctx.waitFor(`window.readingWindow.getState().variant === 'wide' && document.getElementById('coverImg').naturalWidth === 80`, { label: `扩张到 ${width} 切绿签` });
  await ctx.sleep(220);
  const state = await ctx.evalJs('window.readingWindow.getState()');
  assert(state.variant === 'wide', `宽度 ${width} 应切换 wide，实际 ${state.variant}（容器 ${state.containerWidth}）`);
  assertNear(state.containerWidth, width, 0.8, '扩张后容器宽度');
  assert(state.src.includes(GREEN_FILE), `宽栏 src 应为绿签，实际 ${state.src}`);

  const sample = await ctx.sampleCover();
  assert(sample.ok, '绿签像素采样失败');
  assert(sample.natural[0] === 80 && sample.natural[1] === 20, `绿签固有尺寸应为 80×20，实际 ${sample.natural.join('×')}`);
  assertNear(sample.rect.width, width, 1.2, '绿签渲染宽度=新栏宽');
  assertNear(sample.rect.height, (width * 20) / 80, 1.6, `绿签渲染高度=宽度×20/80（${width * 0.25}）`);
  assert(sample.avg[1] > 110 && sample.avg[1] > sample.avg[0] * 1.5 && sample.avg[1] > sample.avg[2] * 1.12,
    `绿签主色应为绿色，平均 RGB=${sample.avg.join(',')}`);

  const badge = await ctx.evalJs(`document.getElementById('variantBadge').textContent`);
  assert(badge.includes('绿签') && badge.includes('80×20'), `徽标应显示绿签 80×20，实际 "${badge}"`);
  const title = await ctx.evalJs(`document.getElementById('articleTitle').textContent`);
  assert(title.includes('红色题签'), '标题文案应保留题签语义');

  const greenReqs = ctx.net.coverRequests.filter((r) => r.url.includes(GREEN_PART));
  assert(greenReqs.length >= 1, '扩张后网络瀑布应出现绿签请求');
  const firstCover = ctx.net.coverRequests[0];
  assert(firstCover.url.includes(RED_PART), `瀑布第一条封面必须是冷开红签（不得先横后竖），实际 ${firstCover.url}`);

  await ctx.clipToFile('#readingWindow', ctx.artifact(shotName));
  return { state, sample };
}

async function assertFoldBack(ctx, width, shotName) {
  await ctx.clickSelector('#foldBack');
  await ctx.waitFor(`window.readingWindow.getState().variant === 'narrow' && document.getElementById('coverImg').naturalWidth === 20`, { label: '折回红签' });
  await ctx.sleep(220);
  const state = await ctx.evalJs('window.readingWindow.getState()');
  assert(state.variant === 'narrow', `折回后应为 narrow，实际 ${state.variant}`);
  assertNear(state.containerWidth, width, 0.8, '折回后栏宽');
  assert(state.src.includes(RED_FILE), `折回后 src 应恢复红签，实际 ${state.src}`);
  const sample = await ctx.sampleCover();
  assert(sample.ok && sample.natural[0] === 20 && sample.natural[1] === 32, '折回后红签尺寸错误');
  assert(sample.avg[0] > 130 && sample.avg[0] > sample.avg[1] * 1.7, `折回后红签主色应为红，RGB=${sample.avg.join(',')}`);
  const badge = await ctx.evalJs(`document.getElementById('variantBadge').textContent`);
  assert(badge.includes('红签'), `折回后徽标应恢复红签，实际 "${badge}"`);
  await ctx.clipToFile('#readingWindow', ctx.artifact(shotName));
  return { state, sample };
}

async function assertVisitBudget(ctx, serverWritesSince) {
  const bodies = await ctx.net.bodies();
  const ok200 = bodies.filter((b) => b.status === 200 && typeof b.bytes === 'number');
  const unique = new Map();
  for (const b of ok200) {
    const key = b.url.split('?')[0];
    if (!unique.has(key)) unique.set(key, b.bytes);
  }
  const uniqueTotal = [...unique.values()].reduce((a, b) => a + b, 0);
  assert(uniqueTotal === BUDGET_BYTES,
    `按 URL 去重的封面正文合计应为 ${BUDGET_BYTES} B（4096+12288），实际 ${uniqueTotal} B；明细=${JSON.stringify([...unique.entries()].map(([u, b]) => [path.basename(u), b]))}`);
  assert(unique.has(RED_PART) || [...unique.keys()].some((u) => u.includes(RED_PART)), '缺少红签正文');
  assert(unique.has(GREEN_PART) || [...unique.keys()].some((u) => u.includes(GREEN_PART)), '缺少绿签正文');

  const failed = ctx.net.coverResponses.filter((r) => r.failed);
  assert(failed.length === 0, `存在失败的封面请求: ${JSON.stringify(failed)}`);
  assert(ctx.logs.exceptions.length === 0, `页面异常: ${ctx.logs.exceptions.join(' | ')}`);
  const realConsoleErrors = ctx.logs.errors.filter((m) => !/favicon|DevTools|Autofill/i.test(m));
  assert(realConsoleErrors.length === 0, `console.error: ${realConsoleErrors.join(' | ')}`);

  // 服务端实际发送字节（仅内置服务模式有统计）
  if (serverWritesSince && serverWritesSince.length !== undefined) {
    const writes = serverWritesSince;
    const cover200 = writes.filter((w) => w.status === 200 && isCoverUrl(w.pathname || ''));
    const serverTotal = cover200.reduce((a, w) => a + w.bytes, 0);
    assert(serverTotal <= BUDGET_BYTES, `服务端封面 200 正文合计 ${serverTotal} B 超过 16 KiB`);
    const red200 = cover200.filter((w) => path.basename(w.pathname).includes(RED_FILE));
    assert(red200.length <= 1, `红签被完整发送 ${red200.length} 次（折回应走缓存/304）`);
  }
  return { bodies, uniqueTotal };
}

/* ---------------- 场景 ---------------- */
async function scenarioSampleFlow(baseUrl, prefix, initialWidth, expandWidth, shots) {
  const launched = await launchContext(baseUrl, prefix);
  const { ctx } = launched;
  const serverIndex = serverStats.coverWrites.length;
  try {
    await ctx.navigate(`${baseUrl}?w=${initialWidth}`);
    const cold = await assertColdNarrow(ctx, initialWidth, shots.cold);
    const wide = await assertExpandWide(ctx, expandWidth, shots.wide);
    const folded = await assertFoldBack(ctx, initialWidth, shots.fold);
    await ctx.sleep(150);
    const serverWrites = serverStats.coverWrites.slice(serverIndex);
    const budget = await assertVisitBudget(ctx, serverWrites);
    return { cold: cold.cls, coldAvg: cold.sample.avg, wideAvg: wide.sample.avg, foldedAvg: folded.sample.avg, budget };
  } finally {
    await launched.close();
  }
}

async function scenarioBoundaryAndDrag(baseUrl, prefix) {
  const launched = await launchContext(baseUrl, prefix);
  const { ctx } = launched;
  const serverIndex = serverStats.coverWrites.length;
  try {
    await ctx.navigate(`${baseUrl}?w=280`);
    await ctx.waitFor(`document.getElementById('coverImg').complete && document.getElementById('coverImg').naturalWidth === 20`);
    await ctx.sleep(200);

    // 299 → 窄（断点左侧边界）
    let w = await ctx.evalJs(`window.readingWindow.setWidth(299)`);
    await ctx.waitFor(`window.readingWindow.getState().variant==='narrow' && document.getElementById('coverImg').naturalWidth===20`);
    let st = await ctx.evalJs('window.readingWindow.getState()');
    assert(st.variant === 'narrow' && Math.abs(st.containerWidth - 299) < 0.6, `299 应为窄栏，实际 ${st.variant}/${st.containerWidth}`);

    // 300 → 宽（断点恰好命中 min-width:300 语义）
    w = await ctx.evalJs(`window.readingWindow.setWidth(${BREAKPOINT})`);
    await ctx.waitFor(`window.readingWindow.getState().variant==='wide' && document.getElementById('coverImg').naturalWidth===80`);
    st = await ctx.evalJs('window.readingWindow.getState()');
    assert(st.variant === 'wide' && Math.abs(st.containerWidth - 300) < 0.6, `300 应为宽栏，实际 ${st.variant}/${st.containerWidth}`);
    let sample = await ctx.sampleCover();
    assertNear(sample.rect.height, 75, 1.6, '300 宽下绿签高度应为 75');
    await ctx.clipToFile('#readingWindow', ctx.artifact('boundary-300-wide'));

    // 301 → 仍宽
    await ctx.evalJs(`window.readingWindow.setWidth(301)`);
    await ctx.sleep(120);
    st = await ctx.evalJs('window.readingWindow.getState()');
    assert(st.variant === 'wide', `301 应为宽栏，实际 ${st.variant}`);

    // 滑块键盘：聚焦 range，从 301 连按两次左箭头 → 299 → 窄
    await ctx.evalJs(`document.getElementById('widthRange').focus()`);
    await ctx.keyPress('ArrowLeft', 'ArrowLeft', 37);
    await ctx.keyPress('ArrowLeft', 'ArrowLeft', 37);
    await ctx.waitFor(`window.readingWindow.getState().variant==='narrow' && document.getElementById('coverImg').naturalWidth===20`, { label: '键盘滑块回到 299 窄栏' });
    const rangeVal = await ctx.evalJs(`document.getElementById('widthRange').value`);
    assert(String(rangeVal) === '299', `滑块键盘值应为 299，实际 ${rangeVal}`);

    // 真实拖拽右缘握柄：+40 → 约 339，越界变宽；再 -80 → 约 259，回到窄
    await ctx.dragSelectorBy('#resizeHandle', 40);
    await ctx.waitFor(`window.readingWindow.getState().variant==='wide'`, { label: '拖拽 +40 越过 300' });
    st = await ctx.evalJs('window.readingWindow.getState()');
    assertNear(st.containerWidth, 339, 2.5, '拖拽 +40 后栏宽≈339');
    assert(st.variant === 'wide', `拖拽扩张后应为 wide，实际 ${st.variant}`);
    await ctx.clipToFile('#readingWindow', ctx.artifact('drag-wide-339'));

    await ctx.dragSelectorBy('#resizeHandle', -80);
    await ctx.waitFor(`window.readingWindow.getState().variant==='narrow'`, { label: '拖拽 -80 折回窄栏' });
    st = await ctx.evalJs('window.readingWindow.getState()');
    assertNear(st.containerWidth, 259, 2.5, '拖拽 -80 后栏宽≈259');
    assert(st.variant === 'narrow', `拖拽收缩后应为 narrow，实际 ${st.variant}`);

    // 预置按钮 + 折回原宽（query 初宽 280）
    await ctx.clickSelector('.width-btn[data-width="240"]');
    await ctx.waitFor(`window.readingWindow.getState().variant==='narrow'`);
    await ctx.clickSelector('.width-btn[data-width="340"]');
    await ctx.waitFor(`window.readingWindow.getState().variant==='wide' && document.getElementById('coverImg').naturalWidth===80`);
    await ctx.clickSelector('#foldBack');
    await ctx.waitFor(`window.readingWindow.getState().variant==='narrow' && document.getElementById('coverImg').naturalWidth===20`);
    st = await ctx.evalJs('window.readingWindow.getState()');
    assertNear(st.containerWidth, 280, 0.8, '折回应恢复 query 初宽 280');

    await ctx.sleep(150);
    const serverWrites = serverStats.coverWrites.slice(serverIndex);
    const budget = await assertVisitBudget(ctx, serverWrites);
    return { budget };
  } finally {
    await launched.close();
  }
}

/* ---------------- 静态（无需浏览器）核验 ---------------- */
async function runStaticChecks() {
  const files = [
    'index.html', 'styles.css', 'app.js', 'serve.mjs', 'serve.py', 'package.json', 'README.md',
    path.join('assets', RED_FILE), path.join('assets', GREEN_FILE),
    path.join('tests', 'verify.mjs'), path.join('tests', 'cover.spec.mjs'),
    'playwright.config.mjs', 'tools/generate-assets.mjs'
  ];
  for (const f of files) {
    await check(`文件存在: ${f}`, () => { assert(fs.existsSync(path.join(ROOT, f)), `缺少 ${f}`); });
  }
  await check(`红签资源恰为 ${RED_BYTES} B（4 KiB）且尺寸 20×32`, () => {
    const p = path.join(ROOT, 'assets', RED_FILE);
    assert(fs.statSync(p).size === RED_BYTES, `红签字节=${fs.statSync(p).size}`);
    const head = fs.readFileSync(p, 'utf8').slice(0, 400);
    assert(/width="20"/.test(head) && /height="32"/.test(head), '红签缺少 20×32 尺寸声明');
    assert(head.includes('#d2201f'), '红签缺少红色主色');
  });
  await check(`绿签资源恰为 ${GREEN_BYTES} B（12 KiB）且尺寸 80×20`, () => {
    const p = path.join(ROOT, 'assets', GREEN_FILE);
    assert(fs.statSync(p).size === GREEN_BYTES, `绿签字节=${fs.statSync(p).size}`);
    const head = fs.readFileSync(p, 'utf8').slice(0, 400);
    assert(/width="80"/.test(head) && /height="20"/.test(head), '绿签缺少 80×20 尺寸声明');
    assert(head.includes('#12a150'), '绿签缺少绿色主色');
  });
  await check('HTML 默认只引用红签，且不含任何绿签/宽图预取', () => {
    const html = fs.readFileSync(path.join(ROOT, 'index.html'), 'utf8');
    assert(html.includes('assets/' + RED_FILE), 'index.html 未以红签作为默认 src');
    assert(!html.includes(GREEN_FILE), 'index.html 中不得直接出现绿签 URL（冷开不得引用宽图）');
    assert(!/rel=["']preload["'][^>]*cover/.test(html), '不得 preload 封面');
    assert(html.includes('id="articleTitle"'), '缺少下方标题 #articleTitle');
  });
  await check('app.js 以容器宽度 300 为断点且默认 narrow', () => {
    const js = fs.readFileSync(path.join(ROOT, 'app.js'), 'utf8');
    assert(/BREAKPOINT_PX\s*=\s*300/.test(js), '断点常量应为 300');
    assert(/getBoundingClientRect\(\)\.width/.test(js), '应基于容器 getBoundingClientRect 宽度判定');
    assert(/ResizeObserver/.test(js), '应使用 ResizeObserver 观察容器');
    assert(js.includes(RED_FILE) && js.includes(GREEN_FILE), '应登记两张资源');
  });
  await check('CSS 为两个取景预留正确比例盒', () => {
    const css = fs.readFileSync(path.join(ROOT, 'styles.css'), 'utf8');
    assert(css.includes('aspect-ratio: 20 / 32'), '缺少 narrow 20/32 比例');
    assert(css.includes('aspect-ratio: 80 / 20'), '缺少 wide 80/20 比例');
  });
}

/* ---------------- 主流程 ---------------- */
const serverStats = { coverWrites: [] };

async function main() {
  fs.mkdirSync(ARTIFACT_DIR, { recursive: true });
  const argBase = (process.argv.slice(2).find((a) => a.startsWith('--base-url=')) || '').split('=')[1] || process.env.BASE_URL || '';
  const baseUrl = argBase ? argBase.replace(/\/+$/, '') + '/' : null;

  console.log('\n=== 报刊阅读窗 · 封面艺术指导核验 ===');
  console.log(`工作区: ${ROOT}`);
  console.log(`时间: ${new Date().toISOString()}`);

  await runStaticChecks();

  let server = null;
  let effectiveBase = baseUrl;
  if (!effectiveBase) {
    server = await startServer({
      port: 0,
      onResponse: (info) => {
        if (isCoverUrl(info.pathname)) serverStats.coverWrites.push(info);
      }
    });
    effectiveBase = server.url;
    console.log(`内置静态服务: ${effectiveBase}（随机端口，仅 127.0.0.1）`);
  } else {
    console.log(`使用外部服务: ${effectiveBase}`);
  }

  if (typeof WebSocket === 'undefined') {
    console.error('\n[环境] 当前 Node 缺少全局 WebSocket（需 Node ≥ 22；本机为 Node ' + process.version + '）。');
    console.error('可改用 Playwright 用例：npm run test:pw（需已安装 @playwright/test 与浏览器）。');
    await finish(2);
    return;
  }

  const browserBin = findBrowser();
  if (!browserBin) {
    console.error('\n[环境] 未找到本机 Chrome/Chromium（含 Playwright 缓存）。');
    console.error('请安装 Google Chrome，或设置 CHROME_BIN 指向可执行文件；也可运行 npm run test:pw。');
    await writeReport(effectiveBase, null);
    await finish(2);
    return;
  }
  console.log(`浏览器: ${browserBin}\n`);

  try {
    await check('样例流程 A：冷开 240 → 扩张 340（绿签）→ 折回 240（红签），全程 ≤16 KiB', () =>
      scenarioSampleFlow(effectiveBase, 'flow240-' + stamp(), 240, 340, { cold: 'a-cold-240', wide: 'a-wide-340', fold: 'a-fold-240' }));

    await check('样例流程 B：冷开 280 → 扩张 380（绿签 380×95）→ 折回 280（红签 280×448）', () =>
      scenarioSampleFlow(effectiveBase, 'flow280-' + stamp(), 280, 380, { cold: 'b-cold-280', wide: 'b-wide-380', fold: 'b-fold-280' }));

    await check('边界与交互：299 窄 / 300 宽 / 301 宽、滑块键盘、握柄拖拽、按钮与折回', () =>
      scenarioBoundaryAndDrag(effectiveBase, 'boundary-' + stamp()));
  } catch (e) {
    console.error('场景调度异常:', e);
  }

  await writeReport(effectiveBase, browserBin);
  await finish(checks.every((c) => c.ok) ? 0 : 1, server);
}

async function writeReport(baseUrl, browserBin) {
  const report = {
    generatedAt: new Date().toISOString(),
    baseUrl,
    browser: browserBin,
    breakpointCssPx: BREAKPOINT,
    budgetBytes: BUDGET_BYTES,
    checks,
    serverCoverWrites: serverStats.coverWrites,
    artifacts: fs.existsSync(ARTIFACT_DIR) ? fs.readdirSync(ARTIFACT_DIR).filter((f) => f.endsWith('.png')) : []
  };
  fs.writeFileSync(path.join(ARTIFACT_DIR, 'verification-report.json'), JSON.stringify(report, null, 2));
  console.log(`\n核验报告: ${path.join(ARTIFACT_DIR, 'verification-report.json')}`);
  const pngs = report.artifacts;
  if (pngs.length) console.log('截图证据: ' + pngs.map((f) => 'tests/artifacts/' + f).join(', '));
}

async function finish(code, server) {
  const passed = checks.filter((c) => c.ok).length;
  const failed = checks.filter((c) => !c.ok).length;
  console.log(`\n=== 结果: ${passed} 通过 / ${failed} 失败 ===`);
  if (server) { try { await server.close(); } catch { /* ignore */ } }
  process.exit(code);
}

main().catch((e) => {
  console.error('核验运行器致命错误:', e);
  process.exit(1);
});

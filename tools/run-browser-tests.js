/**
 * 浏览器自动化核验（零 npm 依赖）：
 *   1) 在进程内启动 tools/serve.js 的静态服务器（随机端口，127.0.0.1）；
 *   2) 找到本机 Chrome/Chromium，以 headless + 独立 user-data-dir 启动，
 *      开启远程调试端口（port=0，从 DevToolsActivePort 读取实际端口）；
 *   3) 用内置的最小 WebSocket 客户端直连 Chrome DevTools Protocol，
 *      打开 browser-tests.html，等待 window.__TEST_REPORT__；
 *   4) 再打开 index.html，调用 window.__mapApp.runAll(...) 做真实入口冒烟；
 *   5) 打印结果、写 test-results/browser-report.json，按成败退出。
 *
 * 可用 CHROME_BIN 指定浏览器路径；SKIP_BROWSER=1 时无浏览器也以 0 退出（仅提示）。
 */

import http from 'node:http';
import net from 'node:net';
import crypto from 'node:crypto';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { startServer } from './serve.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const rootDir = path.resolve(__dirname, '..');
const resultDir = path.join(rootDir, 'test-results');
fs.mkdirSync(resultDir, { recursive: true });

const CHROME_CANDIDATES = [
  process.env.CHROME_BIN,
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
  '/usr/bin/google-chrome',
  '/usr/bin/google-chrome-stable',
  '/usr/bin/chromium',
  '/usr/bin/chromium-browser',
  '/opt/google/chrome/chrome',
  'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
  'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
].filter(Boolean);

function findChrome() {
  return CHROME_CANDIDATES.find((p) => {
    try {
      return fs.existsSync(p) && !fs.statSync(p).isDirectory();
    } catch {
      return false;
    }
  }) || null;
}

function httpJson(url) {
  return new Promise((resolve, reject) => {
    const req = http.get(url, (res) => {
      const chunks = [];
      res.on('data', (c) => chunks.push(c));
      res.on('end', () => {
        try {
          resolve(JSON.parse(Buffer.concat(chunks).toString('utf8')));
        } catch (err) {
          reject(new Error(`解析 JSON 失败 ${url}: ${err.message}`));
        }
      });
    });
    req.on('error', reject);
    req.setTimeout(5000, () => req.destroy(new Error(`HTTP 超时 ${url}`)));
  });
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function waitForFile(file, timeoutMs = 15000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      if (fs.existsSync(file)) return fs.readFileSync(file, 'utf8');
    } catch {
      /* 继续轮询 */
    }
    await sleep(100);
  }
  throw new Error(`等待文件超时：${file}`);
}

/* ---------------- 最小 RFC6455 WebSocket 客户端（仅够 CDP 文本帧） ---------------- */

class MiniWebSocket {
  constructor(socket) {
    this.socket = socket;
    this.buffer = Buffer.alloc(0);
    this.fragment = null;
    this.onMessage = null;
    this.onClose = null;
    socket.on('data', (chunk) => this._feed(chunk));
    socket.on('error', (err) => {
      if (this.onClose) this.onClose(err);
    });
  }

  static connect(url) {
    return new Promise((resolve, reject) => {
      const u = new URL(url);
      const key = crypto.randomBytes(16).toString('base64');
      const socket = net.connect(Number(u.port || 80), u.hostname, () => {
        socket.write(
          `GET ${u.pathname}${u.search} HTTP/1.1\r\n` +
            `Host: ${u.host}\r\n` +
            'Upgrade: websocket\r\n' +
            'Connection: Upgrade\r\n' +
            `Sec-WebSocket-Key: ${key}\r\n` +
            'Sec-WebSocket-Version: 13\r\n\r\n',
        );
      });
      let handshake = '';
      const onData = (chunk) => {
        handshake += chunk.toString('latin1');
        const idx = handshake.indexOf('\r\n\r\n');
        if (idx < 0) return;
        socket.removeListener('data', onData);
        const head = handshake.slice(0, idx);
        if (!/HTTP\/1\.1 101/.test(head)) {
          reject(new Error(`WebSocket 握手失败：${head.split('\r\n')[0]}`));
          return;
        }
        const rest = Buffer.from(handshake.slice(idx + 4), 'latin1');
        const ws = new MiniWebSocket(socket);
        if (rest.length) ws._feed(rest);
        resolve(ws);
      };
      socket.on('data', onData);
      socket.on('error', reject);
      setTimeout(() => reject(new Error('WebSocket 连接超时')), 10000);
    });
  }

  sendText(text) {
    const payload = Buffer.from(text, 'utf8');
    const len = payload.length;
    let header;
    if (len < 126) {
      header = Buffer.alloc(2);
      header[1] = 0x80 | len;
    } else if (len < 65536) {
      header = Buffer.alloc(4);
      header[1] = 0x80 | 126;
      header.writeUInt16BE(len, 2);
    } else {
      header = Buffer.alloc(10);
      header[1] = 0x80 | 127;
      header.writeBigUInt64BE(BigInt(len), 2);
    }
    header[0] = 0x81;
    const mask = crypto.randomBytes(4);
    const masked = Buffer.alloc(len);
    for (let i = 0; i < len; i += 1) masked[i] = payload[i] ^ mask[i % 4];
    this.socket.write(Buffer.concat([header, mask, masked]));
  }

  _feed(chunk) {
    this.buffer = Buffer.concat([this.buffer, chunk]);
    for (;;) {
      const frame = this._parseFrame();
      if (!frame) break;
      this._handleFrame(frame);
    }
  }

  _parseFrame() {
    const b = this.buffer;
    if (b.length < 2) return null;
    const fin = b[0] & 0x80;
    const opcode = b[0] & 0x0f;
    const masked = b[1] & 0x80;
    let len = b[1] & 0x7f;
    let offset = 2;
    if (len === 126) {
      if (b.length < 4) return null;
      len = b.readUInt16BE(2);
      offset = 4;
    } else if (len === 127) {
      if (b.length < 10) return null;
      len = Number(b.readBigUInt64BE(2));
      offset = 10;
    }
    let mask;
    if (masked) {
      if (b.length < offset + 4) return null;
      mask = b.subarray(offset, offset + 4);
      offset += 4;
    }
    if (b.length < offset + len) return null;
    let payload = Buffer.from(b.subarray(offset, offset + len));
    if (masked) {
      for (let i = 0; i < payload.length; i += 1) payload[i] ^= mask[i % 4];
    }
    this.buffer = b.subarray(offset + len);
    return { fin: !!fin, opcode, payload };
  }

  _handleFrame(frame) {
    const { opcode, payload, fin } = frame;
    if (opcode === 0x9) {
      // ping -> pong
      const pong = Buffer.from([0x8a, 0x00]);
      this.socket.write(pong);
      return;
    }
    if (opcode === 0x8) {
      if (this.onClose) this.onClose(new Error('WebSocket 关闭'));
      try { this.socket.end(); } catch { /* noop */ }
      return;
    }
    if (opcode === 0x0 || opcode === 0x1 || opcode === 0x2) {
      if (opcode === 0x1 || opcode === 0x2) this.fragment = payload;
      else this.fragment = Buffer.concat([this.fragment || Buffer.alloc(0), payload]);
      if (fin) {
        const text = (this.fragment || Buffer.alloc(0)).toString('utf8');
        this.fragment = null;
        if (this.onMessage) this.onMessage(text);
      }
    }
  }

  close() {
    try { this.socket.write(Buffer.from([0x88, 0x00])); } catch { /* noop */ }
    this.socket.end();
  }
}

/* ---------------- 极简 CDP 客户端 ---------------- */

class CDPClient {
  constructor(ws) {
    this.ws = ws;
    this.nextId = 0;
    this.pending = new Map();
    this.eventWaiters = [];
    ws.onMessage = (text) => {
      const msg = JSON.parse(text);
      if (msg.id) {
        const p = this.pending.get(msg.id);
        if (!p) return;
        this.pending.delete(msg.id);
        if (msg.error) p.reject(new Error(`CDP ${msg.method || ''} 错误：${JSON.stringify(msg.error)}`));
        else p.resolve(msg.result);
      } else if (msg.method) {
        for (const w of this.eventWaiters.splice(0)) {
          if (w.method === msg.method) w.resolve(msg.params);
        }
      }
    };
    ws.onClose = (err) => {
      for (const p of this.pending.values()) p.reject(err || new Error('CDP 连接关闭'));
      this.pending.clear();
    };
  }

  send(method, params = {}) {
    const id = ++this.nextId;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.sendText(JSON.stringify({ id, method, params }));
    });
  }

  waitForEvent(method, timeoutMs = 15000) {
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.eventWaiters = this.eventWaiters.filter((w) => w !== entry);
        reject(new Error(`等待 CDP 事件超时：${method}`));
      }, timeoutMs);
      const entry = { method, resolve: (params) => { clearTimeout(timer); resolve(params); } };
      this.eventWaiters.push(entry);
    });
  }

  async evaluate(expression) {
    const result = await this.send('Runtime.evaluate', {
      expression,
      awaitPromise: true,
      returnByValue: true,
    });
    if (result.exceptionDetails) {
      const desc = result.exceptionDetails.exception?.description || result.exceptionDetails.text || '未知 JS 异常';
      throw new Error(`页面脚本异常：${desc}`);
    }
    return result.result.value;
  }

  close() {
    this.ws.close();
  }
}

/* ---------------- 主流程 ---------------- */

function printSuite(report) {
  console.log('');
  console.log('================ 浏览器测试结果（Chrome CDP） ================');
  let lastGroup = '';
  for (const r of report.results) {
    if (r.group !== lastGroup) {
      console.log(`\n[${r.group}]`);
      lastGroup = r.group;
    }
    console.log(`  ${r.ok ? 'PASS' : 'FAIL'}  ${r.name}  (${r.ms}ms)`);
    if (!r.ok) console.log(`        ${String(r.error).split('\n').slice(0, 5).join('\n        ')}`);
  }
  console.log('');
  console.log(`浏览器套件合计 ${report.total}：通过 ${report.passed}，失败 ${report.failed}`);
  console.log('==============================================================');
}

async function launchChrome(chromePath, debugPort) {
  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'tile-cdp-'));
  const logStream = fs.createWriteStream(path.join(resultDir, 'chrome-headless.log'), { flags: 'w' });
  const args = [
    `--remote-debugging-port=${debugPort}`,
    '--remote-allow-origins=*',
    // 裸 --headless 在新旧 Chrome 上都可用（新版默认即 new headless）。
    '--headless',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    `--user-data-dir=${userDataDir}`,
    'about:blank',
  ];
  const child = spawn(chromePath, args, { stdio: ['ignore', 'pipe', 'pipe'] });
  child.stdout.pipe(logStream, { end: false });
  child.stderr.pipe(logStream, { end: false });
  child.on('exit', (code) => logStream.write(`[chrome exited code=${code}]\n`));
  return { child, userDataDir, logStream };
}

async function getPageTarget(debugPort) {
  const deadline = Date.now() + 20000;
  let targets;
  while (Date.now() < deadline) {
    try {
      const version = await httpJson(`http://127.0.0.1:${debugPort}/json/version`);
      if (version.webSocketDebuggerUrl) {
        targets = await httpJson(`http://127.0.0.1:${debugPort}/json`);
        const page = targets.find((t) => t.type === 'page' && t.webSocketDebuggerUrl);
        if (page) return page;
      }
    } catch {
      /* Chrome 还在启动 */
    }
    await sleep(200);
  }
  throw new Error('未能从 Chrome DevTools 端点找到 page 目标');
}

async function main() {
  const chromePath = findChrome();
  if (!chromePath) {
    console.error('未找到 Chrome/Chromium。可设置 CHROME_BIN=/path/to/browser 后重试。');
    if (process.env.SKIP_BROWSER === '1') {
      console.log('SKIP_BROWSER=1：跳过浏览器测试，退出码 0。');
      process.exit(0);
    }
    process.exit(2);
  }
  console.log(`[browser-tests] 使用浏览器：${chromePath}`);

  const serverHandle = await startServer({ port: 0 });
  console.log(`[browser-tests] 静态服务器：${serverHandle.url}`);

  // 让 Chrome 自己分配调试端口（port=0），再从 DevToolsActivePort 读取。
  const launch = await launchChrome(chromePath, 0);
  const activePortFile = path.join(launch.userDataDir, 'DevToolsActivePort');

  let chromeProc = launch.child;
  let cdp = null;
  let overallOk = false;
  const outcome = { suite: null, appSmoke: null, assertions: [], ok: false };

  try {
    const portText = await waitForFile(activePortFile, 20000);
    const debugPort = Number(portText.split('\n')[0].trim());
    if (!debugPort) throw new Error(`无法解析 DevToolsActivePort：${portText}`);
    console.log(`[browser-tests] Chrome 调试端口：${debugPort}`);

    const page = await getPageTarget(debugPort);
    const ws = await MiniWebSocket.connect(page.webSocketDebuggerUrl);
    cdp = new CDPClient(ws);
    await cdp.send('Runtime.enable');
    await cdp.send('Page.enable');

    // ---- 1) browser-tests.html（先等 load，确保评估运行在新页面上下文） ----
    const suiteLoad = cdp.waitForEvent('Page.loadEventFired', 15000);
    await cdp.send('Page.navigate', { url: `${serverHandle.url}/browser-tests.html` });
    await suiteLoad;
    const suiteReport = await cdp.evaluate(
      `new Promise((resolve, reject) => {
        const started = Date.now();
        const timer = setInterval(() => {
          if (window.__TEST_REPORT__) { clearInterval(timer); resolve(window.__TEST_REPORT__); }
          else if (Date.now() - started > 60000) { clearInterval(timer); reject(new Error('browser-tests.html 报告超时')); }
        }, 100);
      })`,
    );
    outcome.suite = suiteReport;
    printSuite(suiteReport);

    // ---- 2) index.html 真实入口冒烟（先挂事件等待，再导航，避免竞态） ----
    const loadPromise = cdp.waitForEvent('Page.loadEventFired', 15000);
    await cdp.send('Page.navigate', { url: `${serverHandle.url}/index.html` });
    await loadPromise;
    await sleep(300); // 等待模块脚本与 MapView 初始化
    const smoke = await cdp.evaluate(`Promise.race([(async () => {
      const app = window.__mapApp;
      if (!app) throw new Error('window.__mapApp 未暴露');
      const a = await app.runAll('tiles-32', 'versioned');
      const domA = {
        tiles: document.querySelectorAll('.tile').length,
        bytes: document.getElementById('stat-bytes').textContent,
        budget: document.getElementById('stat-budget').textContent,
        verdict: document.getElementById('verdict-line').textContent,
        header: document.getElementById('global-verdict').textContent,
      };
      const b = await app.runAll('tiles-32', 'coordinate-only');
      const c = await app.runAll('tiles-45-pan', 'versioned');
      const domC = {
        tiles: document.querySelectorAll('.tile').length,
        bytes: document.getElementById('stat-bytes').textContent,
        header: document.getElementById('global-verdict').textContent,
      };
      return { a, b, c, domA, domC };
    })(), new Promise((_, reject) => setTimeout(() => reject(new Error('index.html 冒烟超时（60s）')), 60000))])`);
    outcome.appSmoke = smoke;

    const checks = [
      ['应用冒烟 A：96 步全部成功', smoke.a.ok === true && smoke.a.steps === 96],
      ['应用冒烟 A：逐字节全部正确', smoke.a.allByteExact === true],
      ['应用冒烟 A：取回 2560B 且等于上限', smoke.a.fetchedBytes === 2560 && smoke.a.equalBudget === true && smoke.a.budgetBytes === 2560],
      ['应用冒烟 A：DOM 渲染 32 块、统计显示 2560', smoke.domA.tiles === 32 && smoke.domA.bytes === '2560'],
      ['应用冒烟 A：结论横幅为通过', /✅|核验通过/.test(smoke.domA.verdict) || smoke.domA.header.includes('通过')],
      ['应用冒烟 基线：coordinate-only 复现 3072B', smoke.b.fetchedBytes === 3072],
      ['应用冒烟 B：45 块场景 135 步、3648B 等于上限', smoke.c.ok === true && smoke.c.steps === 135 && smoke.c.fetchedBytes === 3648 && smoke.c.equalBudget === true],
      ['应用冒烟 B：DOM 切换为 45 块、统计 3648', smoke.domC.tiles === 45 && smoke.domC.bytes === '3648'],
      ['浏览器套件：0 失败', suiteReport.failed === 0],
    ];
    outcome.assertions = checks.map(([name, pass]) => ({ name, pass: !!pass }));

    console.log('');
    console.log('================ index.html 真实入口冒烟 ================');
    for (const [name, pass] of checks) console.log(`  ${pass ? 'PASS' : 'FAIL'}  ${name}`);
    console.log('----------------------------------------------------------');
    console.log(`  A(versioned 32): ${JSON.stringify({ ok: smoke.a.ok, bytes: smoke.a.fetchedBytes, budget: smoke.a.budgetBytes, steps: smoke.a.steps })}`);
    console.log(`  A(coordinate-only): bytes=${smoke.b.fetchedBytes} withinBudget=${smoke.b.withinBudget}`);
    console.log(`  B(versioned 45-pan): ${JSON.stringify({ ok: smoke.c.ok, bytes: smoke.c.fetchedBytes, budget: smoke.c.budgetBytes, steps: smoke.c.steps })}`);
    console.log('==========================================================');

    overallOk = suiteReport.ok && checks.every(([, pass]) => pass);
    outcome.ok = overallOk;

    fs.writeFileSync(
      path.join(resultDir, 'browser-report.json'),
      `${JSON.stringify({ ...outcome, generatedAt: new Date().toISOString(), chrome: chromePath }, null, 2)}\n`,
    );
  } catch (err) {
    console.error('[browser-tests] 执行失败：', err);
    fs.writeFileSync(
      path.join(resultDir, 'browser-report.json'),
      `${JSON.stringify({ ...outcome, ok: false, fatalError: String(err && err.stack || err), generatedAt: new Date().toISOString() }, null, 2)}\n`,
    );
  } finally {
    if (cdp) cdp.close();
    try { chromeProc.kill('SIGTERM'); } catch { /* noop */ }
    await sleep(300);
    try { launch.logStream.end(); } catch { /* noop */ }
    try { fs.rmSync(launch.userDataDir, { recursive: true, force: true }); } catch { /* noop */ }
    await serverHandle.close();
  }

  process.exit(overallOk ? 0 : 1);
}

main().catch((err) => {
  console.error('浏览器测试运行器异常：', err);
  process.exit(2);
});

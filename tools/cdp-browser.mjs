/**
 * 零依赖真实浏览器核验驱动：启动本机已安装的 Chrome/Chromium（headless），
 * 通过 Chrome DevTools Protocol（Node 20+ 内置 WebSocket / fetch）完成：
 *  - 导航到本地服务的场景入口（?scenario=...&mode=...）；
 *  - 等待页面状态机与 window.__swatch 报告；
 *  - 读取真实 DOM 卡号与页面报告；
 *  - 收集 Network.responseReceived 中的缩略图/索引页实际响应（CDP 地面真值）。
 *
 * 不依赖 Playwright/Puppeteer，不联网、不下载浏览器。
 */

import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import { fileURLToPath } from 'node:url';
import { SCENARIOS, getScenario } from '../public/js/core.js';

const here = path.dirname(fileURLToPath(import.meta.url));
const workspaceRoot = path.join(here, '..');

export function findChrome() {
  const globs = [];
  if (process.env.CHROME_BIN) globs.push(process.env.CHROME_BIN);
  globs.push(
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Google Chrome Canary.app/Contents/MacOS/Google Chrome Canary',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    '/usr/bin/google-chrome',
    '/usr/bin/google-chrome-stable',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
    path.join(os.homedir(), '.cache/ms-playwright/chromium'),
  );
  for (const candidate of globs) {
    if (!candidate) continue;
    if (fs.existsSync(candidate) && fs.statSync(candidate).isFile()) return candidate;
    // Playwright 缓存目录形如 chromium-1234/chrome-mac/Chromium.app/...
    if (candidate.endsWith('chromium') && fs.existsSync(candidate)) {
      try {
        for (const dir of fs.readdirSync(candidate)) {
          const bin = path.join(
            candidate, dir, 'chrome-mac', 'Chromium.app', 'Contents', 'MacOS', 'Chromium',
          );
          if (fs.existsSync(bin)) return bin;
          const binLinux = path.join(candidate, dir, 'chrome-linux', 'chrome');
          if (fs.existsSync(binLinux)) return binLinux;
        }
      } catch {
        /* ignore */
      }
    }
  }
  return null;
}

function sleep(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

async function waitForFile(file, timeoutMs = 20000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (fs.existsSync(file)) return;
    await sleep(100);
  }
  throw new Error(`等待 DevToolsActivePort 超时: ${file}`);
}

async function fetchJsonRetry(url, timeoutMs = 15000) {
  const deadline = Date.now() + timeoutMs;
  let lastErr;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(url);
      if (res.ok) return await res.json();
      lastErr = new Error(`HTTP ${res.status}`);
    } catch (err) {
      lastErr = err;
    }
    await sleep(120);
  }
  throw lastErr || new Error(`无法连接 ${url}`);
}

class CdpConnection {
  constructor(ws) {
    this.ws = ws;
    this.nextId = 1;
    this.pending = new Map();
    this.eventHandlers = new Set();
    ws.addEventListener('message', (ev) => {
      const raw = typeof ev.data === 'string' ? ev.data : Buffer.from(ev.data).toString('utf8');
      let msg;
      try {
        msg = JSON.parse(raw);
      } catch {
        return;
      }
      if (msg.id != null && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) reject(new Error(`CDP ${msg.method || ''}: ${msg.error.message || JSON.stringify(msg.error)}`));
        else resolve(msg.result);
      } else if (msg.method) {
        for (const handler of this.eventHandlers) {
          try {
            handler(msg);
          } catch {
            /* 事件处理异常不应中断连接 */
          }
        }
      }
    });
  }

  send(method, params = {}, sessionId) {
    const id = this.nextId += 1;
    const payload = sessionId ? { id, method, params, sessionId } : { id, method, params };
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify(payload));
    });
  }

  onEvent(handler) {
    this.eventHandlers.add(handler);
  }

  close() {
    try {
      this.ws.close();
    } catch {
      /* ignore */
    }
  }
}

export class ChromeDriver {
  constructor(proc, conn, profileDir, stderrBuffer) {
    this.proc = proc;
    this.conn = conn;
    this.profileDir = profileDir;
    this.stderrBuffer = stderrBuffer;
    this.sessionId = null;
    this.network = { thumb: [], index: [], failed: [] };
  }

  async newPage() {
    const { targetId } = await this.conn.send('Target.createTarget', { url: 'about:blank' });
    const attached = await this.conn.send('Target.attachToTarget', { targetId, flatten: true });
    this.sessionId = attached.sessionId;
    this.conn.onEvent((msg) => this.handleEvent(msg));
    await this.pageSend('Page.enable');
    await this.pageSend('Runtime.enable');
    await this.pageSend('Network.enable');
    return this.sessionId;
  }

  handleEvent(msg) {
    if (msg.sessionId !== this.sessionId) return;
    if (msg.method === 'Network.responseReceived') {
      const resp = msg.params.response || {};
      const url = resp.url || '';
      const headers = resp.headers || {};
      const rec = {
        url,
        status: resp.status,
        mimeType: resp.mimeType || '',
        contentLength: headers['Content-Length'] ?? headers['content-length'] ?? null,
      };
      if (/\/thumbs\/card-\d+\.svg(?:\?|$)/.test(url)) this.network.thumb.push(rec);
      else if (/\/api\/index(?:\?|$)/.test(url) || /\/data\/index-page-/.test(url)) this.network.index.push(rec);
    } else if (msg.method === 'Network.loadingFailed') {
      this.network.failed.push({
        errorText: msg.params.errorText || '',
        type: msg.params.type || '',
        requestId: msg.params.requestId || '',
      });
    }
  }

  pageSend(method, params = {}) {
    return this.conn.send(method, params, this.sessionId);
  }

  async navigate(url) {
    await this.pageSend('Page.navigate', { url });
  }

  async eval(expression) {
    const result = await this.pageSend('Runtime.evaluate', {
      expression,
      awaitPromise: true,
      returnByValue: true,
    });
    if (result.exceptionDetails) {
      const ed = result.exceptionDetails;
      throw new Error(`页面脚本异常: ${ed.exception?.description || ed.text || JSON.stringify(ed)}`);
    }
    return result.result?.value;
  }

  async waitForExpression(expression, { timeoutMs = 20000, intervalMs = 120 } = {}) {
    const deadline = Date.now() + timeoutMs;
    let last;
    while (Date.now() < deadline) {
      last = await this.eval(expression);
      if (last) return last;
      await sleep(intervalMs);
    }
    throw new Error(`等待页面条件超时: ${expression}\n最后值: ${JSON.stringify(last)}`);
  }

  async snapshot() {
    return this.eval(`(() => {
      const rep = window.__swatch ? window.__swatch.getReport() : null;
      return {
        phase: document.body.dataset.phase || null,
        mode: document.body.dataset.mode || null,
        cards: [...document.querySelectorAll('#result-window [data-card-no]')].map((el) => Number(el.dataset.cardNo)),
        cardRoles: [...document.querySelectorAll('#result-window .card')].map((el) => el.dataset.role),
        endHidden: document.querySelector('#end-panel') ? document.querySelector('#end-panel').hidden : null,
        endTitle: document.querySelector('#end-title')?.textContent || '',
        endMessage: document.querySelector('#end-message')?.textContent || '',
        eagerRows: document.querySelectorAll('#eager-list [data-card-no]').length,
        verdict: document.querySelector('#verify-verdict')?.textContent || '',
        verdictClass: document.querySelector('#verify-verdict')?.className || '',
        report: rep,
      };
    })()`);
  }

  async close() {
    this.conn.close();
    try {
      this.proc.kill('SIGTERM');
    } catch {
      /* ignore */
    }
    await sleep(400);
    if (!this.proc.killed) {
      try {
        this.proc.kill('SIGKILL');
      } catch {
        /* ignore */
      }
    }
    await sleep(150);
    try {
      fs.rmSync(this.profileDir, { recursive: true, force: true });
    } catch {
      /* 临时配置目录清理失败不影响核验 */
    }
  }
}

export async function launchChrome(chromeBin, options = {}) {
  if (typeof globalThis.WebSocket !== 'function') {
    throw new Error('当前 Node 缺少全局 WebSocket（需要 Node 20+，推荐 Node 22/24）');
  }
  const profileDir = options.profileDir || path.join(workspaceRoot, '.tmp', `chrome-profile-${process.pid}-${Date.now()}`);
  fs.mkdirSync(profileDir, { recursive: true });
  const args = [
    '--headless=new',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-background-networking',
    '--disable-sync',
    '--disable-extensions',
    '--disable-component-update',
    '--remote-debugging-port=0',
    `--user-data-dir=${profileDir}`,
    'about:blank',
  ];
  if (process.platform === 'linux') args.push('--no-sandbox', '--disable-dev-shm-usage');

  const proc = spawn(chromeBin, args, { stdio: ['ignore', 'pipe', 'pipe'] });
  let stderr = '';
  let spawnError = null;
  proc.stderr.on('data', (chunk) => {
    stderr += chunk.toString('utf8');
    if (stderr.length > 20000) stderr = stderr.slice(-20000);
  });
  proc.stdout.on('data', () => {});
  proc.on('error', (err) => {
    spawnError = err;
  });

  const portFile = path.join(profileDir, 'DevToolsActivePort');
  try {
    await waitForFile(portFile, 25000);
  } catch (err) {
    try { proc.kill('SIGKILL'); } catch { /* ignore */ }
    throw new Error(`Chrome 调试端口文件未出现：${err.message}\nChrome stderr 尾部：${stderr.slice(-800)}`);
  }
  if (spawnError) throw new Error(`无法启动 Chrome: ${spawnError.message}`);
  const debugPort = Number(fs.readFileSync(portFile, 'utf8').split(/\r?\n/)[0]);
  const version = await fetchJsonRetry(`http://127.0.0.1:${debugPort}/json/version`);
  const conn = new CdpConnection(new WebSocket(version.webSocketDebuggerUrl));
  await new Promise((resolve, reject) => {
    conn.ws.addEventListener('open', resolve, { once: true });
    conn.ws.addEventListener('error', () => reject(new Error('CDP WebSocket 连接失败')), { once: true });
  });
  const driver = new ChromeDriver(proc, conn, profileDir, stderr);
  await driver.newPage();
  return driver;
}

/** 运行单个场景（默认正确模式），等待页面报告与相位稳定后返回快照与 CDP 网络记录。 */
export async function runScenario(driver, baseUrl, scenarioId, mode = 'correct') {
  const sc = getScenario(scenarioId);
  if (!sc) throw new Error(`未知场景: ${scenarioId}`);
  driver.network.thumb.length = 0;
  driver.network.index.length = 0;
  driver.network.failed.length = 0;

  const wantPhase = sc.expect.status === 'empty' ? 'ended' : 'ready';
  const url = `${baseUrl}/?scenario=${encodeURIComponent(scenarioId)}&mode=${encodeURIComponent(mode)}`;
  await driver.navigate(url);

  await driver.waitForExpression(
    `(() => {
      const r = window.__swatch && window.__swatch.getReport();
      return !!r && r.scenarioId === ${JSON.stringify(scenarioId)} && r.mode === ${JSON.stringify(mode)} && r.phase === ${JSON.stringify(wantPhase)};
    })()`,
    { timeoutMs: 25000 },
  );
  // 等待图片资源计时落账（报告已在图片 settle 后生成，这里再给事件循环一点时间）。
  await sleep(120);
  const snapshot = await driver.snapshot();
  return {
    scenario: sc,
    mode,
    snapshot,
    cdp: {
      thumbResponses: [...driver.network.thumb],
      indexResponses: [...driver.network.index],
      failed: [...driver.network.failed],
    },
  };
}

/** 跑完整矩阵：全部正确模式场景 + 公开样例的对照模式。 */
export async function runMatrix(driver, baseUrl, { includeBuggy = true } = {}) {
  const results = [];
  for (const sc of SCENARIOS) {
    results.push(await runScenario(driver, baseUrl, sc.id, 'correct'));
  }
  let buggy = null;
  if (includeBuggy) {
    buggy = await runScenario(driver, baseUrl, 'sample', 'buggy');
  }
  return { results, buggy };
}

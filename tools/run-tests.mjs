// 零依赖无头核验器：启动本机 Chrome（CDP），打开测试运行器并收集结果。
// 不安装任何 npm 包；仅连接本机 localhost。
import { spawn } from 'node:child_process';
import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { startServer } from './serve.mjs';

const CHROME_CANDIDATES = [
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
  '/Applications/Brave Browser.app/Contents/MacOS/Brave Browser',
  process.env.CHROME_BIN
].filter(Boolean);

const VIEWPORTS = {
  wide: { width: 900, height: 720, suite: 'wide' },
  narrow: { width: 360, height: 640, suite: 'narrow' }
};

function sleep(ms) { return new Promise((r) => setTimeout(r, ms)); }

async function findChrome() {
  const { existsSync } = await import('node:fs');
  const found = CHROME_CANDIDATES.find((p) => existsSync(p));
  if (!found) throw new Error('未找到 Chrome/Chromium 可执行文件，可设置 CHROME_BIN 环境变量指定。');
  return found;
}

class CdpClient {
  constructor(wsUrl) {
    this.ws = new WebSocket(wsUrl);
    this.id = 0;
    this.pending = new Map();
    this.consoleLogs = [];
    this.pageLogs = [];
    this.ready = new Promise((resolve, reject) => {
      this.ws.addEventListener('open', () => resolve());
      this.ws.addEventListener('error', reject);
    });
    this.ws.addEventListener('message', (event) => {
      const msg = JSON.parse(event.data);
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) reject(new Error(JSON.stringify(msg.error)));
        else resolve(msg.result);
      } else if (msg.method === 'Runtime.consoleAPICalled') {
        const text = (msg.params.args || []).map((a) => a.value ?? a.description ?? '').join(' ');
        this.consoleLogs.push(`[${msg.params.type}] ${text}`);
      } else if (msg.method === 'Log.entryAdded') {
        this.pageLogs.push(msg.params.entry.text);
      }
    });
  }

  async send(method, params = {}) {
    await this.ready;
    const id = ++this.id;
    const payload = { id, method, params };
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify(payload));
    });
  }

  close() { this.ws.close(); }
}

async function getWsUrl(port) {
  for (let i = 0; i < 60; i += 1) {
    try {
      const res = await fetch(`http://127.0.0.1:${port}/json/version`);
      if (res.ok) {
        const data = await res.json();
        return data.webSocketDebuggerUrl;
      }
    } catch { /* 尚未就绪 */ }
    await sleep(200);
  }
  throw new Error('Chrome 远程调试端口未就绪');
}

async function runInBrowser({ baseUrl, suite, viewport, chromeBin, profileDir }) {
  const port = 9222 + Math.floor(Math.random() * 400);
  const args = [
    '--headless=new',
    `--remote-debugging-port=${port}`,
    `--user-data-dir=${profileDir}`,
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--disable-sync',
    `--window-size=${viewport.width},${viewport.height}`,
    'about:blank'
  ];
  const proc = spawn(chromeBin, args, { stdio: ['ignore', 'pipe', 'pipe'] });
  let stderr = '';
  proc.stderr.on('data', (d) => { stderr += d.toString(); });

  try {
    const wsUrl = await getWsUrl(port);
    const cdp = new CdpClient(wsUrl);
    await cdp.ready;
    await cdp.send('Page.enable');
    await cdp.send('Runtime.enable');
    await cdp.send('Log.enable');
    await cdp.send('Emulation.setDeviceMetricsOverride', {
      width: viewport.width,
      height: viewport.height,
      deviceScaleFactor: 1,
      mobile: false
    });

    const target = `${baseUrl}/tests/runner.html?suite=${suite}`;
    await cdp.send('Page.navigate', { url: target });

    // 等待 tests:done（轮询，最长 30s）
    let outcome = null;
    for (let i = 0; i < 150; i += 1) {
      await sleep(200);
      const { result } = await cdp.send('Runtime.evaluate', {
        expression: 'window.__testResults || null',
        returnByValue: true
      });
      if (result && result.value && result.value.done) {
        outcome = result.value;
        break;
      }
    }
    if (!outcome) {
      const { result } = await cdp.send('Runtime.evaluate', {
        expression: 'document.body ? document.body.innerText : ""',
        returnByValue: true
      });
      throw new Error(`测试未在限定时间内完成。页面文本：\n${result?.value || '(空)'}\nChrome 日志：\n${stderr.slice(-800)}`);
    }
    return { outcome, consoleLogs: cdp.consoleLogs, pageLogs: cdp.pageLogs };
  } finally {
    proc.kill('SIGTERM');
    await sleep(150);
  }
}

async function main() {
  const only = process.argv[2]; // 'wide' | 'narrow' | 缺省全部
  const chromeBin = await findChrome();
  const { url: baseUrl, close } = await startServer();
  const profileRoot = await mkdtemp(join(tmpdir(), 'screening-chrome-'));
  console.log(`静态服务: ${baseUrl}`);
  console.log(`Chrome: ${chromeBin}`);

  const names = only ? [only] : Object.keys(VIEWPORTS);
  let anyFailed = false;

  try {
    for (const name of names) {
      const cfg = VIEWPORTS[name];
      if (!cfg) throw new Error(`未知套件: ${name}`);
      const profileDir = join(profileRoot, name);
      console.log(`\n=== 视口 ${cfg.width}x${cfg.height} · 套件 ${cfg.suite} ===`);
      const { outcome, consoleLogs, pageLogs } = await runInBrowser({
        baseUrl, suite: cfg.suite, viewport: cfg, chromeBin, profileDir
      });
      for (const r of outcome.results) {
        const mark = r.status === 'pass' ? 'PASS' : 'FAIL';
        console.log(`  [${mark}] ${r.name} (${r.durationMs}ms)${r.error ? ` — ${r.error}` : ''}`);
      }
      const browserErrors = pageLogs.filter((l) => /error/i.test(l));
      if (browserErrors.length) {
        console.log('  浏览器日志:');
        for (const l of browserErrors) console.log(`    - ${l}`);
      }
      if (consoleLogs.length) {
        console.log('  控制台输出:');
        for (const l of consoleLogs) console.log(`    ${l}`);
      }
      console.log(`  小计: ${outcome.passed}/${outcome.total} 通过，失败 ${outcome.failed}`);
      if (outcome.failed > 0) anyFailed = true;
    }
  } finally {
    // Chrome 刚退出时 profile 文件可能仍被系统占用，重试几次再放弃
    for (let attempt = 0; attempt < 5; attempt += 1) {
      try {
        await rm(profileRoot, { recursive: true, force: true });
        break;
      } catch {
        await sleep(300);
      }
    }
    await close();
  }

  console.log(anyFailed ? '\n核验结果：存在失败用例。' : '\n核验结果：全部通过。');
  process.exit(anyFailed ? 1 : 0);
}

main().catch((err) => {
  console.error('核验器异常：', err.message);
  process.exit(2);
});

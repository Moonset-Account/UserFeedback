#!/usr/bin/env node
/*
 * 无头核验脚本（零外部依赖，仅使用 Node 内置模块 + 本机 Chrome）：
 *   1. 启动/复用 127.0.0.1 本地静态服务；
 *   2. 以 headless 模式打开 tests/harness.html；
 *   3. 通过 Chrome DevTools Protocol 轮询 window.__harnessResults；
 *   4. 全部通过退出码 0，否则 1。
 * 全程只访问 localhost，不联网安装任何内容。
 */
const { spawn, spawnSync } = require('node:child_process');
const http = require('node:http');
const fs = require('node:fs');
const net = require('node:net');
const path = require('node:path');
const crypto = require('node:crypto');

const ROOT = path.resolve(__dirname, '..');
const PORT = Number(process.env.PORT || 8123);
const BASE = `http://127.0.0.1:${PORT}`;
const CHROME_CANDIDATES = [
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  'google-chrome',
  'chromium',
  'chromium-browser',
];

function waitForServer(port, timeoutMs = 5000) {
  const deadline = Date.now() + timeoutMs;
  return new Promise((resolve, reject) => {
    const tick = () => {
      const req = http.get({ host: '127.0.0.1', port, path: '/index.html', timeout: 500 }, (res) => {
        res.resume();
        resolve(res.statusCode === 200);
      });
      req.on('error', () => {
        if (Date.now() > deadline) reject(new Error('本地服务未在超时内就绪'));
        else setTimeout(tick, 150);
      });
      req.on('timeout', () => req.destroy());
    };
    tick();
  });
}

function findChrome() {
  for (const c of CHROME_CANDIDATES) {
    if (c.includes('/')) {
      if (fs.existsSync(c)) return c;
    } else {
      const probe = spawnSync(c, ['--version'], { encoding: 'utf8' });
      if (probe.status === 0) return c;
    }
  }
  throw new Error('未找到可用的 Chrome/Chromium');
}

function pickFreePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.unref();
    srv.on('error', reject);
    srv.listen(0, '127.0.0.1', () => {
      const { port } = srv.address();
      srv.close(() => resolve(port));
    });
  });
}

function getJson(url) {
  return new Promise((resolve, reject) => {
    const req = http.get(url, (res) => {
      let body = '';
      res.on('data', (d) => { body += d; });
      res.on('end', () => {
        try { resolve(JSON.parse(body)); } catch (e) { reject(e); }
      });
    });
    req.on('error', reject);
  });
}

async function getWsTarget(debugPort) {
  const deadline = Date.now() + 10000;
  let lastErr;
  while (Date.now() < deadline) {
    try {
      const list = await getJson(`http://127.0.0.1:${debugPort}/json/list`);
      const page = list.find((t) => t.type === 'page' && t.webSocketDebuggerUrl);
      if (page) return page.webSocketDebuggerUrl;
    } catch (e) { lastErr = e; }
    await new Promise((r) => setTimeout(r, 200));
  }
  throw new Error(`拿不到 DevTools 目标页：${lastErr}`);
}

// 极简 WebSocket 客户端（Chrome DevTools 协议固定小报文，不做分片扩展）
class CdpSocket {
  constructor(wsUrl) {
    const u = new URL(wsUrl);
    this.id = 0;
    this.pending = new Map();
    this.events = [];
    this.buf = Buffer.alloc(0);
    this.sock = net.connect(Number(u.port), u.hostname, () => {
      const key = crypto.randomBytes(16).toString('base64');
      this.sock.write(
        `GET ${u.pathname}${u.search} HTTP/1.1\r\nHost: ${u.host}\r\n` +
        'Upgrade: websocket\r\nConnection: Upgrade\r\n' +
        `Sec-WebSocket-Key: ${key}\r\nSec-WebSocket-Version: 13\r\n\r\n`,
      );
    });
    this.ready = new Promise((resolve, reject) => {
      this._resolveReady = resolve;
      this._rejectReady = reject;
    });
    this.handshaked = false;
    this.fragments = [];
    this.sock.on('data', (d) => this._onData(d));
    this.sock.on('error', (e) => this._rejectReady(e));
  }

  _onData(chunk) {
    this.buf = Buffer.concat([this.buf, chunk]);
    if (!this.handshaked) {
      const idx = this.buf.indexOf('\r\n\r\n');
      if (idx < 0) return;
      const head = this.buf.slice(0, idx).toString();
      if (!head.includes('101')) {
        this._rejectReady(new Error(`WebSocket 握手失败：${head.split('\r\n')[0]}`));
        return;
      }
      this.handshaked = true;
      this.buf = this.buf.slice(idx + 4);
      this._resolveReady();
    }
    while (this.buf.length >= 2) {
      const b0 = this.buf[0];
      const b1 = this.buf[1];
      const masked = (b1 & 0x80) === 0x80;
      let len = b1 & 0x7f;
      let offset = 2;
      if (len === 126) {
        if (this.buf.length < 4) return;
        len = this.buf.readUInt16BE(2);
        offset = 4;
      } else if (len === 127) {
        if (this.buf.length < 10) return;
        len = Number(this.buf.readBigUInt64BE(2));
        offset = 10;
      }
      let maskKey = null;
      if (masked) {
        if (this.buf.length < offset + 4) return;
        maskKey = this.buf.slice(offset, offset + 4);
        offset += 4;
      }
      if (this.buf.length < offset + len) return;
      let payload = this.buf.slice(offset, offset + len);
      if (masked) {
        payload = payload.map((v, i) => v ^ maskKey[i % 4]);
      }
      this.buf = this.buf.slice(offset + len);
      const fin = (b0 & 0x80) === 0x80;
      const opcode = b0 & 0x0f;
      if (opcode === 0x8) {
        this.sock.end();
        return;
      }
      if (opcode === 0x9 || opcode === 0xa) continue; // ping/pong 忽略
      if (opcode === 0x0) {
        // 分片续帧
        this.fragments.push(payload);
        if (fin) {
          payload = Buffer.concat(this.fragments);
          this.fragments = [];
          this._dispatchText(payload);
        }
      } else if (opcode === 0x1) {
        if (!fin) {
          this.fragments = [payload];
        } else {
          this._dispatchText(payload);
        }
      }
    }
  }

  _dispatchText(payload) {
    const msg = JSON.parse(payload.toString('utf8'));
    if (msg.id && this.pending.has(msg.id)) {
      const { resolve, reject } = this.pending.get(msg.id);
      this.pending.delete(msg.id);
      if (msg.error) reject(new Error(JSON.stringify(msg.error)));
      else resolve(msg.result);
    } else if (msg.method) {
      this.events.push(msg);
    }
  }

  send(method, params = {}) {
    const id = ++this.id;
    const payload = Buffer.from(JSON.stringify({ id, method, params }), 'utf8');
    const header = Buffer.alloc(2);
    header[0] = 0x81; // FIN + text frame
    let head;
    if (payload.length < 126) {
      header[1] = 0x80 | payload.length;
      head = header;
    } else {
      header[1] = 0x80 | 126;
      const ext = Buffer.alloc(2);
      ext.writeUInt16BE(payload.length, 0);
      head = Buffer.concat([header, ext]);
    }
    const mask = crypto.randomBytes(4);
    const masked = payload.map((v, i) => v ^ mask[i % 4]);
    this.sock.write(Buffer.concat([head, mask, masked]));
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
    });
  }

  close() {
    try { this.sock.end(); } catch { /* ignore */ }
  }
}

async function evaluate(cdp, expression) {
  const r = await cdp.send('Runtime.evaluate', {
    expression,
    returnByValue: true,
    awaitPromise: true,
  });
  if (r.exceptionDetails) {
    throw new Error(JSON.stringify(r.exceptionDetails.exception?.description || r.exceptionDetails));
  }
  return r.result.value;
}

async function main() {
  // 1) 确保本地服务在跑
  let serverProc = null;
  try {
    await waitForServer(PORT, 1500);
    console.log(`[runner] 复用已运行的本地服务 ${BASE}`);
  } catch {
    console.log('[runner] 启动本地静态服务 tools/server.py');
    serverProc = spawn('python3',
      [path.join(ROOT, 'tools', 'server.py'), String(PORT)],
      { cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'] });
    serverProc.stderr.on('data', (d) => process.stderr.write(d));
    await waitForServer(PORT, 5000);
  }

  const chrome = findChrome();
  const debugPort = await pickFreePort();
  const userDir = path.join(ROOT, '.tmp', `chrome-profile-${process.pid}`);
  fs.rmSync(userDir, { recursive: true, force: true });
  const chromeProc = spawn(chrome, [
    '--headless=new',
    `--remote-debugging-port=${debugPort}`,
    `--user-data-dir=${userDir}`,
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--disable-sync',
    'about:blank',
  ], { stdio: ['ignore', 'pipe', 'pipe'] });
  chromeProc.stderr.on('data', () => {});

  let exitCode = 1;
  try {
    const wsUrl = await getWsTarget(debugPort);
    const cdp = new CdpSocket(wsUrl);
    await cdp.ready;
    await cdp.send('Page.enable');
    await cdp.send('Runtime.enable');
    await cdp.send('Page.navigate', { url: `${BASE}/tests/harness.html` });

    const deadline = Date.now() + 90000;
    let outcome = null;
    while (Date.now() < deadline) {
      // eslint-disable-next-line no-await-in-loop
      outcome = await evaluate(cdp, 'window.__harnessResults || null');
      if (outcome && typeof outcome.total === 'number') break;
      // eslint-disable-next-line no-await-in-loop
      await new Promise((r) => setTimeout(r, 500));
    }
    if (!outcome || typeof outcome.total !== 'number') {
      throw new Error('测试页在 90 秒内未产出结果');
    }

    console.log('');
    for (const r of outcome.results) {
      console.log(`${r.pass ? 'PASS' : 'FAIL'}  ${r.name}${r.pass ? ` (${r.ms} ms)` : ` — ${r.error}`}`);
    }
    console.log('');
    console.log(`结果：${outcome.passCount}/${outcome.total} 通过`);
    exitCode = outcome.allPass ? 0 : 1;

    // 顺便核验主页面可以正常加载
    const pageOk = await new Promise((resolve) => {
      const req = http.get(`${BASE}/index.html`, (res) => {
        res.resume();
        resolve(res.statusCode === 200);
      });
      req.on('error', () => resolve(false));
    });
    console.log(`入口页面 /index.html 可访问：${pageOk ? '是' : '否'}`);
    if (!pageOk) exitCode = 1;

    cdp.close();
  } catch (err) {
    console.error(`[runner] 无头核验失败：${err.message}`);
    exitCode = 1;
  } finally {
    chromeProc.kill('SIGTERM');
    if (serverProc) serverProc.kill('SIGTERM');
    setTimeout(() => {
      try { fs.rmSync(userDir, { recursive: true, force: true }); } catch { /* ignore */ }
    }, 250).unref();
  }
  process.exit(exitCode);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});

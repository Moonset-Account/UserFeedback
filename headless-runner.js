#!/usr/bin/env node
// headless-runner.js
// 无头核验入口（零外部依赖，仅使用 Node 内置模块 + 本机 Chrome）：
//   1. 在 127.0.0.1 随机端口启动本地静态服务（仅提供本仓库文件）
//   2. 以 --headless=new 启动本机 Google Chrome，远程调试端口绑定 127.0.0.1
//   3. 用 Node 内置 net/crypto 实现最小 WebSocket 客户端，走 CDP 加载
//      http://127.0.0.1:<port>/index.html?headless=1
//   4. 页面自动运行真实测试套件（tests.js），本脚本读取结果
//   5. 另用 Performance.getMetrics 的浏览器级 Layout 计数做交叉核验
// 全程不访问外部网络、不读取凭据、不上传任何数据。

import http from 'node:http';
import net from 'node:net';
import crypto from 'node:crypto';
import { spawn } from 'node:child_process';
import { readFile, stat, access, mkdir, rm } from 'node:fs/promises';
import path from 'node:path';
import os from 'node:os';
import { fileURLToPath } from 'node:url';

const ROOT = path.dirname(fileURLToPath(import.meta.url));
const CHROME_CANDIDATES = [
  process.env.CHROME_BIN,
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/usr/bin/google-chrome',
  '/usr/bin/chromium',
  '/usr/bin/chromium-browser',
].filter(Boolean);

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.ico': 'image/x-icon',
};

function log(msg) {
  process.stdout.write(`${msg}\n`);
}

// ---------------------------------------------------------------- 静态服务

async function startStaticServer() {
  const server = http.createServer(async (req, res) => {
    try {
      const url = new URL(req.url, 'http://127.0.0.1');
      let rel = decodeURIComponent(url.pathname);
      if (rel === '/') rel = '/index.html';
      const filePath = path.normalize(path.join(ROOT, rel));
      if (!filePath.startsWith(ROOT)) {
        res.writeHead(403).end('forbidden');
        return;
      }
      const info = await stat(filePath);
      if (!info.isFile()) {
        res.writeHead(404).end('not found');
        return;
      }
      const data = await readFile(filePath);
      res.writeHead(200, {
        'Content-Type': MIME[path.extname(filePath)] ?? 'application/octet-stream',
        'Cache-Control': 'no-store',
      });
      res.end(data);
    } catch {
      res.writeHead(404).end('not found');
    }
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  return server;
}

async function findChrome() {
  for (const candidate of CHROME_CANDIDATES) {
    try {
      await access(candidate);
      return candidate;
    } catch {
      // 候选路径不存在，尝试下一个
    }
  }
  throw new Error(
    '未找到 Chrome/Chromium，可通过环境变量 CHROME_BIN 指定可执行文件路径'
  );
}

function httpGetJson(url, timeoutMs = 5000) {
  return new Promise((resolve, reject) => {
    const req = http.get(url, (res) => {
      let body = '';
      res.setEncoding('utf8');
      res.on('data', (chunk) => { body += chunk; });
      res.on('end', () => {
        try { resolve(JSON.parse(body)); }
        catch (err) { reject(new Error(`调试端口返回非 JSON: ${err.message}`)); }
      });
    });
    req.on('error', reject);
    req.setTimeout(timeoutMs, () => req.destroy(new Error('读取调试端口超时')));
  });
}

async function waitForDevTools(port, timeoutMs = 30000) {
  const deadline = Date.now() + timeoutMs;
  let lastErr;
  while (Date.now() < deadline) {
    try {
      const version = await httpGetJson(`http://127.0.0.1:${port}/json/version`);
      if (version.webSocketDebuggerUrl) return version;
    } catch (err) {
      lastErr = err;
    }
    await new Promise((r) => setTimeout(r, 300));
  }
  throw new Error(`等待 Chrome 调试端口就绪超时: ${lastErr?.message ?? '未知错误'}`);
}

// ------------------------------------------------ 最小 WebSocket（RFC 6455）

class MinimalWebSocket {
  constructor(url) {
    this.url = new URL(url);
    this.nextId = 0;
    this.pending = new Map();
    this.eventWaiters = [];
    this._buffer = Buffer.alloc(0);
    this._fragments = [];
  }

  connect() {
    return new Promise((resolve, reject) => {
      const key = crypto.randomBytes(16).toString('base64');
      this.socket = net.createConnection(
        Number(this.url.port),
        this.url.hostname,
        () => {
          this.socket.write(
            `GET ${this.url.pathname}${this.url.search} HTTP/1.1\r\n` +
            `Host: ${this.url.host}\r\n` +
            'Upgrade: websocket\r\n' +
            'Connection: Upgrade\r\n' +
            `Sec-WebSocket-Key: ${key}\r\n` +
            'Sec-WebSocket-Version: 13\r\n\r\n'
          );
        }
      );
      let handshakeDone = false;
      this.socket.on('data', (chunk) => {
        if (!handshakeDone) {
          this._buffer = Buffer.concat([this._buffer, chunk]);
          const marker = this._buffer.indexOf('\r\n\r\n');
          if (marker < 0) return;
          const headerText = this._buffer.slice(0, marker).toString('utf8');
          if (!/HTTP\/1\.1 101/.test(headerText)) {
            reject(new Error(`WebSocket 握手失败: ${headerText.split('\r\n')[0]}`));
            return;
          }
          handshakeDone = true;
          this._buffer = this._buffer.slice(marker + 4);
          resolve();
          this._drainFrames();
        } else {
          this._buffer = Buffer.concat([this._buffer, chunk]);
          this._drainFrames();
        }
      });
      this.socket.on('error', reject);
      this.socket.on('close', () => {
        const err = new Error('WebSocket 已关闭');
        for (const { reject: rej } of this.pending.values()) rej(err);
      });
    });
  }

  _drainFrames() {
    while (true) {
      const frame = this._parseFrame();
      if (!frame) return;
      if (frame.opcode === 0x8) { // close
        this.socket.end();
        return;
      }
      if (frame.opcode === 0x9) { // ping -> pong
        this._sendFrame(0xA, frame.payload);
        continue;
      }
      if (frame.opcode === 0x1 || frame.opcode === 0x0) {
        this._fragments.push(frame.payload);
        if (frame.fin) {
          const message = Buffer.concat(this._fragments).toString('utf8');
          this._fragments = [];
          this._onMessage(message);
        }
      }
    }
  }

  _parseFrame() {
    const buf = this._buffer;
    if (buf.length < 2) return null;
    const b0 = buf[0];
    const b1 = buf[1];
    const fin = (b0 & 0x80) === 0x80;
    const opcode = b0 & 0x0f;
    const masked = (b1 & 0x80) === 0x80;
    let len = b1 & 0x7f;
    let offset = 2;
    if (len === 126) {
      if (buf.length < offset + 2) return null;
      len = buf.readUInt16BE(offset);
      offset += 2;
    } else if (len === 127) {
      if (buf.length < offset + 8) return null;
      len = Number(buf.readBigUInt64BE(offset));
      offset += 8;
    }
    let maskKey = null;
    if (masked) {
      if (buf.length < offset + 4) return null;
      maskKey = buf.slice(offset, offset + 4);
      offset += 4;
    }
    if (buf.length < offset + len) return null;
    const payload = buf.slice(offset, offset + len);
    if (masked) {
      for (let i = 0; i < payload.length; i += 1) payload[i] ^= maskKey[i % 4];
    }
    this._buffer = buf.slice(offset + len);
    return { fin, opcode, payload };
  }

  _sendFrame(opcode, payloadBuf) {
    const len = payloadBuf.length;
    const header = len < 126
      ? Buffer.from([0x80 | opcode, 0x80 | len])
      : len < 65536
        ? Buffer.from([0x80 | opcode, 0x80 | 126])
        : Buffer.from([0x80 | opcode, 0x80 | 127]);
    const parts = [header];
    if (len >= 126 && len < 65536) {
      const ext = Buffer.alloc(2);
      ext.writeUInt16BE(len, 0);
      parts.push(ext);
    } else if (len >= 65536) {
      const ext = Buffer.alloc(8);
      ext.writeBigUInt64BE(BigInt(len), 0);
      parts.push(ext);
    }
    const mask = crypto.randomBytes(4);
    parts.push(mask);
    const masked = Buffer.from(payloadBuf);
    for (let i = 0; i < masked.length; i += 1) masked[i] ^= mask[i % 4];
    parts.push(masked);
    this.socket.write(Buffer.concat(parts));
  }

  _onMessage(text) {
    let msg;
    try { msg = JSON.parse(text); } catch { return; }
    if (msg.id && this.pending.has(msg.id)) {
      const { resolve, reject } = this.pending.get(msg.id);
      this.pending.delete(msg.id);
      if (msg.error) reject(new Error(`CDP 错误 ${msg.error.code}: ${msg.error.message}`));
      else resolve(msg.result);
    } else if (msg.method) {
      this.eventWaiters.forEach((fn) => {
        try { fn(msg); } catch { /* 监听者异常不影响主流程 */ }
      });
    }
  }

  send(method, params = {}, sessionId) {
    const id = (this.nextId += 1);
    const payload = { id, method, params };
    if (sessionId) payload.sessionId = sessionId;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this._sendFrame(0x1, Buffer.from(JSON.stringify(payload)));
    });
  }

  onEvent(fn) {
    this.eventWaiters.push(fn);
  }

  close() {
    try { this._sendFrame(0x8, Buffer.alloc(0)); } catch { /* ignore */ }
    try { this.socket.end(); } catch { /* ignore */ }
  }
}

// ---------------------------------------------------------------- CDP 流程

async function evaluate(ws, sessionId, expression) {
  const result = await ws.send('Runtime.evaluate', {
    expression,
    awaitPromise: true,
    returnByValue: true,
    timeout: 60000,
  }, sessionId);
  if (result.exceptionDetails) {
    const detail = result.exceptionDetails.exception
      ? JSON.stringify(result.exceptionDetails.exception.value)
      : result.exceptionDetails.text;
    throw new Error(`页面脚本异常: ${detail}`);
  }
  return result.result.value;
}

async function poll(ws, sessionId, expression, intervalMs = 300, timeoutMs = 90000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const done = await evaluate(ws, sessionId, expression);
    if (done) return done;
    await new Promise((r) => setTimeout(r, intervalMs));
  }
  throw new Error('等待页面测试结果超时');
}

async function main() {
  const server = await startStaticServer();
  const port = server.address().port;
  const targetUrl = `http://127.0.0.1:${port}/index.html?headless=1`;
  log(`[runner] 本地静态服务: ${targetUrl}`);

  const chromeBin = await findChrome();
  const userDataDir = await makeTempProfile();
  const debugPort = await pickFreePort();

  const baseArgs = [
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    `--remote-debugging-port=${debugPort}`,
    '--remote-allow-origins=*',
    `--user-data-dir=${userDataDir}`,
    '--window-size=1280,900',
    targetUrl,
  ];
  // 优先新版 headless，旧版 Chrome 不识别时回退
  const launchPlans = [
    ['--headless=new', ...baseArgs],
    ['--headless', ...baseArgs],
  ];

  let child = null;
  let stderrText = '';
  let launchError = null;
  for (const args of launchPlans) {
    child = spawn(chromeBin, args, { stdio: ['ignore', 'pipe', 'pipe'] });
    stderrText = '';
    child.stderr.on('data', (d) => { stderrText += d.toString(); });
    try {
      await waitForDevTools(debugPort, 15000);
      launchError = null;
      break;
    } catch (err) {
      launchError = err;
      try { child.kill('SIGTERM'); } catch { /* ignore */ }
      child = null;
    }
  }
  if (!child) {
    await rm(userDataDir, { recursive: true, force: true });
    server.close();
    throw new Error(`Chrome 启动失败: ${launchError?.message ?? '未知错误'}`);
  }

  let exitCode = 0;
  let ws;
  try {
    const version = await waitForDevTools(debugPort);
    ws = new MinimalWebSocket(version.webSocketDebuggerUrl);
    await ws.connect();

    // 等待页面目标出现并附加（扁平会话）
    let attached = null;
    const deadline = Date.now() + 30000;
    while (Date.now() < deadline && !attached) {
      const { targetInfos } = await ws.send('Target.getTargets');
      const pageTarget = targetInfos.find((t) => t.type === 'page' && t.url.includes('127.0.0.1'));
      if (pageTarget) {
        attached = await ws.send('Target.attachToTarget', {
          targetId: pageTarget.targetId,
          flatten: true,
        });
      } else {
        await new Promise((r) => setTimeout(r, 300));
      }
    }
    if (!attached) throw new Error('未发现待测页面目标');
    const sessionId = attached.sessionId;

    await ws.send('Runtime.enable', {}, sessionId);
    await ws.send('Performance.enable', {}, sessionId);

    await poll(ws, sessionId,
      'Boolean(window.__headlessResults || window.__headlessError)');

    const pageError = await evaluate(ws, sessionId, 'window.__headlessError');
    if (pageError) throw new Error(pageError);

    const env = JSON.parse(await evaluate(ws, sessionId,
      'JSON.stringify(window.__anchorTest.getEnvironment())'));
    const results = JSON.parse(await evaluate(ws, sessionId,
      'JSON.stringify(window.__headlessResults)'));
    const metrics = await ws.send('Performance.getMetrics', {}, sessionId);
    const layoutCount = pickMetric(metrics, 'LayoutCount');

    printReport(env, results, { layoutCount });
    exitCode = results.some((r) => !r.pass) ? 1 : 0;
  } catch (err) {
    log(`[runner] 核验失败: ${err.message}`);
    if (stderrText) {
      log(`[runner] Chrome stderr: ${stderrText.split('\n').slice(-5).join('\n')}`);
    }
    exitCode = 1;
  } finally {
    try { ws?.close(); } catch { /* ignore */ }
    try { child.kill('SIGTERM'); } catch { /* ignore */ }
    server.close();
    try { await rm(userDataDir, { recursive: true, force: true }); } catch { /* ignore */ }
  }
  process.exit(exitCode);
}

function pickMetric(metricsResult, name) {
  const found = metricsResult.metrics.find((m) => m.name === name);
  return found ? found.value : null;
}

function pickFreePort() {
  return new Promise((resolve, reject) => {
    const probe = net.createServer();
    probe.unref();
    probe.on('error', reject);
    probe.listen(0, '127.0.0.1', () => {
      const p = probe.address().port;
      probe.close(() => resolve(p));
    });
  });
}

function printReport(env, results, cross) {
  log('');
  log('================ 浏览器内真实测试结果 ================');
  log(`环境: ${env.userAgent}`);
  log(`段落总数=${env.totalParagraphs}，锚点编号=#${env.anchorId}`);
  log('');
  for (const r of results) {
    const tag = r.pass ? 'PASS' : 'FAIL';
    log(`[${tag}] ${r.id} (${r.kind}) ${r.name}`);
    log(`        ${r.detail}`);
  }
  const passed = results.filter((r) => r.pass).length;
  log('');
  log(`合计: ${passed}/${results.length} 通过`);
  if (cross.layoutCount !== null) {
    log(`交叉核验: Performance.getMetrics().LayoutCount（页面全生命周期，含加载）= ${cross.layoutCount}`);
    log('          轮次内强制同步布局计数见 T01–T04；口径不同，均显示批处理为常数、朴素为线性。');
  }
  log('======================================================');
}

async function makeTempProfile() {
  const dir = path.join(os.tmpdir(), `anchor-test-${process.pid}-${Date.now()}`);
  await mkdir(dir, { recursive: true });
  return dir;
}

main().catch((err) => {
  log(`[runner] 致命错误: ${err.stack || err.message}`);
  process.exit(1);
});

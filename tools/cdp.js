/*!
 * tools/cdp.js —— 极简 Chrome DevTools Protocol 客户端（Node 内置 net/crypto/http，零依赖）。
 * 仅用于本机 headless Chrome 打开 localhost 自测页并轮询 window.__SELFTEST_RESULT__。
 * 实现最小 WebSocket 帧编解码（客户端掩码、服务端解析、ping/pong、close）。
 */
const net = require('net');
const crypto = require('crypto');

class MiniWebSocket {
  constructor(socket) {
    this.socket = socket;
    this.buf = Buffer.alloc(0);
    this._fragments = [];
    this.onMessage = null;
    this.onClose = null;
    this._onData = this._handleData.bind(this);
    socket.on('data', this._onData);
    socket.on('close', () => { if (this.onClose) this.onClose(); });
    socket.on('error', () => { /* 由调用方通过超时/close 感知 */ });
  }

  static connect(url, timeoutMs) {
    return new Promise((resolve, reject) => {
      const u = new URL(url);
      const key = crypto.randomBytes(16).toString('base64');
      const socket = net.connect(Number(u.port || 80), u.hostname);
      let handshake = '';
      const timer = setTimeout(() => reject(new Error('WebSocket 连接超时: ' + url)), timeoutMs || 10000);

      const onData = (chunk) => {
        handshake += chunk.toString('binary');
        const idx = handshake.indexOf('\r\n\r\n');
        if (idx === -1) return;
        clearTimeout(timer);
        socket.removeListener('data', onData);
        if (!/^HTTP\/1\.1 101/.test(handshake)) {
          reject(new Error('WebSocket 握手失败: ' + handshake.slice(0, 200)));
          socket.destroy();
          return;
        }
        const rest = Buffer.from(handshake.slice(idx + 4), 'binary');
        const ws = new MiniWebSocket(socket);
        if (rest.length) ws._handleData(rest);
        resolve(ws);
      };
      socket.on('data', onData);
      socket.on('error', (e) => { clearTimeout(timer); reject(e); });
      socket.write(
        'GET ' + (u.pathname || '/') + u.search + ' HTTP/1.1\r\n' +
        'Host: ' + u.host + '\r\n' +
        'Upgrade: websocket\r\n' +
        'Connection: Upgrade\r\n' +
        'Sec-WebSocket-Key: ' + key + '\r\n' +
        'Sec-WebSocket-Version: 13\r\n\r\n'
      );
    });
  }

  _handleData(chunk) {
    this.buf = Buffer.concat([this.buf, chunk]);
    for (;;) {
      if (this.buf.length < 2) return;
      const b0 = this.buf[0];
      const b1 = this.buf[1];
      const fin = b0 & 0x80;
      const opcode = b0 & 0x0f;
      const masked = (b1 & 0x80) !== 0;
      let len = b1 & 0x7f;
      let headerLen = 2;
      if (len === 126) {
        if (this.buf.length < 4) return;
        len = this.buf.readUInt16BE(2);
        headerLen = 4;
      } else if (len === 127) {
        if (this.buf.length < 10) return;
        len = Number(this.buf.readBigUInt64BE(2));
        headerLen = 10;
      }
      let mask = null;
      if (masked) {
        if (this.buf.length < headerLen + 4) return;
        mask = this.buf.slice(headerLen, headerLen + 4);
        headerLen += 4;
      }
      if (this.buf.length < headerLen + len) return;
      let payload = this.buf.slice(headerLen, headerLen + len);
      if (masked) {
        for (let i = 0; i < payload.length; i++) payload[i] ^= mask[i % 4];
      }
      this.buf = this.buf.slice(headerLen + len);

      if (opcode === 0x9) { // ping -> pong
        this._sendFrame(0xA, payload);
        continue;
      }
      if (opcode === 0x8) { // close
        try { this.socket.end(); } catch (_) { /* ignore */ }
        if (this.onClose) this.onClose();
        return;
      }
      if (opcode === 0x1 || opcode === 0x0) {
        this._fragments.push(payload);
        if (fin) {
          const full = Buffer.concat(this._fragments).toString('utf8');
          this._fragments = [];
          if (this.onMessage) this.onMessage(full);
        }
      }
    }
  }

  _sendFrame(opcode, payload) {
    const data = Buffer.isBuffer(payload) ? payload : Buffer.from(String(payload), 'utf8');
    const mask = crypto.randomBytes(4);
    let header;
    if (data.length < 126) {
      header = Buffer.alloc(2);
      header[1] = 0x80 | data.length;
    } else if (data.length < 65536) {
      header = Buffer.alloc(4);
      header[1] = 0x80 | 126;
      header.writeUInt16BE(data.length, 2);
    } else {
      header = Buffer.alloc(10);
      header[1] = 0x80 | 127;
      header.writeBigUInt64BE(BigInt(data.length), 2);
    }
    header[0] = 0x80 | opcode;
    const masked = Buffer.alloc(data.length);
    for (let i = 0; i < data.length; i++) masked[i] = data[i] ^ mask[i % 4];
    this.socket.write(Buffer.concat([header, mask, masked]));
  }

  send(text) { this._sendFrame(0x1, Buffer.from(text, 'utf8')); }
  close() { try { this._sendFrame(0x8, Buffer.alloc(0)); } catch (_) { /* ignore */ } try { this.socket.destroy(); } catch (_) { /* ignore */ } }
}

/**
 * 启动 Chrome（远程调试端口 0），连接页面 target，轮询表达式直到返回非空值。
 * options: { chrome, url, userDataDir, timeoutMs, pollMs, expression }
 * 返回 evaluate 的 value（JSON 字符串由调用方解析）。
 */
async function runCdpPoll(options) {
  const { spawn } = require('child_process');
  const fs = require('fs');
  const os = require('os');
  const path = require('path');
  const http = require('http');

  const userDataDir = options.userDataDir || fs.mkdtempSync(path.join(os.tmpdir(), 'loclab-cdp-'));
  const args = [
    '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
    '--disable-extensions', '--disable-background-networking', '--disable-sync',
    '--disable-component-update', '--disable-default-apps',
    '--remote-debugging-port=0', '--remote-allow-origins=*',
    '--user-data-dir=' + userDataDir, options.url
  ];
  const child = spawn(options.chrome, args, { stdio: ['ignore', 'pipe', 'pipe'] });
  let stderr = '';
  child.stderr.on('data', (d) => { stderr += d.toString('utf8'); });
  child.stdout.on('data', () => { /* 忽略 */ });

  const killChrome = () => { try { child.kill('SIGKILL'); } catch (_) { /* ignore */ } };

  function httpGetJson(port, urlPath) {
    return new Promise((resolve, reject) => {
      const req = http.get({ host: '127.0.0.1', port: port, path: urlPath }, (res) => {
        let body = '';
        res.on('data', (c) => body += c);
        res.on('end', () => { try { resolve(JSON.parse(body)); } catch (e) { reject(e); } });
      });
      req.on('error', reject);
      req.setTimeout(5000, () => req.destroy(new Error('CDP HTTP 超时')));
    });
  }
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  try {
    // 等待 DevToolsActivePort
    const portFile = path.join(userDataDir, 'DevToolsActivePort');
    let port = null;
    const waitStart = Date.now();
    while (Date.now() - waitStart < 15000) {
      try {
        const txt = fs.readFileSync(portFile, 'utf8');
        port = Number(txt.split('\n')[0].trim());
        if (port) break;
      } catch (_) { /* 尚未写出 */ }
      if (child.exitCode !== null) throw new Error('Chrome 提前退出 code=' + child.exitCode + '\n' + stderr.slice(-1500));
      await sleep(150);
    }
    if (!port) throw new Error('未获得 DevTools 端口\n' + stderr.slice(-1500));

    // 找到页面 target
    let target = null;
    const listStart = Date.now();
    while (Date.now() - listStart < 10000) {
      try {
        const list = await httpGetJson(port, '/json/list');
        target = list.find((t) => t.type === 'page' && t.webSocketDebuggerUrl &&
          (t.url === options.url || t.url.indexOf('/web/selftest.html') !== -1));
        if (target) break;
      } catch (_) { /* DevTools 端点可能尚未就绪 */ }
      await sleep(200);
    }
    if (!target) throw new Error('未找到 selftest 页面 target');

    const ws = await MiniWebSocket.connect(target.webSocketDebuggerUrl, 10000);
    let nextId = 1;
    const pending = new Map();
    const events = [];
    ws.onMessage = (raw) => {
      let msg;
      try { msg = JSON.parse(raw); } catch (_) { return; }
      if (msg.id && pending.has(msg.id)) {
        const { resolve, reject } = pending.get(msg.id);
        pending.delete(msg.id);
        if (msg.error) reject(new Error('CDP error: ' + JSON.stringify(msg.error)));
        else resolve(msg.result);
      } else if (msg.method) {
        events.push(msg);
      }
    };
    function cdp(method, params) {
      const id = nextId++;
      return new Promise((resolve, reject) => {
        pending.set(id, { resolve: resolve, reject: reject });
        ws.send(JSON.stringify({ id: id, method: method, params: params || {} }));
      });
    }
    await cdp('Runtime.enable');

    const expression = options.expression ||
      '(function(){return window.__SELFTEST_RESULT__?JSON.stringify(window.__SELFTEST_RESULT__):null;})()';
    const deadline = Date.now() + (options.timeoutMs || 45000);
    let lastValue = null;
    while (Date.now() < deadline) {
      await sleep(options.pollMs || 600);
      let evalRes;
      try {
        evalRes = await cdp('Runtime.evaluate', {
          expression: expression, returnByValue: true, awaitPromise: false
        });
      } catch (e) {
        continue;
      }
      if (evalRes && evalRes.exceptionDetails) {
        lastValue = 'EVAL_EXCEPTION: ' + JSON.stringify(evalRes.exceptionDetails);
        continue;
      }
      const val = evalRes && evalRes.result ? evalRes.result.value : null;
      if (val) return { value: val, events: events, ws: ws };
    }
    // 超时：抓取页面可见文本辅助诊断
    let diag = '';
    try {
      const r = await cdp('Runtime.evaluate', { expression: 'document.title + "\\n" + (document.getElementById("selftest-results")||{}).textContent', returnByValue: true });
      diag = (r && r.result && r.result.value) || '';
    } catch (_) { /* ignore */ }
    throw new Error('轮询自测结果超时。页面诊断:\n' + diag.slice(0, 2000) + '\nChrome stderr:\n' + stderr.slice(-800));
  } finally {
    killChrome();
    try { fs.rmSync(userDataDir, { recursive: true, force: true }); } catch (_) { /* ignore */ }
  }
}

module.exports = { MiniWebSocket, runCdpPoll };

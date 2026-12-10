// scripts/e2e.mjs
// 真实浏览器端到端测试：启动 headless Chrome，经 CDP（Node 内置 WebSocket）驱动。
// 覆盖：冷开分包网络字节、历史位置状态还原、返回不闪正面标尺、边界与竞态。
import { spawn } from 'node:child_process';
import { mkdtemp, rm, readFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createServer } from 'node:http';
import { readFileSync } from 'node:fs';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const K = 1024;
const HOST = '127.0.0.1';
const results = [];
function check(name, cond, detail = '') {
  results.push({ name, pass: !!cond, detail: String(detail) });
  console.log(`${cond ? 'PASS' : 'FAIL'}  ${name}${detail ? ' — ' + detail : ''}`);
}

// ---------- 1. 本地静态服务 ----------
const MIME = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8' };
const server = createServer(async (req, res) => {
  try {
    const p = decodeURIComponent(new URL(req.url, 'http://x').pathname);
    const file = join(root, p === '/' ? '/index.html' : p);
    const data = await readFile(file);
    res.writeHead(200, { 'content-type': MIME[file.slice(file.lastIndexOf('.'))] || 'application/octet-stream', 'content-length': data.length, 'cache-control': 'no-store' });
    res.end(data);
  } catch { res.writeHead(404).end('nf'); }
});
await new Promise((r) => server.listen(0, HOST, r));
const PORT = server.address().port;
const BASE = `http://${HOST}:${PORT}/`;

// ---------- 2. 启动 Chrome ----------
const profile = await mkdtemp(join(tmpdir(), 'fold-e2e-'));
const CHROME = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const chrome = spawn(CHROME, [
  '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
  '--remote-debugging-port=0', `--user-data-dir=${profile}`, 'about:blank',
], { stdio: ['ignore', 'pipe', 'pipe'] });

let wsUrl = '';
chrome.stderr.on('data', (chunk) => {
  const m = String(chunk).match(/DevTools listening on (ws:\/\/[^\s]+)/);
  if (m) wsUrl = m[1];
});
for (let i = 0; i < 50 && !wsUrl; i++) await new Promise((r) => setTimeout(r, 100));
if (!wsUrl) { chrome.kill(); throw new Error('Chrome CDP 未就绪'); }

// ---------- 3. 极简 CDP 客户端（Node 24 全局 WebSocket） ----------
class CDP {
  constructor(url) { this.ws = new WebSocket(url); this.id = 0; this.pending = new Map(); this.events = []; this.ws.onmessage = (e) => this.onMsg(JSON.parse(e.data)); }
  open() { return new Promise((res, rej) => { this.ws.onopen = res; this.ws.onerror = rej; }); }
  onMsg(m) { if (m.id && this.pending.has(m.id)) { const { res, rej } = this.pending.get(m.id); m.error ? rej(new Error(m.error.message)) : res(m.result); this.pending.delete(m.id); } else if (m.method) this.events.push(m); }
  send(method, params = {}) {
    const id = ++this.id;
    this.ws.send(JSON.stringify({ id, method, params }));
    return new Promise((res, rej) => this.pending.set(id, { res, rej }));
  }
  nextEvent(method, test = () => true, timeoutMs = 5000) {
    return new Promise((res, rej) => {
      const t = setTimeout(() => rej(new Error('等待事件超时: ' + method)), timeoutMs);
      const scan = () => {
        const i = this.events.findIndex((e) => e.method === method && test(e));
        if (i >= 0) { clearTimeout(t); res(this.events.splice(i, 1)[0]); return; }
        setTimeout(scan, 10);
      };
      scan();
    });
  }
  close() { this.ws.close(); }
}

// 每个“冷开”场景使用独立 target（独立 HTTP 缓存）
async function newPage() {
  const cdp = new CDP(wsUrl);
  await cdp.open();
  const { targetId } = await cdp.send('Target.createTarget', { url: 'about:blank' });
  const { sessionId } = await cdp.send('Target.attachToTarget', { targetId, flatten: true });
  const S = (method, params = {}) => cdp.send(method, { ...params, sessionId });
  await S('Page.enable');
  await S('Runtime.enable');
  await S('Network.enable');
  await S('Network.setCacheDisabled', { cacheDisabled: true }); // 强制真实网络，便于字节核验
  const net = [];
  const origHandler = cdp.ws.onmessage;
  cdp.ws.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (m.method === 'Network.responseReceived' && m.sessionId === sessionId) {
      const r = m.params.response;
      net.push({ url: r.url, mime: r.mimeType, headers: r.headers, length: Number(r.headers['content-length'] || 0) });
    }
    origHandler.call(cdp.ws, e);
  };
  const evalJs = async (expr) => {
    const r = await S('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true });
    if (r.exceptionDetails) throw new Error('页面异常: ' + JSON.stringify(r.exceptionDetails.exception?.description || r.exceptionDetails.text));
    return r.result.value;
  };
  const navigate = async (hash) => {
    await S('Page.navigate', { url: BASE + hash });
    await cdp.nextEvent('Page.loadEventFired', (e) => e.sessionId === sessionId);
    for (let i = 0; i < 100; i++) {
      const ready = await evalJs(`window.__app && __app.whenReady && (async () => { await __app.whenReady(); return true; })()`).catch(() => false);
      if (ready === true) break;
      await new Promise((r) => setTimeout(r, 50));
    }
  };
  const waitView = async (view) => {
    for (let i = 0; i < 120; i++) {
      const v = await evalJs(`(__app.snapshot().domView || '')`).catch(() => '');
      if (v === view) return;
      await new Promise((r) => setTimeout(r, 50));
    }
    throw new Error('等待视图超时: ' + view);
  };
  return { cdp, S, evalJs, navigate, waitView, net, targetId, close: async () => { await cdp.send('Target.closeTarget', { targetId }).catch(() => {}); cdp.close(); } };
}

const jsUrls = (net) => net.filter((r) => r.mime.includes('javascript') || r.url.endsWith('.js'));
const bytes = (rs) => rs.reduce((s, r) => s + r.length, 0);
const names = (rs) => rs.map((r) => r.url.split('/').pop()).sort();

try {
  // ---------- 静态结构测试 ----------
  const html = readFileSync(join(root, 'index.html'), 'utf8');
  check('外壳不静态引用任何视图专用脚本（无 eager 正面脚本）',
    !/src=["'][^"']*(front|back)\.js/.test(html) && !/import\s+[^;]*from\s*['"][^'"]*(front|back)\.js/.test(html));
  check('视图脚本只经动态 import() 按路由加载',
    /import\(.*front\.js/.test(html) && /import\(.*back\.js/.test(html));

  const fileSizes = {
    'ruler.js': readFileSync(join(root, 'js/ruler.js')).length,
    'front.js': readFileSync(join(root, 'js/front.js')).length,
    'back.js': readFileSync(join(root, 'js/back.js')).length,
  };
  check('标尺模块精确 4 KiB', fileSizes['ruler.js'] === 4 * K, fileSizes['ruler.js'] + ' B');
  check('正面模块精确 12 KiB', fileSizes['front.js'] === 12 * K, fileSizes['front.js'] + ' B');
  check('背面模块精确 12 KiB', fileSizes['back.js'] === 12 * K, fileSizes['back.js'] + ' B');

  // ---------- T1 冷开背面：只下 ruler + back，共 16 KiB，无 front ----------
  {
    const page = await newPage();
    await page.navigate('#/back');
    const js = jsUrls(page.net);
    check('冷开背面仅出现 ruler.js 与 back.js',
      JSON.stringify(names(js)) === JSON.stringify(['back.js', 'ruler.js']), names(js).join(','));
    check('冷开背面网络中没有正面专用脚本 front.js',
      !page.net.some((r) => r.url.endsWith('front.js')));
    check('冷开背面脚本正文 <= 16 KiB', bytes(js) <= 16 * K, bytes(js) + ' B');
    check('冷开背面脚本正文恰为 16 KiB', bytes(js) === 16 * K, bytes(js) + ' B');
    const snap = await page.evalJs('JSON.stringify(__app.snapshot())').then(JSON.parse);
    check('冷开背面直接显示背面版式', snap.domView === 'back' && snap.backSurfaceInDom && !snap.frontSurfaceInDom);
    check('冷开背面标尺存在', snap.rulerCount === 1, 'rulerCount=' + snap.rulerCount);
    await page.close();
  }

  // ---------- T2 公开样例：背面开关7 → 套印 → 返回背面，仍是7 ----------
  {
    const page = await newPage();
    await page.navigate('#/back');
    await page.evalJs(`__app.setSwitch('back', 7)`);
    const v7 = await page.evalJs(`__app.snapshot().pressed('back')`);
    check('样例前置：背面开关当前值为 7', v7 === 7, 'pressed=' + v7);

    await page.evalJs(`__app.go('overlay')`);
    await page.evalJs('__app.whenReady()');
    const snap = await page.evalJs('JSON.stringify(__app.snapshot())').then(JSON.parse);
    check('进入套印：两面并排且开关只读', snap.domView === 'overlay' && snap.rulerCount === 2);
    const overlayNet = jsUrls(page.net);
    check('套印补下 front.js（back/ruler 走缓存不重复传输）',
      overlayNet.some((r) => r.url.endsWith('front.js')));

    await page.evalJs('__app.back()');
    await page.waitView('back');
    const snap2 = await page.evalJs('JSON.stringify(__app.snapshot())').then(JSON.parse);
    check('返回历史位置后仍在背面', snap2.domView === 'back' && snap2.hash === '#/back');
    const after = await page.evalJs(`__app.snapshot().pressed('back')`);
    check('返回历史位置后背面开关仍为 7（公开样例期望）', after === 7, 'pressed=' + after);

    const all = jsUrls(page.net);
    check('往返三种视图脚本正文总量 <= 28 KiB', bytes(all) <= 28 * K, bytes(all) + ' B');
    check('往返三种视图脚本正文恰为 28 KiB（12+12+4）', bytes(all) === 28 * K, bytes(all) + ' B');
    check('每个模块只传输一次（模块缓存去重）',
      new Set(all.map((r) => r.url)).size === all.length, all.length + ' 个响应');
    await page.close();
  }

  // ---------- T3 返回背面不闪正面标尺：事件序列全程无 front 渲染 ----------
  {
    const page = await newPage();
    await page.navigate('#/back');
    await page.evalJs(`__app.go('overlay')`);
    await page.evalJs('__app.whenReady()');
    await page.evalJs('__app.back()');
    await page.waitView('back');
    const logs = await page.evalJs('JSON.stringify(__app.log())').then(JSON.parse);
    const frontRenderDuringBack = logs.some((e) => e.type === 'rendered:front');
    check('整个 back→overlay→back 过程从未渲染过正面版式', !frontRenderDuringBack);
    const idxOverlay = logs.findIndex((e) => e.type === 'rendered:overlay');
    const tail = logs.slice(idxOverlay);
    check('套印之后的返回序列只出现 back 路由与渲染',
      tail.every((e) => !e.type.includes('front')) && tail.some((e) => e.type === 'rendered:back'));
    const dom = await page.evalJs('JSON.stringify({f:__app.snapshot().frontSurfaceInDom, b:__app.snapshot().backSurfaceInDom, v:__app.snapshot().domView})').then(JSON.parse);
    check('返回背面后 DOM 中无正面表面残留', dom.f === false && dom.b === true && dom.v === 'back');
    await page.close();
  }

  // ---------- T4 每个历史位置独立保存版式与开关值 ----------
  {
    const page = await newPage();
    await page.navigate('#/front');
    await page.evalJs(`__app.setSwitch('front', 3)`);
    await page.evalJs(`__app.go('back')`);
    await page.evalJs('__app.whenReady()');
    await page.evalJs(`__app.setSwitch('back', 8)`);
    await page.evalJs(`__app.back()`);
    await page.waitView('front');
    const frontBack = await page.evalJs(`JSON.stringify({v:__app.snapshot().domView, f:__app.snapshot().pressed('front'), b:__app.snapshot().pressed('back')})`).then(JSON.parse);
    check('后退到正面位置：显示正面版式且正面开关为 3', frontBack.v === 'front' && frontBack.f === 3, JSON.stringify(frontBack));
    await page.evalJs(`__app.forward()`);
    await page.waitView('back');
    const backFwd = await page.evalJs(`JSON.stringify({v:__app.snapshot().domView, b:__app.snapshot().pressed('back')})`).then(JSON.parse);
    check('前进到背面位置：显示背面版式且背面开关为 8', backFwd.v === 'back' && backFwd.b === 8, JSON.stringify(backFwd));
    await page.close();
  }

  // ---------- T5 边界：未知片段规范化为正面；手工改片段被采纳 ----------
  {
    const page = await newPage();
    await page.navigate('#/does-not-exist');
    let snap = await page.evalJs('JSON.stringify(__app.snapshot())').then(JSON.parse);
    check('未知地址片段回退到正面视图', snap.hash === '#/front' && snap.domView === 'front');

    await page.evalJs(`location.hash = '#/back'`);
    await page.evalJs('__app.whenReady()').catch(() => {});
    for (let i = 0; i < 50; i++) {
      snap = await page.evalJs('JSON.stringify(__app.snapshot())').then(JSON.parse);
      if (snap.domView === 'back') break;
      await new Promise((r) => setTimeout(r, 50));
    }
    check('手工改写地址片段后采纳为背面历史位置', snap.hash === '#/back' && snap.domView === 'back');
    await page.close();
  }

  // ---------- T6 边界：快速连续切换不串视图（seq 竞态保护） ----------
  {
    const page = await newPage();
    await page.navigate('#/front');
    await page.evalJs(`Promise.all([__app.go('back'), __app.go('overlay'), __app.go('back')]); __app.whenReady()`);
    const snap = await page.evalJs('JSON.stringify(__app.snapshot())').then(JSON.parse);
    check('快速连切三次后稳定停在最后请求的背面', snap.domView === 'back' && snap.hash === '#/back');
    check('稳定后无残留正面表面、恰有一个标尺', !snap.frontSurfaceInDom && snap.rulerCount === 1);
    await page.close();
  }

  // ---------- T7 冷开套印：两面并排，补载全部三个模块 ----------
  {
    const page = await newPage();
    await page.navigate('#/overlay');
    const js = jsUrls(page.net);
    check('冷开套印加载全部三个脚本模块',
      JSON.stringify(names(js)) === JSON.stringify(['back.js', 'front.js', 'ruler.js']), names(js).join(','));
    check('冷开套印脚本总量 28 KiB', bytes(js) === 28 * K, bytes(js) + ' B');
    const snap = await page.evalJs('JSON.stringify(__app.snapshot())').then(JSON.parse);
    check('套印 DOM 同时含正面与背面表面、两条标尺',
      snap.frontSurfaceInDom && snap.backSurfaceInDom && snap.rulerCount === 2);
    const disabled = await page.evalJs(`[...document.querySelectorAll('.switch-btn')].every(b => b.disabled)`);
    check('套印为只读对照，开关禁用', disabled === true);
    await page.close();
  }
} finally {
  chrome.kill();
  await rm(profile, { recursive: true, force: true });
  server.close();
}

const passed = results.filter((r) => r.pass).length;
console.log(`\n${passed}/${results.length} 项通过`);
process.exit(passed === results.length ? 0 : 1);

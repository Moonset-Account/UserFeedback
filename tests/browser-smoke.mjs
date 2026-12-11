/**
 * browser-smoke.mjs —— 真实浏览器端到端冒烟（零第三方依赖）。
 *
 * 自动：
 *  - 在随机端口启动本工作区静态服务；
 *  - 探测本机 Chrome / Chromium / Edge 并以无头模式启动，经 CDP 驱动；
 *  - 打开读者旧版/新版，断言 window.__READER_AUDIT__.privateResourceCount === 0，
 *    且页面内位置查询列12 分别得到 折页 / 印章；
 *  - 打开 console.html?autoplay=replay，读取 window.__CONSOLE_REPORT__，
 *    断言 37 行、8192 B、2 次资料响应、全部不变量通过；
 *  - 在 Network 域统计控制台会话对 /private/ 的请求恰为两个 URL 各一次；
 *  - 调用 window.DiagConsole.ingest 验证实时三元组投递与坏输入；
 *  - 打开 tests/browser-tests.html，确认浏览器断言页全部通过。
 *
 * 运行：npm run browser:tests   （需要本机有 Chrome 系浏览器；找不到时打印 SKIP 并以 0 退出）
 */
import { spawn } from 'node:child_process';
import { existsSync, mkdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createStaticServer, ROOT } from '../scripts/serve.mjs';

const HERE = dirname(fileURLToPath(import.meta.url));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const results = [];
function check(name, cond, detail = '') {
  results.push({ name, pass: Boolean(cond), detail: String(detail ?? '') });
  console.log(`${cond ? 'PASS' : 'FAIL'}  [browser] ${name}${detail ? ` — ${detail}` : ''}`);
}

function findChrome() {
  if (process.env.CHROME_BIN && existsSync(process.env.CHROME_BIN)) return process.env.CHROME_BIN;
  const candidates = [
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    '/Applications/Google Chrome Canary.app/Contents/MacOS/Google Chrome Canary',
    '/usr/bin/google-chrome',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
  ];
  return candidates.find((p) => existsSync(p)) ?? null;
}

async function waitForDevTools(port, timeoutMs = 15000) {
  const deadline = Date.now() + timeoutMs;
  let lastErr = '';
  while (Date.now() < deadline) {
    try {
      const res = await fetch(`http://127.0.0.1:${port}/json/version`);
      if (res.ok) return await res.json();
    } catch (err) { lastErr = err.message; }
    await sleep(200);
  }
  throw new Error(`DevTools endpoint not ready: ${lastErr}`);
}

class CdpClient {
  constructor(wsUrl) {
    this.ws = new WebSocket(wsUrl);
    this.nextId = 1;
    this.pending = new Map();
    this.eventHandlers = [];
    this.ready = new Promise((resolve, reject) => {
      this.ws.addEventListener('open', () => resolve());
      this.ws.addEventListener('error', (e) => reject(new Error(`WebSocket error: ${e.message ?? 'unknown'}`)));
    });
    this.ws.addEventListener('message', (ev) => {
      const msg = JSON.parse(typeof ev.data === 'string' ? ev.data : new TextDecoder().decode(ev.data));
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) reject(new Error(`${msg.error.message} (${msg.error.code})`));
        else resolve(msg.result);
      } else if (msg.method) {
        for (const h of this.eventHandlers) h(msg);
      }
    });
  }
  async connect() { await this.ready; }
  send(method, params = {}) {
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }
  onEvent(handler) { this.eventHandlers.push(handler); }
  async eval(expression) {
    const r = await this.send('Runtime.evaluate', {
      expression, returnByValue: true, awaitPromise: true,
    });
    if (r.exceptionDetails) {
      throw new Error(`Runtime.evaluate exception: ${JSON.stringify(r.exceptionDetails.exception?.description ?? r.exceptionDetails.text)}`);
    }
    return r.result?.value;
  }
  close() { try { this.ws.close(); } catch { /* noop */ } }
}

async function newTargetCdp(devtoolsPort) {
  // 新版 Chrome 对 /json/new 要求 PUT；失败再试 GET。
  let target;
  for (const method of ['PUT', 'GET']) {
    try {
      const res = await fetch(`http://127.0.0.1:${devtoolsPort}/json/new?about:blank`, { method });
      if (res.ok) { target = await res.json(); break; }
    } catch { /* try next */ }
  }
  if (!target?.webSocketDebuggerUrl) {
    const list = await (await fetch(`http://127.0.0.1:${devtoolsPort}/json/list`)).json();
    target = list.find((t) => t.type === 'page');
  }
  if (!target?.webSocketDebuggerUrl) throw new Error('无法创建/找到浏览器目标');
  const cdp = new CdpClient(target.webSocketDebuggerUrl);
  await cdp.connect();
  await cdp.send('Page.enable');
  await cdp.send('Runtime.enable');
  await cdp.send('Network.enable');
  return cdp;
}

async function navigate(cdp, url, waitMs = 800) {
  const privateUrls = [];
  const handler = (msg) => {
    if (msg.method === 'Network.requestWillBeSent') {
      const u = msg.params.request.url;
      if (u.includes('/private/')) privateUrls.push(u);
    }
  };
  cdp.onEvent(handler);
  await cdp.send('Page.navigate', { url });
  await sleep(waitMs);
  return { privateUrls, detach: () => { cdp.eventHandlers.splice(cdp.eventHandlers.indexOf(handler), 1); } };
}

async function pollValue(cdp, expression, { timeoutMs = 20000, intervalMs = 300, until } = {}) {
  const deadline = Date.now() + timeoutMs;
  let last;
  while (Date.now() < deadline) {
    last = await cdp.eval(expression);
    if (until ? until(last) : last != null && last !== 'undefined') return last;
    await sleep(intervalMs);
  }
  return last;
}

async function main() {
  const chromeBin = findChrome();
  if (!chromeBin) {
    console.log('SKIP: 未找到 Chrome/Chromium/Edge（可设置 CHROME_BIN）。Node 核验仍由 `npm run verify` 覆盖。');
    return 0;
  }
  console.log(`使用浏览器：${chromeBin}`);

  const server = createStaticServer(ROOT);
  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', resolve);
  });
  const port = server.address().port;
  const base = `http://127.0.0.1:${port}`;

  const profileDir = join(ROOT, '.tmp', 'chrome-smoke-profile');
  mkdirSync(profileDir, { recursive: true });
  const chrome = spawn(chromeBin, [
    '--headless=new',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--remote-debugging-address=127.0.0.1',
    '--remote-debugging-port=0',
    '--remote-allow-origins=*',
    `--user-data-dir=${profileDir}`,
    'about:blank',
  ], { stdio: ['ignore', 'pipe', 'pipe'], detached: true });
  chrome.on('error', (err) => { console.error('Chrome spawn error:', err.message); });

  let devtoolsWs = '';
  let devtoolsPort = 0;
  chrome.stderr.on('data', (chunk) => {
    const text = chunk.toString();
    const m = /DevTools listening on ws:\/\/127\.0\.0\.1:(\d+)\//.exec(text);
    if (m) { devtoolsPort = Number(m[1]); devtoolsWs = `ws://127.0.0.1:${devtoolsPort}/devtools/browser`; }
  });
  chrome.stdout.on('data', () => { /* 忽略 */ });

  let cdp = null;
  let exitCode = 0;
  try {
    // 等待 stderr 给出调试端口，再轮询 version 端点。
    const deadline = Date.now() + 15000;
    while (!devtoolsPort && Date.now() < deadline) await sleep(100);
    if (!devtoolsPort) throw new Error('Chrome 未输出 DevTools 端口');
    await waitForDevTools(devtoolsPort);
    cdp = await newTargetCdp(devtoolsPort);

    // ---- 读者·旧版 ----
    {
      const nav = await navigate(cdp, `${base}/reader.html?release=old`, 1200);
      const audit = await cdp.eval('JSON.stringify(window.__READER_AUDIT__ ?? null)');
      const a = JSON.parse(audit);
      check('读者旧版：__READER_AUDIT__ 已生成且 /private/ 响应数为 0', a && a.privateResourceCount === 0,
        `count=${a?.privateResourceCount} urls=${JSON.stringify(a?.privateUrls)}`);
      check('读者旧版：CDP Network 未观察到 /private/ 请求', nav.privateUrls.length === 0, JSON.stringify(nav.privateUrls));
      const lookup12 = await cdp.eval('window.ReaderApp.lookup(12).verdict');
      check('读者旧版：页面查询列12 = 折页', lookup12 === '折页', `actual=${lookup12}`);
      const lookup3 = await cdp.eval('window.ReaderApp.lookup(3).verdict');
      check('读者旧版：页面查询列3 = 无源', lookup3 === '无源', `actual=${lookup3}`);
      const cells = await cdp.eval('document.querySelectorAll("#ruler .col-cell").length');
      check('读者旧版：列标尺渲染 31 个列单元（0–30）', cells === 31, `cells=${cells}`);
      nav.detach();
    }

    // ---- 读者·新版 ----
    {
      const nav = await navigate(cdp, `${base}/reader.html?release=new`, 1200);
      const audit = JSON.parse(await cdp.eval('JSON.stringify(window.__READER_AUDIT__ ?? null)'));
      check('读者新版：/private/ 响应数为 0', audit && audit.privateResourceCount === 0,
        `count=${audit?.privateResourceCount}`);
      check('读者新版：CDP Network 未观察到 /private/ 请求', nav.privateUrls.length === 0, JSON.stringify(nav.privateUrls));
      const lookup12 = await cdp.eval('window.ReaderApp.lookup(12).verdict');
      check('读者新版：页面查询列12 = 印章（与旧版区分）', lookup12 === '印章', `actual=${lookup12}`);
      nav.detach();
    }

    // ---- 诊断台自动回放 ----
    {
      const nav = await navigate(cdp, `${base}/console.html?autoplay=replay`, 500);
      const reportJson = await pollValue(cdp,
        'window.__CONSOLE_REPORT__ ? JSON.stringify(window.__CONSOLE_REPORT__) : "pending"',
        { until: (v) => v && v !== 'pending' && !String(v).includes('"error"') });
      const report = JSON.parse(reportJson);
      check('诊断台回放：报告生成且无异常', report && !report.error, report?.error ?? '');
      check('诊断台回放：37 行', report?.alertCount === 37, `alertCount=${report?.alertCount}`);
      check('诊断台回放：私有资料响应 2 次、正文 8192 B',
        report?.metrics?.loaderCalls === 2 && report?.metrics?.totalBytes === 8192,
        `metrics=${JSON.stringify(report?.metrics ?? {})}`);
      const arrivalList = report?.metrics?.arrivals ?? [];
      const arrivalKeys = arrivalList.map((a) => a.key).sort().join(',');
      const observedOrder = arrivalList.map((a) => a.key).join('→');
      check(`诊断台回放：old/new 两版资料各到达一次（本次模拟延迟观测顺序 ${observedOrder}；严格“旧晚到→新先到”顺序由 Node E2E 确定性断言）`,
        arrivalList.length === 2 && arrivalKeys === 'new,old',
        JSON.stringify(arrivalList));
      check('诊断台回放：全部不变量检查通过', Array.isArray(report?.checks) && report.checks.length >= 5 && report.checks.every((c) => c.pass),
        `failed=${JSON.stringify((report?.checks ?? []).filter((c) => !c.pass))}`);
      const proj = Object.fromEntries((report?.projection ?? []).map((r) => [r.alertId, r]));
      check('诊断台回放：A03 旧列12=折页 / A02 新列12=印章 / A01 列3=无源 / A37=页尾',
        proj.A03?.verdict === '折页' && proj.A02?.verdict === '印章' &&
        proj.A01?.verdict === '无源' && proj.A37?.verdict === '页尾',
        `A01=${proj.A01?.verdict} A02=${proj.A02?.verdict} A03=${proj.A03?.verdict} A37=${proj.A37?.verdict}`);
      await sleep(500); // 等资源计时/事件收尾
      const privReqs = [...new Set(nav.privateUrls)];
      check('诊断台会话：Network 中 /private/ 请求恰为 old/new 两个 URL',
        privReqs.length === 2 && privReqs.some((u) => u.endsWith('/private/old-main.sym')) &&
        privReqs.some((u) => u.endsWith('/private/new-main.sym')),
        JSON.stringify(privReqs));
      nav.detach();

      // ---- 实时三元组 API ----
      const liveOld = await cdp.eval('window.DiagConsole.ingest({release:"old",package:"main",position:{row:3,column:12}}).verdict');
      check('实时投递：旧版 {行3,列12} → 折页', liveOld === '折页', `actual=${liveOld}`);
      const liveNew = await cdp.eval('window.DiagConsole.ingest({release:"new",package:"main",column:12}).verdict');
      check('实时投递：新版 列12 → 印章', liveNew === '印章', `actual=${liveNew}`);
      const liveBad = await cdp.eval('window.DiagConsole.ingest({release:"x",package:"main",column:12}).status');
      check('实时投递：未知发布号 → invalid（不抛异常）', liveBad === 'invalid', `actual=${liveBad}`);

      // 同源 postMessage 浏览器产出入口
      const pmVerdict = await cdp.eval(`new Promise((resolve) => {
        const h = (ev) => {
          if (ev.data && ev.data.type === 'alert-routed') {
            window.removeEventListener('message', h);
            resolve(ev.data.verdict);
          }
        };
        window.addEventListener('message', h);
        window.postMessage({ alert: { release: 'old', package: 'main', position: 30 } }, window.location.origin);
        setTimeout(() => resolve('TIMEOUT'), 2000);
      })`);
      check('postMessage 同源投递：旧版列30 → 页尾并收到 alert-routed 回包', pmVerdict === '页尾', `actual=${pmVerdict}`);
    }

    // ---- 浏览器自测页 ----
    {
      const nav = await navigate(cdp, `${base}/tests/browser-tests.html`, 500);
      const done = await pollValue(cdp,
        'window.__BROWSER_TESTS__ ? JSON.stringify(window.__BROWSER_TESTS__) : "pending"',
        { until: (v) => { try { const o = JSON.parse(v); return o.finished === true; } catch { return false; } } });
      const bt = JSON.parse(done);
      const btFailures = await cdp.eval(
        'JSON.stringify((window.__BROWSER_TESTS__?.results ?? []).filter((r) => !r.pass).map((r) => ({ name: r.name, detail: r.detail })))',
      );
      check('浏览器自测页：全部断言通过', bt.finished && bt.failed === 0,
        `passed=${bt.passed}/${bt.total} failed=${bt.failed}${bt.failed ? ` | failures=${btFailures}` : ''}`);
      check('浏览器自测页：未请求任何 /private/ 资料', nav.privateUrls.length === 0, JSON.stringify(nav.privateUrls));
      nav.detach();
    }
  } catch (err) {
    check('浏览器冒烟执行无异常', false, err?.stack ?? String(err));
    exitCode = 1;
  } finally {
    cdp?.close();
    // 杀整个进程组，避免 Chrome helper 残留占用专用 profile / CPU。
    try { process.kill(-chrome.pid, 'SIGTERM'); } catch { try { chrome.kill('SIGTERM'); } catch { /* noop */ } }
    await sleep(300);
    try { process.kill(-chrome.pid, 'SIGKILL'); } catch { try { chrome.kill('SIGKILL'); } catch { /* noop */ } }
    server.close();
  }

  const failed = results.filter((r) => !r.pass).length;
  console.log(`\n=== 浏览器冒烟汇总：${results.length - failed}/${results.length} 通过 ===`);
  if (failed > 0) {
    for (const r of results.filter((x) => !x.pass)) console.log(`  - ${r.name}（${r.detail}）`);
    console.log('BROWSER_SMOKE_FAILED');
    exitCode = 1;
  } else {
    console.log('BROWSER_SMOKE_PASSED');
  }
  process.exit(exitCode);
}

main().catch((err) => {
  console.error('browser-smoke fatal:', err);
  process.exit(1);
});

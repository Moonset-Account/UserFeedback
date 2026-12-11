// 真实浏览器核验（零第三方依赖）：通过 Chrome DevTools Protocol 驱动本机无头 Chrome：
//   1) 打开 tests.html，等待 window.__TEST_RESULTS__，断言 23/23（含 WeakRef+gc 回收）；
//   2) 打开 index.html，等待样例自动核验，再真实点击/调用两轮帧界演示（含 requestAnimationFrame），
//      读取 window.__TWO_ROUNDS_RESULT__ 与 DOM / performance 计数断言契约。
// 用法：node scripts/headless-verify.mjs [baseUrl]
// 找不到 Chrome 时退出码 2；无全局 WebSocket 的旧 Node 回退到 --dump-dom 静态抓取。
import { spawn, execFile } from 'node:child_process';
import { mkdtempSync, rmSync, readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { promisify } from 'node:util';

const execFileP = promisify(execFile);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const base = (process.argv[2] || process.env.BASE_URL || 'http://127.0.0.1:8123').replace(/\/$/, '');
const EXPECTED_TOTAL = 23;

const CHROME_CANDIDATES = [
  process.env.CHROME_BIN,
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
  '/usr/bin/google-chrome',
  '/usr/bin/google-chrome-stable',
  '/usr/bin/chromium',
  '/usr/bin/chromium-browser',
].filter(Boolean);

async function findChrome() {
  for (const bin of CHROME_CANDIDATES) {
    try {
      await execFileP(bin, ['--version'], { timeout: 5000 });
      return bin;
    } catch {
      // 下一个候选
    }
  }
  return null;
}

let failures = 0;
function check(name, cond, detail = '') {
  console.log(`${cond ? 'PASS' : 'FAIL'}  ${name}${detail ? `  — ${detail}` : ''}`);
  if (!cond) failures += 1;
}

/* ───────────────────────── CDP 最小客户端 ───────────────────────── */

class CDP {
  constructor(ws) {
    this.ws = ws;
    this.nextId = 0;
    this.pending = new Map();
    this.eventHandlers = new Set();
    ws.onmessage = (ev) => {
      let msg;
      try {
        msg = JSON.parse(typeof ev.data === 'string' ? ev.data : ev.data.toString());
      } catch {
        return;
      }
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) reject(new Error(`${msg.method || 'CDP'}: ${msg.error.message}`));
        else resolve(msg.result);
      } else if (msg.method) {
        for (const h of this.eventHandlers) {
          try {
            h(msg);
          } catch {
            /* handler 异常不影响连接 */
          }
        }
      }
    };
  }

  send(method, params = {}) {
    const id = ++this.nextId;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }

  onEvent(handler) {
    this.eventHandlers.add(handler);
  }

  close() {
    try {
      this.ws.close();
    } catch {
      /* noop */
    }
  }
}

async function launchChromeCDP(chrome) {
  const profileDir = mkdtempSync(join(tmpdir(), 'exposure-lab-cdp-'));
  const proc = spawn(
    chrome,
    [
      '--headless=new',
      '--disable-gpu',
      '--no-first-run',
      '--no-default-browser-check',
      '--disable-extensions',
      '--remote-debugging-port=0',
      '--remote-allow-origins=*',
      '--js-flags=--expose-gc',
      `--user-data-dir=${profileDir}`,
      'about:blank',
    ],
    { stdio: ['ignore', 'pipe', 'pipe'] },
  );
  let stderr = '';
  proc.stderr.on('data', (d) => {
    stderr += d.toString();
  });

  const portFile = join(profileDir, 'DevToolsActivePort');
  let port = 0;
  const deadline = Date.now() + 20000;
  while (Date.now() < deadline && !port) {
    try {
      const txt = readFileSync(portFile, 'utf8');
      port = Number(txt.split('\n')[0].trim());
    } catch {
      await sleep(150);
    }
  }
  if (!port) {
    proc.kill();
    rmSync(profileDir, { recursive: true, force: true });
    throw new Error(`Chrome 远程调试端口未就绪。stderr: ${stderr.slice(-800)}`);
  }

  const listDeadline = Date.now() + 10000;
  let target = null;
  while (Date.now() < listDeadline && !target) {
    try {
      const list = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
      target = list.find((t) => t.type === 'page' && t.webSocketDebuggerUrl) || list.find((t) => t.webSocketDebuggerUrl);
    } catch {
      await sleep(200);
    }
  }
  if (!target) {
    proc.kill();
    rmSync(profileDir, { recursive: true, force: true });
    throw new Error('未找到 Chrome page target');
  }

  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    ws.onopen = resolve;
    ws.onerror = () => reject(new Error('CDP WebSocket 连接失败'));
  });
  const cdp = new CDP(ws);

  return {
    cdp,
    async dispose() {
      cdp.close();
      proc.kill('SIGTERM');
      await sleep(200);
      rmSync(profileDir, { recursive: true, force: true });
    },
    pageErrors: [],
  };
}

async function navigate(cdp, url) {
  await cdp.send('Page.enable');
  await cdp.send('Runtime.enable');
  await cdp.send('Log.enable').catch(() => {});
  const loaded = new Promise((resolve) => {
    const handler = (msg) => {
      if (msg.method === 'Page.loadEventFired') {
        cdp.eventHandlers.delete(handler);
        resolve();
      }
    };
    cdp.onEvent(handler);
  });
  await cdp.send('Page.navigate', { url });
  await Promise.race([loaded, sleep(15000)]);
}

async function evaluate(cdp, expression, { awaitPromise = true, timeout = 30000 } = {}) {
  const result = await cdp.send('Runtime.evaluate', {
    expression,
    awaitPromise,
    returnByValue: true,
    timeout,
  });
  if (result.exceptionDetails) {
    const desc = result.exceptionDetails.exception?.description || result.exceptionDetails.text;
    throw new Error(`页面执行异常: ${desc}`);
  }
  return result.result?.value;
}

async function waitForValue(cdp, expression, { timeout = 30000, interval = 300 } = {}) {
  const deadline = Date.now() + timeout;
  let lastError;
  while (Date.now() < deadline) {
    try {
      const value = await evaluate(cdp, expression, { awaitPromise: false });
      if (value) return value;
    } catch (err) {
      lastError = err;
    }
    await sleep(interval);
  }
  throw new Error(`等待超时: ${expression}${lastError ? `（${lastError.message}）` : ''}`);
}

/* ───────────────────────── dump-dom 回退（无 WebSocket 时） ───────────────────────── */

async function dumpDomFallback(chrome, url) {
  const profileDir = mkdtempSync(join(tmpdir(), 'exposure-lab-chrome-'));
  try {
    const { stdout } = await execFileP(
      chrome,
      [
        '--headless=new', '--disable-gpu', '--no-first-run', '--js-flags=--expose-gc',
        `--user-data-dir=${profileDir}`, '--virtual-time-budget=15000', '--dump-dom', url,
      ],
      { timeout: 90000, maxBuffer: 64 * 1024 * 1024 },
    );
    return stdout;
  } finally {
    rmSync(profileDir, { recursive: true, force: true });
  }
}

function extractJsonScript(dom, id) {
  const m = dom.match(new RegExp(`<script[^>]*id="${id}"[^>]*>([\\s\\S]*?)</script>`));
  return m ? m[1] : null;
}

/** 可选截图（设置 SHOT_DIR 时），仅用于人工视觉复核，失败不影响核验结论。 */
async function maybeShot(cdp, name) {
  const dir = process.env.SHOT_DIR;
  if (!dir) return;
  try {
    const metrics = await cdp.send('Page.getLayoutMetrics');
    const size = metrics.cssContentSize || metrics.contentSize || { width: 1280, height: 900 };
    const { data } = await cdp.send('Page.captureScreenshot', {
      format: 'png',
      captureBeyondViewport: true,
      clip: { x: 0, y: 0, width: Math.ceil(size.width), height: Math.ceil(size.height), scale: 1 },
    });
    mkdirSync(dir, { recursive: true });
    const file = join(dir, `${name}.png`);
    writeFileSync(file, Buffer.from(data, 'base64'));
    console.log(`截图已保存：${file}（${Math.ceil(size.width)}x${Math.ceil(size.height)}）`);
  } catch (err) {
    console.log(`截图失败（不影响核验）：${err?.message ?? err}`);
  }
}

/* ───────────────────────── 主流程 ───────────────────────── */

const chrome = await findChrome();
if (!chrome) {
  console.error('未找到 Chrome/Chromium（可设置 CHROME_BIN）。请改用浏览器手动打开 tests.html 核验。');
  process.exit(2);
}
console.log(`使用浏览器：${chrome}`);
console.log(`目标服务：${base}\n`);

if (typeof WebSocket === 'undefined') {
  console.log('当前 Node 无全局 WebSocket，使用 --dump-dom 回退模式（两轮交互需手动核验）。');
  const testsDom = await dumpDomFallback(chrome, `${base}/tests.html`);
  const json = extractJsonScript(testsDom, 'test-results');
  if (json && json !== '{}') {
    const r = JSON.parse(json);
    check('测试总数为 23', r.total === EXPECTED_TOTAL, `实际 ${r.total}`);
    check('全部用例通过', r.failed === 0, `passed=${r.passed} failed=${r.failed}`);
  } else {
    check('测试结果 JSON 已写入', false);
  }
  const indexDom = await dumpDomFallback(chrome, `${base}/index.html?autorounds=1`);
  check('样例总时长渲染为 10ms', /data-total-ms="10"/.test(indexDom));
  check('汇总后残留为 0', /id="m-after"[^>]*>0</.test(indexDom));
  if (failures > 0) process.exit(1);
  console.log('\ndump-dom 回退核验完成（交互两轮请用 CDP 模式或手动点击）。');
  process.exit(0);
}

const session = await launchChromeCDP(chrome);
const { cdp } = session;

// 收集未捕获页面异常
cdp.onEvent((msg) => {
  if (msg.method === 'Runtime.exceptionThrown') {
    const d = msg.params?.exceptionDetails;
    session.pageErrors.push(d?.exception?.description || d?.text || 'unknown exception');
  }
});

try {
  // ── 1. tests.html ──
  console.log('── 1) tests.html（CDP） ──');
  await navigate(cdp, `${base}/tests.html`);
  await waitForValue(
    cdp,
    `window.__TEST_RESULTS__ && window.__TEST_RESULTS__.total === ${EXPECTED_TOTAL} ? 'ready' : null`,
    { timeout: 45000 },
  );
  const results = JSON.parse(await evaluate(cdp, 'JSON.stringify(window.__TEST_RESULTS__)'));
  check('测试总数为 23', results.total === EXPECTED_TOTAL, `实际 ${results.total}`);
  check('全部用例通过', results.failed === 0, `passed=${results.passed} failed=${results.failed}`);
  for (const r of results.results || []) {
    if (r.status !== 'pass') check(`用例通过：${r.name}`, false, r.error?.message || '未知错误');
  }
  const summaryText = await evaluate(cdp, `document.getElementById('test-summary').textContent`);
  check('页面摘要显示全部通过', String(summaryText).includes('全部通过'), String(summaryText).trim());
  const gcCase = (results.results || []).find((r) => r.name.includes('WeakRef'));
  check(
    'WeakRef 回收用例在真实 Chrome+gc 下通过',
    gcCase?.status === 'pass',
    gcCase ? `status=${gcCase.status}${gcCase.error?.message ? `：${gcCase.error.message}` : ''}` : '结果中未找到该用例',
  );
  console.log('分组统计：');
  const groups = new Map();
  for (const r of results.results || []) {
    const g = groups.get(r.group) || { pass: 0, fail: 0 };
    g[r.status === 'pass' ? 'pass' : 'fail'] += 1;
    groups.set(r.group, g);
  }
  for (const [g, c] of groups) console.log(`  ${g}: ${c.pass} 通过${c.fail ? `, ${c.fail} 失败` : ''}`);
  await maybeShot(cdp, 'tests');

  // ── 2. index.html：样例自动核验 + 真实两轮帧界演示 ──
  console.log('\n── 2) index.html（CDP 交互驱动两轮 rAF 演示） ──');
  await navigate(cdp, `${base}/index.html`);
  await waitForValue(cdp, `window.__SAMPLE_RESULT__ ? 'ready' : null`, { timeout: 15000 });

  const sampleState = JSON.parse(
    await evaluate(
      cdp,
      `JSON.stringify({
        total: document.getElementById('sample-total').textContent,
        totalAttr: document.getElementById('sample-total').dataset.totalMs,
        after: document.getElementById('m-after').textContent,
        marks: document.getElementById('m-marks').textContent,
        foreign: document.getElementById('m-foreign').textContent,
        verdict: document.getElementById('sample-verdict-text').textContent,
        mode: window.__SAMPLE_RESULT__.timeline.timestampMode,
        snapshotDurations: window.__SAMPLE_RESULT__.timeline.snapshot.map((e) => e.duration),
        perfOur: performance.getEntriesByName('exposure/window').length,
        perfForeign: performance.getEntriesByName('other/window').length,
        perfMarks: performance.getEntriesByType('mark').filter(e=>/^[se]\\d+$/.test(e.name)).length
      })`,
    ),
  );
  check('样例总时长渲染为 10ms', sampleState.total === '10' && sampleState.totalAttr === '10', JSON.stringify(sampleState));
  check('真实 Chrome 使用合成时间戳选项', sampleState.mode === 'synthetic-timestamps', sampleState.mode);
  check('清理前快照时长为 7/5/2/0ms', JSON.stringify(sampleState.snapshotDurations) === JSON.stringify([7, 5, 2, 0]), JSON.stringify(sampleState.snapshotDurations));
  check('样例汇总后度量残留为 0', sampleState.after === '0');
  check('样例短标签标记残留为 0', sampleState.marks === '0');
  check('other/window 计数为 1', sampleState.foreign === '1');
  check('样例判定通过', String(sampleState.verdict).includes('核验通过'));
  check('真实 performance 中本轮通道为空', sampleState.perfOur === 0);
  check('真实 performance 中短标签标记为空', sampleState.perfMarks === 0);
  check('真实 performance 中 other/window 保留 1 条', sampleState.perfForeign === 1);

  // 真实点击按钮（走与用户一致的事件路径与 requestAnimationFrame 调度）
  await evaluate(cdp, `document.getElementById('btn-run-rounds').click(); 'clicked'`, { awaitPromise: false });
  await waitForValue(cdp, `window.__TWO_ROUNDS_RESULT__ ? 'ready' : null`, { timeout: 45000 });
  const two = JSON.parse(await evaluate(cdp, 'JSON.stringify(window.__TWO_ROUNDS_RESULT__)'));
  check('两轮演示 allOk=true', two.allOk === true, JSON.stringify({ r1ok: two.r1?.ok, r2ok: two.r2?.ok }));
  check('第一轮总时长 10ms 且残留 0', two.r1?.totalMs === 10 && two.r1.timeline.afterMeasureResidual === 0 && two.r1.timeline.afterMarkResidual === 0);
  check('第二轮总时长 13ms 且残留 0', two.r2?.totalMs === 13 && two.r2.timeline.afterMeasureResidual === 0 && two.r2.timeline.afterMarkResidual === 0);
  check('两轮 other/window 均为 1', two.r1?.timeline.foreignAfter === 1 && two.r2?.timeline.foreignAfter === 1 && two.ledger?.foreignCount === 1);

  const roundDom = JSON.parse(
    await evaluate(
      cdp,
      `JSON.stringify({
        verdict: document.getElementById('round-verdict').textContent,
        log: document.getElementById('round-log').textContent,
        r1status: document.getElementById('round-1-status').textContent,
        r2status: document.getElementById('round-2-status').textContent,
        liveOur: document.getElementById('live-our-residual').textContent,
        liveForeign: document.getElementById('live-foreign-count').textContent,
        perfOur: performance.getEntriesByName('exposure/window').length,
        perfForeign: performance.getEntriesByName('other/window').length,
        perfMarks: performance.getEntriesByType('mark').filter(e=>/^[se]\\d+$/.test(e.name)).length
      })`,
    ),
  );
  check('页面两轮结论为“两轮核验全部通过”', String(roundDom.verdict).includes('两轮核验全部通过'), String(roundDom.verdict).slice(0, 200));
  check('日志包含 FRAME 1 / 帧界 / FRAME 2', ['[FRAME 1]', '[帧界]', '[FRAME 2]'].every((t) => roundDom.log.includes(t)));
  check('两张轮次卡均为完成状态', roundDom.r1status.includes('完成') && roundDom.r2status.includes('完成'));
  check('演示后真实时间线本轮残留 0', roundDom.perfOur === 0 && roundDom.perfMarks === 0, `our=${roundDom.perfOur} marks=${roundDom.perfMarks}`);
  check('演示后 other/window 仍为 1 条', roundDom.perfForeign === 1);
  check('台账面板计数一致', roundDom.liveOur === '0' && roundDom.liveForeign === '1');
  await maybeShot(cdp, 'index');

  check('页面无未捕获 JS 异常', session.pageErrors.length === 0, session.pageErrors.join(' | ').slice(0, 500));
} catch (err) {
  failures += 1;
  console.error('CDP 核验流程异常：', err?.message ?? err);
} finally {
  await session.dispose();
}

console.log('');
if (failures > 0) {
  console.error(`无头浏览器核验失败：${failures} 项`);
  process.exit(1);
}
console.log('无头浏览器核验全部通过。');

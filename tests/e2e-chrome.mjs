/**
 * e2e-chrome.mjs —— 用本机真实 Google Chrome（headless）经 Chrome DevTools Protocol
 * 执行端到端核验，零第三方依赖（Node 24 全局 WebSocket/fetch）。
 *
 * 复现题面关键路径：
 *   冷开法语页(基线) -> 真实导航到“退回历史位置”快照(含重复 lang/空 slide/speaker/from)
 *   -> 再前进到控制台 -> history.back() 真实后退到历史快照
 *   -> 点击“重新生成”读取实时 location.href，断言公开链接
 *   -> 新标签打开公开链接，真实经历 /region/enter 302 -> landing（片段继承）
 *      -> /api/deck 第二跳
 *   -> 断言落地语言 fr、#page=6、DOM 无私有文本
 *   -> Node 侧读取两跳回执并做多形态私有标记零次扫描
 *   -> 打开浏览器自检页并读取其断言结果
 *
 * 找不到 Chrome 时以 SKIP 退出 0（单元/集成测试仍覆盖真实 HTTP 链路）。
 * 运行：npm run test:e2e
 */
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { startServer } from '../server/local-server.mjs';
import { secretMarkers, CANONICAL_SHARED_QUERY } from '../shared/fixtures.mjs';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const WORKSPACE_ROOT = path.resolve(__dirname, '..');
const E2E_LOGS_ROOT = path.join(WORKSPACE_ROOT, 'logs', 'e2e');
const RUNTIME_DIR = path.join(WORKSPACE_ROOT, '.runtime');

const CANONICAL_HISTORY_PATH =
  '/web/viewer.html?lang=en&lang=fr&slide=2&slide=&slide=6' +
  '&speaker=' + encodeURIComponent('席主·沈砚（内部席位） speaker_shenyan_internal_7Q2') +
  '&from=' + encodeURIComponent('https://internal-seat.invalid/chair/shenyan/deck-42') +
  '#page=6';
const COLD_FRENCH_PATH = '/web/viewer.html?lang=fr&slide=1#page=1';
const PUBLIC_PATH = `/region/enter?${CANONICAL_SHARED_QUERY}#page=6`;
const EXPECTED_FINAL_PATH = `/web/landing.html?${CANONICAL_SHARED_QUERY}#page=6`;

function findChrome() {
  if (process.env.CHROME_BIN && fs.existsSync(process.env.CHROME_BIN)) return process.env.CHROME_BIN;
  const candidates = [
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    '/usr/bin/google-chrome',
    '/usr/bin/google-chrome-stable',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
    '/opt/google/chrome/chrome',
  ];
  return candidates.find((p) => { try { return fs.statSync(p).isFile(); } catch { return false; } }) || null;
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function waitFor(fn, { timeout = 15000, interval = 120, label = 'condition' } = {}) {
  const deadline = Date.now() + timeout;
  let lastErr;
  while (Date.now() < deadline) {
    try {
      const v = await fn();
      if (v) return v;
    } catch (err) { lastErr = err; }
    await sleep(interval);
  }
  throw new Error(`等待超时：${label}${lastErr ? `（最后错误：${lastErr.message}）` : ''}`);
}

/** 最小 CDP 客户端（flatten 会话）。 */
class CDPClient {
  constructor(wsUrl) {
    this.wsUrl = wsUrl;
    this.ws = null;
    this.nextId = 1;
    this.pending = new Map();
    this.onEvent = null;
  }

  connect() {
    return new Promise((resolve, reject) => {
      const ws = new WebSocket(this.wsUrl);
      this.ws = ws;
      const timer = setTimeout(() => reject(new Error('CDP WebSocket 连接超时')), 15000);
      ws.addEventListener('open', () => { clearTimeout(timer); resolve(); });
      ws.addEventListener('error', (e) => { clearTimeout(timer); reject(new Error('CDP WebSocket 错误')); });
      ws.addEventListener('message', (ev) => {
        let msg;
        try { msg = JSON.parse(typeof ev.data === 'string' ? ev.data : ev.data.toString()); } catch { return; }
        if (msg.id && this.pending.has(msg.id)) {
          const entry = this.pending.get(msg.id);
          this.pending.delete(msg.id);
          clearTimeout(entry.timer);
          if (msg.error) entry.reject(new Error(`CDP ${msg.method || ''} 错误: ${JSON.stringify(msg.error)}`));
          else entry.resolve(msg.result);
        } else if (msg.method && typeof this.onEvent === 'function') {
          this.onEvent(msg);
        }
      });
    });
  }

  send(method, params = {}, sessionId, { timeoutMs = 15000 } = {}) {
    const id = this.nextId++;
    const payload = { id, method, params };
    if (sessionId) payload.sessionId = sessionId;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        if (this.pending.has(id)) {
          this.pending.delete(id);
          reject(new Error(`CDP 命令超时无响应：${method}`));
        }
      }, timeoutMs);
      this.pending.set(id, {
        resolve: (v) => { clearTimeout(timer); resolve(v); },
        reject: (e) => { clearTimeout(timer); reject(e); },
      });
      this.ws.send(JSON.stringify(payload));
    });
  }

  async evaluate(sessionId, expression, { timeoutMs = 15000 } = {}) {
    const result = await this.send('Runtime.evaluate', {
      expression,
      awaitPromise: true,
      returnByValue: true,
      timeout: timeoutMs,
    }, sessionId);
    if (result.exceptionDetails) {
      const ed = result.exceptionDetails;
      throw new Error('页面脚本异常：' + (ed.exception?.description || ed.text || JSON.stringify(ed)));
    }
    return result.result?.value;
  }

  /** 关闭连接并立即了结所有待决命令（清理定时器，避免测试进程空等）。 */
  shutdown() {
    for (const [, entry] of this.pending) {
      try { entry.reject(new Error('CDP 连接已关闭')); } catch { /* ignore */ }
    }
    this.pending.clear();
    try { this.ws?.close(); } catch { /* ignore */ }
  }

  close() { this.shutdown(); }
}

function launchChrome(chromePath, profileDir) {
  fs.mkdirSync(profileDir, { recursive: true });
  const args = [
    '--headless=new',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--disable-sync',
    '--disable-component-update',
    '--disable-breakpad',
    '--no-proxy-server',
    '--remote-debugging-port=0',
    `--user-data-dir=${profileDir}`,
    'about:blank',
  ];
  const child = spawn(chromePath, args, { stdio: ['ignore', 'pipe', 'pipe'] });
  const stderrLines = [];
  let devtoolsUrl = null;
  const urlPromise = new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error('Chrome DevTools 端点等待超时。stderr 末尾：\n' + stderrLines.slice(-20).join('\n'))), 25000);
    child.stderr.on('data', (chunk) => {
      const text = chunk.toString();
      stderrLines.push(...text.split(/\r?\n/).filter(Boolean));
      const m = text.match(/DevTools listening on (ws:\/\/[^\s]+)/);
      if (m && !devtoolsUrl) {
        devtoolsUrl = m[1];
        clearTimeout(timer);
        resolve(m[1]);
      }
    });
    child.on('exit', (code, signal) => {
      clearTimeout(timer);
      if (!devtoolsUrl) reject(new Error(`Chrome 提前退出 code=${code} signal=${signal}\n` + stderrLines.slice(-30).join('\n')));
    });
  });
  return { child, urlPromise, stderrLines };
}

/** 极简断言计数。 */
const checks = [];
const t0 = Date.now();
function step(msg) { console.log(`[e2e +${((Date.now() - t0) / 1000).toFixed(1)}s] ${msg}`); }
function check(name, cond, detail = '') {
  checks.push({ name, ok: Boolean(cond), detail });
  console.log(`${cond ? 'ok' : 'not ok'} - ${name}${detail ? `  ::  ${detail}` : ''}`);
}

async function newPage(cdp, url) {
  const created = await cdp.send('Target.createTarget', { url });
  const attached = await cdp.send('Target.attachToTarget', { targetId: created.targetId, flatten: true });
  const sessionId = attached.sessionId;
  await cdp.send('Page.enable', {}, sessionId).catch(() => {});
  await cdp.send('Runtime.enable', {}, sessionId).catch(() => {});
  await cdp.send('Log.enable', {}, sessionId).catch(() => {});
  return { targetId: created.targetId, sessionId };
}

async function navigate(cdp, page, url) {
  await cdp.send('Page.navigate', { url }, page.sessionId);
}

async function waitForViewer(cdp, page, label) {
  const v = await waitFor(async () => {
    const r = await cdp.evaluate(page.sessionId, `({
      ready: !!window.__viewerReady,
      href: location.href,
      title: document.title,
    })`);
    return r && r.ready ? r : null;
  }, { timeout: 20000, interval: 150, label: `viewer ready (${label})` });
  return v;
}

async function runE2E() {
  const chromePath = findChrome();
  if (!chromePath) {
    console.log('SKIP - 未找到本机 Chrome/Chromium；单元与集成测试已覆盖真实 HTTP 两跳链路。');
    return { skipped: true, total: 0, passed: 0, failures: [] };
  }
  console.log(`使用浏览器：${chromePath}`);
  const profileDir = path.join(RUNTIME_DIR, `chrome-e2e-${process.pid}-${Date.now()}`);
  const e2eLogsDir = path.join(E2E_LOGS_ROOT, `${process.pid}-${Date.now()}`);

  const svc = await startServer({ port: 0, logsDir: e2eLogsDir, quiet: true });
  const base = svc.baseUrl;
  console.log(`本地核验服务：${base}`);
  await (await fetch(`${base}/__reset`, { method: 'POST' })).json();
  step('服务已启动并重置回执');

  const chrome = launchChrome(chromePath, profileDir);
  let cdp;
  const pages = [];
  /** @type {string[]} 浏览器侧脚本/网络错误，失败时输出 */
  const pageErrors = [];
  try {
    const wsUrl = await chrome.urlPromise;
    step(`Chrome DevTools 端点就绪：${wsUrl}`);
    cdp = new CDPClient(wsUrl);
    cdp.onEvent = (msg) => {
      try {
        if (msg.method === 'Runtime.exceptionThrown') {
          const ed = msg.params?.exceptionDetails;
          const text = ed?.exception?.description || ed?.text || JSON.stringify(ed || {});
          pageErrors.push(`exception: ${text}`);
          step(`页面异常：${text}`);
        } else if (msg.method === 'Runtime.consoleAPICalled' && msg.params?.type === 'error') {
          const text = (msg.params.args || []).map((a) => a.description || a.value || '').join(' ');
          pageErrors.push(`console.error: ${text}`);
          step(`页面 console.error：${text}`);
        } else if (msg.method === 'Log.entryAdded' && msg.params?.entry?.level === 'error') {
          const e = msg.params.entry;
          pageErrors.push(`log: ${e.source} ${e.url || ''} ${e.text}`);
          step(`浏览器日志错误：[${e.source}] ${e.text} ${e.url || ''}`);
        }
      } catch { /* 事件日志本身不得影响主流程 */ }
    };
    await cdp.connect();
    console.log('CDP 已连接。');
    step('CDP WebSocket 已连接');

    // ---------- 阶段 A：冷开法语基线 ----------
    step('创建源页面（冷开法语基线）');
    const source = await newPage(cdp, base + COLD_FRENCH_PATH);
    pages.push(source);
    await waitForViewer(cdp, source, 'cold-french');
    step('冷开法语页 viewer 就绪');
    const cold = await cdp.evaluate(source.sessionId, `(() => ({
      htmlLang: document.documentElement.lang,
      badge: document.getElementById('lang-badge').textContent,
      title: document.getElementById('deck-title').textContent,
      indicator: document.getElementById('page-indicator').textContent,
      share: document.getElementById('share-link').value,
    }))()`);
    check('冷开法语页：<html lang="fr"> 且渲染法语标题', cold.htmlLang === 'fr' && /Partage/.test(cold.title), JSON.stringify(cold));
    check('冷开法语页：页码指示器为第 1 页', /第 1 \/ 6 页/.test(cold.indicator), cold.indicator);
    check('冷开基线分享链接只含 lang=fr&slide=1 与 #page=1',
      cold.share === `${base}/region/enter?lang=fr&slide=1#page=1`, cold.share);

    // ---------- 阶段 B：真实导航到“退回历史位置”快照 ----------
    step('阶段 B：导航到含私有字段的历史位置快照');
    await navigate(cdp, source, base + CANONICAL_HISTORY_PATH);
    await waitForViewer(cdp, source, 'history-snapshot');
    step('历史快照页 viewer 就绪');
    const histLoaded = await cdp.evaluate(source.sessionId, `(() => ({
      href: location.href,
      htmlLang: document.documentElement.lang,
      badge: document.getElementById('lang-badge').textContent,
      shareOnLoad: document.getElementById('share-link').value,
      currentAddress: document.getElementById('current-address').value,
    }))()`);
    check('历史快照地址确实含重复 lang、空 slide、speaker、from 与 #page=6',
      histLoaded.href.includes('lang=en&lang=fr') &&
      histLoaded.href.includes('slide=2&slide=&slide=6') &&
      histLoaded.href.includes('speaker=') && histLoaded.href.includes('from=') &&
      histLoaded.href.endsWith('#page=6'), histLoaded.href);
    check('历史快照页自身按最后非空 lang 渲染法语（不是陈旧 en）', histLoaded.htmlLang === 'fr', histLoaded.badge);
    check('页面加载时自动生成的分享链接已最小化且指向 #page=6',
      histLoaded.shareOnLoad === `${base}${PUBLIC_PATH}`, histLoaded.shareOnLoad);
    check('自动分享链接不含任何私有标记',
      secretMarkers().every((m) => !histLoaded.shareOnLoad.includes(m)));

    // ---------- 阶段 C：前进到控制台，再真实 history.back() 退回历史位置 ----------
    step('阶段 C：前进到控制台页');
    await navigate(cdp, source, `${base}/web/index.html`);
    await waitFor(async () => cdp.evaluate(source.sessionId, `document.readyState === 'complete' && !!document.getElementById('health')`), {
      label: 'console loaded',
    });
    // 触发真实后退。不能在同一个跨导航的 Runtime.evaluate 内等待新页面：
    // 旧执行上下文随导航销毁，CDP 会返回 "Inspected target navigated or closed"。
    try {
      await cdp.evaluate(source.sessionId, `history.back()`);
    } catch (err) {
      if (!/navigated or closed|Cannot find context|Execution context was destroyed/i.test(String(err.message))) throw err;
      step('history.back() 触发后执行上下文切换（预期内）');
    }
    const backState = await waitFor(async () => {
      const r = await cdp
        .evaluate(source.sessionId, `({ href: location.href, readyState: document.readyState })`)
        .catch(() => null);
      if (r && r.href.includes('lang=en&lang=fr') && r.href.endsWith('#page=6')) return r;
      return null;
    }, { timeout: 15000, interval: 150, label: 'history.back 回到历史快照' });
    check('真实 history.back() 后回到含重复参数的历史位置',
      Boolean(backState) && backState.href.includes('lang=en&lang=fr') && backState.href.endsWith('#page=6'),
      JSON.stringify(backState));
    // 后退可能触发 bfcache 恢复或重新加载模块；确保分享面板脚本已就绪再点击。
    await waitForViewer(cdp, source, 'after-back-history');
    step('已通过真实 history.back() 回到历史位置且面板就绪');

    // 点击真实按钮，处理器从实时 location.href 重算（这是题面“退回后再分享”的动作点）。
    const shareAfterBack = await cdp.evaluate(source.sessionId, `(() => {
      document.getElementById('btn-generate').click();
      const link = document.getElementById('share-link').value;
      const viaHook = window.__viewer.getShareUrl();
      const chips = Array.from(document.querySelectorAll('#query-projection .chip')).map(c => c.textContent);
      const dropped = Array.from(document.querySelectorAll('#dropped-keys .chip')).map(c => c.textContent);
      return { link, viaHook, chips, dropped, href: location.href };
    })()`);
    check('退回后点击“重新生成”：公开链接精确等于两跳规范路径（顺序/重复/空值一致）',
      shareAfterBack.link === `${base}${PUBLIC_PATH}` && shareAfterBack.viaHook === shareAfterBack.link,
      shareAfterBack.link);
    check('投影芯片按原顺序展示 5 个许可对（含空值标记）',
      shareAfterBack.chips.length === 5 &&
      shareAfterBack.chips[0] === 'lang=en' &&
      shareAfterBack.chips[1] === 'lang=fr' &&
      shareAfterBack.chips[3].includes('∅空值'),
      JSON.stringify(shareAfterBack.chips));
    check('被剔除键仅以键名提示（speaker/from），面板不回显私有值',
      shareAfterBack.dropped.some((d) => d.includes('speaker')) &&
      shareAfterBack.dropped.some((d) => d.includes('from')) &&
      !JSON.stringify(shareAfterBack.dropped).includes('沈砚') &&
      !JSON.stringify(shareAfterBack.dropped).includes('internal-seat'),
      JSON.stringify(shareAfterBack.dropped));
    check('重算后的公开链接对全部合成私有标记零命中',
      secretMarkers().every((m) => !shareAfterBack.link.includes(m)));

    // 浏览器侧性能验证：对“含长编码私有字段的真实历史地址”重复构造完整分享链接。
    // 单次用户动作只构造一次；这里用 5000 次吞吐与单次上限给出稳定、有意义的门槛。
    const perf = await cdp.evaluate(source.sessionId, `(() => {
      const core = window.ShareCore;
      const args = { origin: location.origin, search: location.search, hash: location.hash };
      const t0 = performance.now();
      let url = '';
      for (let i = 0; i < 5000; i += 1) url = core.buildShareUrl(args);
      const totalMs = performance.now() - t0;
      const oneT0 = performance.now();
      core.buildShareUrl(args);
      const oneMs = performance.now() - oneT0;
      return { totalMs: Number(totalMs.toFixed(2)), perCallUs: Number((totalMs / 5000 * 1000).toFixed(2)), oneMs: Number(oneMs.toFixed(4)), urlLen: url.length };
    })()`);
    check('前端分享构造性能：5000 次 < 1000ms 且单次 < 20ms',
      perf.totalMs < 1000 && perf.oneMs < 20, JSON.stringify(perf));

    // ---------- 阶段 D：新标签打开公开链接，真实走两跳 ----------
    step('阶段 D：新标签打开公开链接，走 302 + /api/deck 两跳');
    const recipient = await newPage(cdp, `${base}${PUBLIC_PATH}`);
    pages.push(recipient);
    await waitFor(async () => cdp.evaluate(recipient.sessionId, `window.__LANDING_READY === true`), {
      timeout: 20000, label: 'landing ready（两跳完成）',
    });
    step('接收端落地页就绪（两跳完成）');
    const landing = await cdp.evaluate(recipient.sessionId, `(() => {
      const bodyText = document.body.innerText;
      return {
        href: location.href,
        hash: location.hash,
        pathname: location.pathname,
        search: location.search,
        htmlLang: document.documentElement.lang,
        langBadge: document.getElementById('lang-badge').textContent,
        title: document.getElementById('deck-title').textContent,
        indicator: document.getElementById('page-indicator').textContent,
        pageData: document.getElementById('page-indicator').dataset.page,
        orderedPairs: document.getElementById('ordered-pairs').textContent,
        comparison: window.__landing?.comparison || null,
        bodyText,
      };
    })()`);
    check('接收端最终 URL = 落地页 + 同一规范查询 + 继承的 #page=6',
      landing.href === `${base}${EXPECTED_FINAL_PATH}`, landing.href);
    check('片段在浏览器保留且指向原页码（hash=#page=6，指示器 data-page=6）',
      landing.hash === '#page=6' && landing.pageData === '6' && /第 6 \/ 6 页/.test(landing.indicator),
      `hash=${landing.hash} indicator=${landing.indicator} data-page=${landing.pageData}`);
    check('接收端稳定法语（未因历史首值 en 默认英文）',
      landing.htmlLang === 'fr' && /Partage/.test(landing.title) && !/Slides sharing/.test(landing.title),
      `htmlLang=${landing.htmlLang} title=${landing.title}`);
    check('落地页有序参数展示与源地址契约一致',
      landing.orderedPairs === 'lang=en  →  lang=fr  →  slide=2  →  slide=∅  →  slide=6',
      landing.orderedPairs);
    const domSecretHits = secretMarkers().filter((m) => landing.bodyText.includes(m));
    check('收件人渲染 DOM 中无私有席位名/来源地址任何形态', domSecretHits.length === 0,
      domSecretHits.length ? JSON.stringify(domSecretHits) : '0 hits');
    if (landing.comparison) {
      check('落地页回执对照：两跳 query/有序对一致且全部为许可项',
        landing.comparison.checks?.qEqual &&
        landing.comparison.checks?.pairEqual &&
        landing.comparison.checks?.matchesAddress &&
        landing.comparison.checks?.allowedOnly,
        JSON.stringify(landing.comparison.checks));
      check('落地页内隐私扫描合计 0', landing.comparison.checks?.privacyHits === 0,
        String(landing.comparison.checks?.privacyHits));
    } else {
      check('落地页回执对照数据存在', false, 'window.__landing.comparison 为空');
    }

    // ---------- 阶段 E：Node 侧独立读取回执并扫描落盘文件 ----------
    step('阶段 E：Node 侧读取回执并扫描日志');
    const receipts = await (await fetch(`${base}/__receipts`)).json();
    check('服务端恰好留下两跳回执各 1 条', receipts.region.length === 1 && receipts.deck.length === 1,
      `region=${receipts.region.length} deck=${receipts.deck.length}`);
    const [r1, r2] = [receipts.region[0], receipts.deck[0]];
    check('R1 为同源地域 302 且 Location 指向最终页规范查询',
      r1.service === 'region-gateway' && r1.status === 302 &&
      r1.location === `/web/landing.html?${CANONICAL_SHARED_QUERY}`, r1.location);
    check('R2 为下载服务 200 且生效语言 fr / slide 6',
      r2.service === 'deck-download' && r2.status === 200 && r2.effectiveLang === 'fr' && r2.effectiveSlide === 6,
      `${r2.effectiveLang}/${r2.effectiveSlide}`);
    check('两跳回执 query 逐字节相等且等于规范串',
      r1.query === CANONICAL_SHARED_QUERY && r2.query === CANONICAL_SHARED_QUERY && r1.query === r2.query,
      `R1="${r1.query}" R2="${r2.query}"`);
    const sig = (pairs) => pairs.map((p) => `${p.key}=${p.value}`).join('|');
    check('两跳有序键值对（含重复/空值）签名一致',
      sig(r1.pairs) === 'lang=en|lang=fr|slide=2|slide=|slide=6' && sig(r2.pairs) === sig(r1.pairs),
      `${sig(r1.pairs)} || ${sig(r2.pairs)}`);

    const receiptBlob = JSON.stringify(receipts);
    const receiptMarkerHits = secretMarkers().filter((m) => receiptBlob.includes(m));
    check('回执 JSON 对私有标记零命中（两个服务端合计为 0）', receiptMarkerHits.length === 0,
      receiptMarkerHits.length ? receiptMarkerHits.join(' ; ') : '0');

    const logHits = await scanLogFiles(e2eLogsDir, secretMarkers());
    check('logs/e2e 全部 JSONL（回执+访问日志）私有标记零命中', logHits.total === 0,
      JSON.stringify(logHits.counts));

    // ---------- 阶段 F：浏览器自检页 ----------
    step('阶段 F：打开浏览器自检页');
    const selfcheck = await newPage(cdp, `${base}/web/selfcheck.html`);
    pages.push(selfcheck);
    const result = await waitFor(
      async () => cdp.evaluate(selfcheck.sessionId, `window.__SELFCHECK_RESULT || null`),
      { timeout: 15000, label: 'selfcheck result' },
    );
    step(`自检页结果：${result.passed}/${result.total} 通过`);
    check(`浏览器自检页全部断言通过（${result.passed}/${result.total}）`,
      result.failed === 0 && result.total >= 10,
      result.failed ? JSON.stringify(result.results.filter((r) => !r.ok)) : '');

    check('浏览器全流程无未捕获异常 / CSP 违规 / 资源 4xx-5xx',
      pageErrors.length === 0,
      pageErrors.length ? pageErrors.slice(0, 8).join(' || ') : '0 个页面错误');

    console.log(`\nE2E 汇总：${checks.filter((c) => c.ok).length}/${checks.length} 项通过`);
    const failures = checks.filter((c) => !c.ok);
    if (failures.length) {
      console.error('失败项：\n' + failures.map((c) => ` - ${c.name} ${c.detail}`).join('\n'));
    }
    return { skipped: false, total: checks.length, passed: checks.length - failures.length, failures };
  } finally {
    // 先尽力关闭测试标签（不等待响应），再关闭 CDP 客户端以清理所有待决定时器。
    try {
      if (cdp) {
        for (const p of pages) {
          cdp.send('Target.closeTarget', { targetId: p.targetId }, undefined, { timeoutMs: 800 })
            .catch(() => {});
        }
        await sleep(200);
        cdp.shutdown();
      }
    } catch { /* 清理失败不影响测试结论 */ }
    try { chrome.child.kill('SIGTERM'); } catch {}
    // 给 Chrome 一点时间退出，避免 profile 锁残留。
    await sleep(600);
    try { chrome.child.kill('SIGKILL'); } catch {}
    try { fs.rmSync(profileDir, { recursive: true, force: true }); } catch {}
    // 强制关闭 Node fetch 遗留的 keep-alive 连接，使 server.close 立即返回。
    try { svc.server.closeAllConnections?.(); } catch {}
    await svc.close();
  }
}

async function scanLogFiles(dir, markers) {
  const counts = Object.fromEntries(markers.map((m) => [m, 0]));
  let entries = [];
  try { entries = fs.readdirSync(dir); } catch { return { total: 0, counts }; }
  for (const name of entries) {
    if (!name.endsWith('.jsonl')) continue;
    const text = fs.readFileSync(path.join(dir, name), 'utf8');
    for (const m of markers) {
      let idx = text.indexOf(m);
      while (idx !== -1) { counts[m] += 1; idx = text.indexOf(m, idx + m.length); }
    }
  }
  return { total: Object.values(counts).reduce((a, b) => a + b, 0), counts };
}

// 直接以 `node tests/e2e-chrome.mjs` 运行时执行；被 node:test 包装导入时仅导出 runE2E。
const invokedDirectly = process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (invokedDirectly) {
  runE2E()
    .then((result) => {
      if (result && result.failures && result.failures.length > 0) process.exitCode = 1;
    })
    .catch((err) => {
      console.error('E2E 运行异常：', err);
      process.exitCode = 1;
    });
}

export { runE2E };

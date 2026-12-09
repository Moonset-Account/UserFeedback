/**
 * 端到端浏览器核验（真实 Google Chrome / Chromium + CDP，零依赖）。
 *
 * 在一个冷会话（同一个页面、同一次 Chrome 进程）内复现题面序列：
 *   1. 初始发行 v1：主工具栏 + 快捷面板同一同步时刻并发打开标尺；
 *      v1 模块 HTTP 200 可下载，但顶层求值抛 RULER_V1_EVAL_FAILURE；
 *      两入口均提示“本版暂不可用”，v1 模块浏览器只请求 1 次；
 *   2. 交替重复打开 26 次：全部命中 v1 失败缓存，模块请求数不增长；
 *   3. 核验服务器控制口把发行指针切换到 v2（模拟一次发行替换）；
 *   4. 原页面下一次仍由两入口同时打开：都取得 v2 真实导出标识
 *      ruler-core@2.1.0+synth-uid49679，v2 模块只请求 1 次；
 *   5. 再重复 4 次常规 + 30 次性能批次：全部命中 v2 成功缓存，
 *      模块请求总数（含失败响应）恰好 2；
 *   6. 关闭面板后重新打开、网络来源仅限 localhost 等边界检查。
 *
 * 三方对账：Node 静态服务器请求日志 / Chrome CDP Network 事件 / 页面加载器统计。
 * 运行：npm run test:e2e   （需要本机 Chrome；可用 CHROME_BIN 指定）
 */
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { startServer } from '../server/static-server.mjs';
import { launchChrome, findChromeBin, sleep } from './cdp-client.mjs';

const EXPECTED_V2_ID = 'ruler-core@2.1.0+synth-uid49679';
const V1_MARKER = 'RULER_V1_EVAL_FAILURE';
const MODULE_URL_RE = /\/modules\/ruler\/(v1|v2)\/ruler\.js(?:[?#]|$)/;

const checks = [];
function check(name, condition, detail = '') {
  const ok = Boolean(condition);
  checks.push({ name, ok, detail: detail == null ? '' : String(detail) });
  console.log(`${ok ? '✅ PASS' : '❌ FAIL'}  ${name}${detail ? `  ← ${detail}` : ''}`);
  return ok;
}

function section(title) {
  console.log(`\n────────── ${title} ──────────`);
}

async function runE2E() {
  const server = await startServer({ port: 0, verbose: true });
  const { baseUrl } = server;
  let browser = null;
  let exitCode = 0;

  try {
    section('环境与服务器');
    console.log(`静态服务入口：${baseUrl}/index.html`);
    const chromeInfo = findChromeBin();
    check('找到可用的本机 Chrome/Chromium', Boolean(chromeInfo), chromeInfo || '未找到（可设置 CHROME_BIN）');
    if (!chromeInfo) {
      throw new Error('缺少浏览器，无法执行真实浏览器 E2E；请安装 Chrome 或设置 CHROME_BIN。');
    }

    const initialManifest = await (await fetch(`${baseUrl}/release/ruler-release.json`)).json();
    check('冷会话初始发行指针为 v1（服务器清单）', initialManifest.current === 'v1', `current=${initialManifest.current}`);

    browser = await launchChrome(`${baseUrl}/index.html`);
    const { session } = browser;
    console.log(`Chrome：${browser.chromeBin}（调试端口 ${browser.debugPort}）`);

    await session.send('Page.enable');
    await session.send('Runtime.enable');
    await session.send('Network.enable');

    /* ---- 网络采集（CDP 侧，浏览器真实发出的请求） ---- */
    const cdpModuleRequests = [];
    const cdpAllHttpUrls = [];
    const responseById = new Map();
    const pageDiagnostics = [];

    session.on('Network.requestWillBeSent', (params) => {
      const url = params.request?.url || '';
      if (/^https?:/.test(url)) cdpAllHttpUrls.push(url);
      const match = MODULE_URL_RE.exec(url);
      if (match) {
        cdpModuleRequests.push({
          version: match[1],
          url,
          requestId: params.requestId,
          ts: Date.now(),
          type: params.type,
        });
      }
    });
    session.on('Network.responseReceived', (params) => {
      responseById.set(params.requestId, {
        status: params.response?.status,
        url: params.response?.url,
        mimeType: params.response?.mimeType,
      });
    });
    session.on('Network.loadingFailed', (params) => {
      const known = responseById.get(params.requestId);
      pageDiagnostics.push({ kind: 'network-failed', requestId: params.requestId, errorText: params.errorText, url: known?.url || '' });
    });
    session.on('Runtime.exceptionThrown', (params) => {
      pageDiagnostics.push({
        kind: 'exception',
        text: params.exceptionDetails?.text || '',
        description: params.exceptionDetails?.exception?.description || '',
      });
    });
    session.on('Runtime.consoleAPICalled', (params) => {
      if (params.type === 'error') {
        const text = (params.args || []).map((a) => a.value ?? a.description ?? a.unserializableValue ?? '').join(' ');
        pageDiagnostics.push({ kind: 'console-error', text });
      }
    });

    /** 在页面里执行表达式并取 JSON 值 */
    async function ev(expression) {
      const result = await session.send('Runtime.evaluate', {
        expression,
        awaitPromise: true,
        returnByValue: true,
        timeout: 30000,
      });
      if (result.exceptionDetails) {
        const detail = result.exceptionDetails.exception?.description || result.exceptionDetails.text || JSON.stringify(result.exceptionDetails);
        throw new Error(`页面执行异常：${detail}`);
      }
      return result.result?.value;
    }

    async function waitSnapshot(predicate, label, timeoutMs = 20000) {
      const started = Date.now();
      let snapshot = null;
      const safeSnapshotExpr = `(() => {
        try {
          return window.__rulerE2E && typeof window.__rulerE2E.snapshot === 'function'
            ? window.__rulerE2E.snapshot()
            : null;
        } catch (err) {
          return { __probeError: String((err && err.stack) || err) };
        }
      })()`;
      while (Date.now() - started < timeoutMs) {
        snapshot = await ev(safeSnapshotExpr);
        if (predicate(snapshot)) return snapshot;
        await sleep(60);
      }
      throw new Error(
        `等待页面状态超时：${label}；最后快照=${JSON.stringify(snapshot)?.slice(0, 800)}；`
        + `页面诊断=${JSON.stringify(pageDiagnostics.slice(-6)).slice(0, 1500)}`
      );
    }

    const locationInfo = await ev(
      '({ href: location.href, readyState: document.readyState, hasHook: !!window.__rulerE2E, title: document.title })'
    );
    console.log(`    导航前页面上下文：${JSON.stringify(locationInfo)}`);

    // 某些无头环境下命令行位置参数不会触发初始导航；统一通过 CDP 显式导航到入口，
    // 且此时 Network 采集器已挂载，所有页面/模块请求都会被记录。
    const navResult = await session.send('Page.navigate', { url: `${baseUrl}/index.html` });
    console.log(`    Page.navigate 结果：${JSON.stringify(navResult)}`);
    if (navResult.errorText) {
      throw new Error(`Page.navigate 失败：${navResult.errorText}`);
    }

    // 等待页面脚本与测试钩子就绪（page.js 及其 import 全部成功执行后才会挂载）。
    await waitSnapshot((s) => s && s.ready === true, '导航后 window.__rulerE2E.ready', 30000);
    const locationAfter = await ev(
      '({ href: location.href, readyState: document.readyState, hasHook: !!window.__rulerE2E, title: document.title })'
    );
    console.log(`    导航后页面上下文：${JSON.stringify(locationAfter)}`);
    // 页面启动会 best-effort 预取发行指针；等待其展示初始 v1。
    let snap = await waitSnapshot(
      (s) => s && s.ready === true && s.release?.version === 'v1',
      '页面启动预取初始发行 v1',
      8000
    );
    check('页面加载且测试钩子就绪', snap.ready === true);
    check('页面启动预取的初始发行指针为 v1', snap.release?.version === 'v1', `release=${JSON.stringify(snap.release?.version)}`);
    check('两个入口初始为未打开', snap.entries.toolbar.status === 'idle' && snap.entries.quick.status === 'idle');

    /* ============ 阶段 1：v1 两入口同时打开（失败求值） ============ */
    section('阶段 1 · v1 并发打开：可下载但求值失败，两入口提示本版暂不可用');
    await ev('window.__rulerE2E.clickBoth()');
    snap = await waitSnapshot(
      (s) => s.entries.toolbar.status !== 'loading' && s.entries.quick.status !== 'loading'
        && (s.entries.toolbar.status === 'unavailable' || s.entries.toolbar.status === 'ready')
        && (s.entries.quick.status === 'unavailable' || s.entries.quick.status === 'ready'),
      'v1 两入口结算'
    );

    check('主工具栏入口显示“本版不可用”', snap.entries.toolbar.status === 'unavailable', snap.entries.toolbar.message);
    check('快捷面板入口显示“本版不可用”', snap.entries.quick.status === 'unavailable', snap.entries.quick.message);
    check('两入口都拿到 v1 求值失败标记',
      snap.entries.toolbar.message.includes(V1_MARKER) && snap.entries.quick.message.includes(V1_MARKER),
      `toolbar=${snap.entries.toolbar.message.slice(0, 120)}`);
    check('面板渲染失败块并携带错误标记',
      snap.panelOutcome === 'failed' && (snap.panelErrorMessage || '').includes(V1_MARKER),
      snap.panelErrorMessage?.slice(0, 140));
    check('加载器对 v1 只发起 1 次模块加载', snap.loader.stats.moduleLoads === 1,
      `stats=${JSON.stringify(snap.loader.stats)}`);
    check('并发第二调用合并到在途请求', snap.loader.stats.inflightMerges >= 1,
      `inflightMerges=${snap.loader.stats.inflightMerges}`);
    const v1Entry = snap.loader.entries.find((e) => e.version === 'v1');
    check('v1 缓存条目状态为 failed 且保留错误', v1Entry?.status === 'failed' && (v1Entry.errorMessage || '').includes(V1_MARKER));

    await sleep(200); // 等 CDP 网络事件/响应事件落齐
    check('CDP 观测到 v1 模块恰好 1 个请求', cdpModuleRequests.length === 1 && cdpModuleRequests[0].version === 'v1',
      cdpModuleRequests.map((r) => r.url).join(' , '));
    const v1Cdp = cdpModuleRequests[0];
    const v1Resp = v1Cdp ? responseById.get(v1Cdp.requestId) : null;
    check('v1 模块 HTTP 状态为 200（资源确实能下载）', v1Resp?.status === 200, `status=${v1Resp?.status} mime=${v1Resp?.mimeType}`);
    check('v1 以 JavaScript MIME 下发', typeof v1Resp?.mimeType === 'string' && v1Resp.mimeType.includes('javascript'), v1Resp?.mimeType);

    let serverState = await (await fetch(`${baseUrl}/__test/state`)).json();
    check('服务器侧记录 v1 模块请求 1 次且状态 200',
      serverState.moduleRequestCount === 1
        && serverState.moduleRequests[0].version === 'v1'
        && serverState.moduleRequests[0].statusCode === 200,
      JSON.stringify(serverState.moduleRequests));

    /* ============ 阶段 2：v1 下 26 次重复打开 ============ */
    section('阶段 2 · v1 会话内 26 次重复打开（交替入口）：失败结果缓存，不新增请求');
    const repeatV1 = await ev('window.__rulerE2E.repeatOpens(26)');
    check('26 次重复打开全部返回失败结果', repeatV1.n === 26 && repeatV1.failCount === 26 && repeatV1.okCount === 0,
      `n=${repeatV1.n} ok=${repeatV1.okCount} fail=${repeatV1.failCount}`);
    check('26 次失败均携带同一求值标记（复用缓存错误）',
      repeatV1.results.every((r) => !r.ok && (r.error || '').includes(V1_MARKER)));
    // 端到端墙钟含 no-store 清单读取与 DOM 更新；只设宽松 sanity 边界，
    // 严格的缓存命中耗时由阶段 5 直接读加载器内部计时断言（与机器负载无关）。
    check('v1 重复打开端到端耗时无异常膨胀（p95 < 1000ms）',
      repeatV1.p95Ms < 1000, `p95=${repeatV1.p95Ms}ms max=${repeatV1.maxMs}ms total=${repeatV1.totalMs}ms`);
    snap = await ev('window.__rulerE2E.snapshot()');
    check('加载器缓存命中 26 次（v1 失败条目）', snap.loader.stats.cacheHits === 26,
      `cacheHits=${snap.loader.stats.cacheHits}`);
    check('模块加载次数仍为 1（未因重复打开重试 v1）', snap.loader.stats.moduleLoads === 1);

    await sleep(150);
    check('CDP 模块请求数仍为 1', cdpModuleRequests.length === 1, `cdp=${cdpModuleRequests.length}`);
    serverState = await (await fetch(`${baseUrl}/__test/state`)).json();
    check('服务器模块请求数仍为 1', serverState.moduleRequestCount === 1, `count=${serverState.moduleRequestCount}`);

    /* ============ 阶段 3：发行替换 v1 → v2 ============ */
    section('阶段 3 · 发行替换：测试控制口切换发行指针到 v2（模拟一次发行替换）');
    const switchResponse = await fetch(`${baseUrl}/__test/release`, {
      method: 'POST',
      headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ version: 'v2' }),
    });
    const switchJson = await switchResponse.json();
    check('控制口接受 v2 切换', switchResponse.ok && switchJson.ok === true && switchJson.currentVersion === 'v2',
      JSON.stringify({ status: switchResponse.status, current: switchJson.currentVersion }));
    const manifestAfter = await (await fetch(`${baseUrl}/release/ruler-release.json`, { cache: 'no-store' })).json();
    check('发行清单已对原页面可见地指向 v2', manifestAfter.current === 'v2' && manifestAfter.releases.v2.url === '/modules/ruler/v2/ruler.js');
    const switchAt = Date.now();

    /* ============ 阶段 4：换版后下一次打开，两入口同时取 v2 标识 ============ */
    section('阶段 4 · 换版后下一次打开：两入口同时取得 v2 真实导出标识');
    await ev('window.__rulerE2E.clickBoth()');
    snap = await waitSnapshot(
      (s) => s.entries.toolbar.status !== 'loading' && s.entries.quick.status !== 'loading'
        && s.entries.toolbar.status !== 'idle' && s.entries.quick.status !== 'idle'
        && (s.entries.toolbar.status === 'ready' || s.entries.toolbar.status === 'unavailable')
        && (s.entries.quick.status === 'ready' || s.entries.quick.status === 'unavailable'),
      'v2 两入口结算'
    );

    check('主工具栏入口取得 v2 真实导出标识',
      snap.entries.toolbar.status === 'ready' && snap.entries.toolbar.exportId === EXPECTED_V2_ID,
      `status=${snap.entries.toolbar.status} exportId=${snap.entries.toolbar.exportId}`);
    check('快捷面板入口取得同一个 v2 真实导出标识',
      snap.entries.quick.status === 'ready' && snap.entries.quick.exportId === EXPECTED_V2_ID,
      `status=${snap.entries.quick.status} exportId=${snap.entries.quick.exportId}`);
    check('标尺面板渲染 v2 标识且 data-export-id 一致',
      snap.panelOutcome === 'ready' && snap.panelExportId === EXPECTED_V2_ID,
      `outcome=${snap.panelOutcome} panelExportId=${snap.panelExportId}`);
    check('v2 模块工厂渲染出 21 个合成刻度', snap.tickCount === 21, `tickCount=${snap.tickCount}`);
    check('事件日志记录了两入口的 v2 ready 与导出标识',
      snap.events.some((e) => e.outcome === 'ready' && e.detail.includes(EXPECTED_V2_ID)),
      `ready 事件数=${snap.events.filter((e) => e.outcome === 'ready').length}`);
    check('加载器新增 v2 条目且状态 ready（v1 失败未被复用）',
      snap.loader.entries.some((e) => e.version === 'v2' && e.status === 'ready' && e.hasExports === true)
        && snap.loader.entries.some((e) => e.version === 'v1' && e.status === 'failed'),
      JSON.stringify(snap.loader.entries.map((e) => ({ v: e.version, s: e.status }))));
    check('总模块加载次数恰好 2（v1 一次失败 + v2 一次成功）', snap.loader.stats.moduleLoads === 2,
      `moduleLoads=${snap.loader.stats.moduleLoads}`);
    check('两阶段并发各合并一次在途请求', snap.loader.stats.inflightMerges === 2,
      `inflightMerges=${snap.loader.stats.inflightMerges}`);

    await sleep(250);
    check('CDP 共观测到恰好 2 个标尺模块请求', cdpModuleRequests.length === 2,
      cdpModuleRequests.map((r) => `${r.version}:${r.url}`).join(' , '));
    check('两个请求分别是 v1 与 v2，且顺序为先 v1 后 v2',
      cdpModuleRequests.map((r) => r.version).join(',') === 'v1,v2',
      cdpModuleRequests.map((r) => r.version).join(','));
    const v2Cdp = cdpModuleRequests[1];
    const v2Resp = v2Cdp ? responseById.get(v2Cdp.requestId) : null;
    check('v2 模块 HTTP 状态 200 且为 JavaScript MIME',
      v2Resp?.status === 200 && (v2Resp.mimeType || '').includes('javascript'),
      `status=${v2Resp?.status} mime=${v2Resp?.mimeType}`);
    check('v2 请求发生在发行切换之后（时序正确）', v2Cdp?.ts >= switchAt - 200,
      `switchAt=${switchAt} v2Ts=${v2Cdp?.ts}`);

    serverState = await (await fetch(`${baseUrl}/__test/state`)).json();
    check('服务器权威计数：模块请求总数（含失败响应）= 2', serverState.moduleRequestCount === 2,
      JSON.stringify(serverState.moduleRequests.map((r) => ({ v: r.version, s: r.statusCode }))));
    check('服务器记录与 CDP 一致：v1=200(求值失败)、v2=200(真实导出)',
      serverState.moduleRequests.every((r) => r.statusCode === 200)
        && serverState.moduleRequests[0].version === 'v1'
        && serverState.moduleRequests[1].version === 'v2');

    /* ============ 阶段 5：v2 后重复打开 + 性能批次 ============ */
    section('阶段 5 · v2 会话内重复打开与性能批次：全部缓存命中，请求数锁定为 2');
    const repeatV2 = await ev('window.__rulerE2E.repeatOpens(4)');
    check('换版后 4 次交替重复全部成功且标识一致',
      repeatV2.okCount === 4 && repeatV2.results.every((r) => r.ok && r.exportId === EXPECTED_V2_ID),
      `ok=${repeatV2.okCount}`);

    const perf = await ev('window.__rulerE2E.repeatOpens(30)');
    check('30 次性能批次全部成功且导出标识始终为 v2 真实标识',
      perf.n === 30 && perf.okCount === 30 && perf.results.every((r) => r.exportId === EXPECTED_V2_ID),
      `ok=${perf.okCount} p95=${perf.p95Ms}ms max=${perf.maxMs}ms`);
    // 宽松墙钟 sanity（含清单 fetch + DOM 渲染，受整机负载影响）；严格缓存性能见下方加载器内部计时。
    check('30 次端到端重复打开墙钟在合理范围（total < 12s 且 p95 < 1000ms）',
      perf.totalMs < 12000 && perf.p95Ms < 1000,
      `total=${perf.totalMs}ms p95=${perf.p95Ms}ms max=${perf.maxMs}ms`);
    console.log(`    性能明细：30 次重复打开 total=${perf.totalMs}ms，p50≈${perf.durations.slice().sort((a,b)=>a-b)[15]}ms，p95=${perf.p95Ms}ms，max=${perf.maxMs}ms（每次含发行清单 no-store 读取 + 面板渲染）`);

    snap = await ev('window.__rulerE2E.snapshot()');
    check('最终加载器模块加载数仍为 2', snap.loader.stats.moduleLoads === 2,
      `stats=${JSON.stringify(snap.loader.stats)}`);
    check('最终缓存命中数 = 26(v1) + 4 + 30(v2) = 60', snap.loader.stats.cacheHits === 60,
      `cacheHits=${snap.loader.stats.cacheHits}`);

    // 严格性能核验：加载器对已结算版本的缓存命中只做 Map 查找 + 统计，
    // 其内部计时不包含网络/DOM；p95 应为个位数毫秒，max 余量放宽到 100ms
    // 以容忍高负载机器上的 OS 调度抢占（真正的模块加载/求值在本机也要 ~1ms 以上
    // 且会产生网络请求，而这里缓存路径根本不调用 loadModule）。
    const cachedTimings = snap.loader.timings.filter((t) => t.cached === true);
    const cachedDurs = cachedTimings.map((t) => t.durationMs).sort((a, b) => a - b);
    const cachedMax = cachedDurs.length ? cachedDurs[cachedDurs.length - 1] : Infinity;
    const cachedP95 = cachedDurs.length ? cachedDurs[Math.min(cachedDurs.length - 1, Math.ceil(cachedDurs.length * 0.95) - 1)] : Infinity;
    check('60 次版本缓存命中为纯本地解析（p95 < 20ms，max < 100ms）',
      cachedTimings.length === 60 && cachedP95 < 20 && cachedMax < 100,
      `cachedRecords=${cachedTimings.length} p95=${cachedP95.toFixed(3)}ms max=${cachedMax.toFixed(3)}ms`);

    await sleep(150);
    check('CDP 模块请求总数最终仍为 2', cdpModuleRequests.length === 2);
    serverState = await (await fetch(`${baseUrl}/__test/state`)).json();
    check('服务器模块请求总数最终仍为 2（题面上限）', serverState.moduleRequestCount === 2,
      `count=${serverState.moduleRequestCount}`);

    /* ============ 阶段 6：边界 —— 关闭重开 / localhost 约束 / 页面诊断 ============ */
    section('阶段 6 · 边界检查：关闭重开、来源限制、页面错误');
    await ev('window.__rulerE2E.closePanel()');
    snap = await ev('window.__rulerE2E.snapshot()');
    check('关闭按钮后标尺面板隐藏', snap.panelHidden === true);
    await ev('window.__rulerE2E.clickEntry("toolbar")');
    snap = await waitSnapshot(
      (s) => !s.panelHidden && s.entries.toolbar.status === 'ready',
      '关闭后从主工具栏重新打开'
    );
    check('关闭后重新打开直接呈现 v2 缓存模块（标识不变）', snap.panelExportId === EXPECTED_V2_ID && snap.panelOutcome === 'ready');
    await sleep(120);
    serverState = await (await fetch(`${baseUrl}/__test/state`)).json();
    check('关闭重开不产生新的模块请求', serverState.moduleRequestCount === 2 && cdpModuleRequests.length === 2);

    const externalUrls = cdpAllHttpUrls.filter((u) => {
      try {
        const host = new URL(u).hostname;
        return host !== '127.0.0.1' && host !== 'localhost';
      } catch {
        return true;
      }
    });
    check('页面所有 HTTP 请求均指向 localhost（无外部目标）', externalUrls.length === 0,
      externalUrls.slice(0, 5).join(' , ') || '全部为 127.0.0.1');

    const unexpectedDiagnostics = pageDiagnostics.filter((d) => {
      const blob = `${d.text || ''} ${d.description || ''} ${d.errorText || ''} ${d.url || ''}`;
      return !blob.includes(V1_MARKER);
    });
    const knownV1Diagnostics = pageDiagnostics.filter((d) => {
      const blob = `${d.text || ''} ${d.description || ''} ${d.errorText || ''}`;
      return blob.includes(V1_MARKER);
    });
    check('无预期之外的页面异常/控制台错误', unexpectedDiagnostics.length === 0,
      unexpectedDiagnostics.slice(0, 3).map((d) => JSON.stringify(d).slice(0, 220)).join(' || '));
    console.log(`    诊断信息：捕获到 ${pageDiagnostics.length} 条运行时事件，其中含已知 v1 合成求值标记 ${knownV1Diagnostics.length} 条（加载器已捕获并缓存，不影响断言）。`);

    /* ---- 汇总 ---- */
    section('核验汇总');
    const passed = checks.filter((c) => c.ok).length;
    const failed = checks.length - passed;
    console.log(`断言合计 ${checks.length} 项：通过 ${passed}，失败 ${failed}`);
    console.log(`模块请求三方对账：服务器=${serverState.moduleRequestCount}，CDP=${cdpModuleRequests.length}，加载器 moduleLoads=${snap.loader.stats.moduleLoads}`);
    console.log(`请求明细：${serverState.moduleRequests.map((r) => `#${r.seq} ${r.version} ${r.pathname} HTTP ${r.statusCode} ${r.durationMs}ms`).join(' | ')}`);

    if (failed > 0) {
      exitCode = 1;
      console.log('\n❌ E2E 核验存在失败项：');
      for (const c of checks.filter((c) => !c.ok)) console.log(`  - ${c.name}${c.detail ? `（${c.detail}）` : ''}`);
    } else {
      console.log('\n✅ 全部 E2E 断言通过：冷会话模块请求总数 = 2（v1 求值失败 1 次 + v2 真实导出 1 次），两入口换版后均取得 v2 标识。');
    }
  } catch (err) {
    exitCode = 1;
    console.error('\n💥 E2E 运行中断：', err);
  } finally {
    if (browser) {
      try { await browser.close(); } catch { /* ignore */ }
    }
    try { await server.close(); } catch { /* ignore */ }
    // 给日志 flush 一点时间
    await sleep(50);
  }
  return exitCode;
}

const isDirectRun = process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (isDirectRun) {
  runE2E().then((code) => {
    process.exit(code);
  });
}

export { runE2E };

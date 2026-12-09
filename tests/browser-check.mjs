// Real-browser verification matrix driven through Chrome DevTools Protocol.
// For every page (30 normal + 24/37 boundary fixtures) and every medium
// (screen/print) it asserts:
//   - marker count is exact and inside 24..37;
//   - EVERY marker's computed color / letter-spacing equal the medium tokens;
//   - the earliest injected rAF/Mutation/DOMContentLoaded sample already has
//     the correct tokens (first readable frame, no wrong flash);
//   - Network.requestWillBeSent shows exactly ONE stylesheet request and it is
//     the matching medium package (the unrelated package is never downloaded);
//   - a PNG screenshot is written for manual visual cross-check.
// It also covers a live screen -> print medium switch without reload.
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import serverPackage from '../server.js';
import { launchChrome, sleep } from './cdp.mjs';
import { PAGES, TOKEN } from './static-checks.mjs';

const { createServer, ROOT: SERVER_ROOT } = serverPackage;

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ARTIFACT_DIR = path.join(HERE, 'artifacts');

const PROBE_SOURCE = `(function () {
  if (window.__segProbe) { return; }
  window.__segProbe = { samples: [] };
  function snap(phase) {
    var nodes = document.querySelectorAll('[data-segment]');
    if (!nodes.length) { return; }
    var el = nodes[0];
    var cs = window.getComputedStyle(el);
    var link = document.querySelector('link[data-role="medium-package"]');
    window.__segProbe.samples.push({
      phase: phase,
      t: Math.round(performance.now()),
      readyState: document.readyState,
      count: nodes.length,
      color: cs.color,
      letterSpacing: cs.letterSpacing,
      medium: link ? link.getAttribute('data-medium') : null
    });
  }
  try {
    var observer = new MutationObserver(function () {
      if (document.querySelector('[data-segment]')) { snap('mutation'); }
    });
    observer.observe(document.documentElement, { childList: true, subtree: true });
  } catch (err) { /* MutationObserver unavailable */ }
  document.addEventListener('DOMContentLoaded', function () { snap('DOMContentLoaded'); }, { once: true });
  window.addEventListener('load', function () { snap('load'); }, { once: true });
  function raf(n) {
    requestAnimationFrame(function () {
      snap('raf' + n);
      if (n < 5) { raf(n + 1); }
    });
  }
  raf(1);
})();`;

const DATA_EXPR = `(function () {
  var nodes = Array.prototype.slice.call(document.querySelectorAll('[data-segment]'));
  var rows = nodes.map(function (el) {
    var cs = window.getComputedStyle(el);
    return { index: el.getAttribute('data-segment'), color: cs.color, letterSpacing: cs.letterSpacing };
  });
  var link = document.querySelector('link[data-role="medium-package"]');
  var sheetRules = 0;
  try { sheetRules = link && link.sheet && link.sheet.cssRules ? link.sheet.cssRules.length : 0; } catch (e) { sheetRules = -1; }
  var badge = document.getElementById('media-badge');
  return {
    count: nodes.length,
    rows: rows,
    probe: window.__segProbe || null,
    mediumApi: window.__mediumCss ? window.__mediumCss.current() : null,
    linkMedium: link ? link.getAttribute('data-medium') : null,
    linkHref: link ? link.getAttribute('href') : null,
    sheetRules: sheetRules,
    badge: badge ? badge.textContent : null
  };
})()`;

function parseRgb(value) {
  const match = /rgba?\(\s*(\d+)[,\s]+(\d+)[,\s]+(\d+)/i.exec(value || '');
  return match ? [Number(match[1]), Number(match[2]), Number(match[3])] : null;
}

function channelsEqual(a, b) {
  return Array.isArray(a) && a.length === 3 && a[0] === b[0] && a[1] === b[1] && a[2] === b[2];
}

async function evalData(cdp) {
  const result = await cdp.send('Runtime.evaluate', {
    expression: DATA_EXPR,
    returnByValue: true,
    awaitPromise: true,
  });
  if (result.exceptionDetails) {
    const description = result.exceptionDetails.exception
      ? result.exceptionDetails.exception.description
      : result.exceptionDetails.text;
    throw new Error('页面求值异常: ' + description);
  }
  return result.result.value;
}

async function waitForData(cdp, expectedCount, expectedMedium, timeoutMs = 20000) {
  const deadline = Date.now() + timeoutMs;
  let last = null;
  while (Date.now() < deadline) {
    try {
      last = await evalData(cdp);
      if (
        last &&
        last.count === expectedCount &&
        last.linkMedium === expectedMedium &&
        last.sheetRules > 0
      ) {
        return last;
      }
    } catch {
      /* document may be mid-navigation; retry */
    }
    await sleep(60);
  }
  throw new Error('等待页面数据超时 count=' + expectedCount + ' medium=' + expectedMedium + ' last=' + JSON.stringify(last && { count: last.count, linkMedium: last.linkMedium, sheetRules: last.sheetRules }));
}

async function waitForTokenSwitch(cdp, medium, token, timeoutMs = 10000) {
  const deadline = Date.now() + timeoutMs;
  let last = null;
  while (Date.now() < deadline) {
    last = await evalData(cdp);
    const first = last && last.rows && last.rows[0];
    if (
      last &&
      last.linkMedium === medium &&
      first &&
      first.letterSpacing === token.px &&
      channelsEqual(parseRgb(first.color), token.channels)
    ) {
      return last;
    }
    await sleep(60);
  }
  throw new Error('等待运行时切换到 ' + medium + ' 令牌超时 last=' + JSON.stringify(last && last.rows && last.rows[0]));
}

async function captureScreenshot(cdp, fileName, results) {
  try {
    const shot = await cdp.send('Page.captureScreenshot', { format: 'png' });
    fs.mkdirSync(ARTIFACT_DIR, { recursive: true });
    fs.writeFileSync(path.join(ARTIFACT_DIR, fileName), Buffer.from(shot.data, 'base64'));
    results.push({ suite: 'browser', name: '截图产物 tests/artifacts/' + fileName, status: 'pass', detail: 'PNG ' + Buffer.byteLength(shot.data, 'base64') + ' base64 字符' });
  } catch (err) {
    results.push({ suite: 'browser', name: '截图产物 tests/artifacts/' + fileName, status: 'fail', detail: err.message });
  }
}

export async function runBrowserChecks() {
  const results = [];
  const record = (name, ok, detail = '') => {
    results.push({ suite: 'browser', name, status: ok ? 'pass' : 'fail', detail: String(detail) });
  };

  fs.mkdirSync(ARTIFACT_DIR, { recursive: true });

  // ---- Local static server on an ephemeral loopback port ----------------
  const server = createServer(SERVER_ROOT);
  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', resolve);
  });
  const port = server.address().port;
  const baseUrl = 'http://127.0.0.1:' + port;

  let chrome = null;
  try {
    chrome = await launchChrome();
  } catch (err) {
    results.push({
      suite: 'browser',
      name: '真实 Chrome CDP 环境',
      status: 'skip',
      detail: '浏览器不可用，跳过真实浏览器矩阵：' + err.message.split('\n')[0] + '（可设置 CHROME_BIN）',
    });
    await new Promise((resolve) => server.close(resolve));
    return results;
  }

  record('真实 Chrome CDP 会话建立（' + (chrome.browserVersion || chrome.binary) + '）', true, chrome.binary);

  const { cdp } = chrome;
  const requests = [];
  const responses = new Map();
  cdp.on('Network.requestWillBeSent', (params) => {
    requests.push({ url: params.request.url, type: params.type || '' });
  });
  cdp.on('Network.responseReceived', (params) => {
    responses.set(params.response.url, { status: params.response.status, mimeType: params.response.mimeType });
  });

  try {
    await cdp.send('Page.enable');
    await cdp.send('Network.enable');
    await cdp.send('Runtime.enable');
    await cdp.send('Emulation.setDeviceMetricsOverride', { width: 1100, height: 1500, deviceScaleFactor: 1, mobile: false });
    await cdp.send('Page.addScriptToEvaluateOnNewDocument', { source: PROBE_SOURCE });

    const assertMedium = (scenario, data, media) => {
      const token = TOKEN[media];
      const prefix = '[' + scenario + ' @' + media + '] ';

      record(prefix + '段标数量精确且在 24..37', data.count === scenarioExpectedCount(scenario) && data.count >= 24 && data.count <= 37, 'count=' + data.count);

      record(prefix + "页面媒介 API 报告 '" + media + "'", data.mediumApi === media, 'mediumApi=' + data.mediumApi);
      record(prefix + "注入的 link[data-medium] 为 '" + media + "'", data.linkMedium === media, 'linkMedium=' + data.linkMedium + ' href=' + data.linkHref);
      record(prefix + '媒介样式表已解析（cssRules>0）', data.sheetRules > 0, 'sheetRules=' + data.sheetRules);

      const badRows = data.rows
        .map((row) => ({ row, rgb: parseRgb(row.color) }))
        .filter(({ row, rgb }) => !(channelsEqual(rgb, token.channels) && row.color === token.spaced && row.letterSpacing === token.px));
      record(
        prefix + '全部 ' + data.rows.length + ' 个段标计算颜色/字距符合令牌',
        badRows.length === 0,
        badRows.length
          ? '首个异常: ' + JSON.stringify(badRows[0].row)
          : 'color=' + token.spaced + ' letter-spacing=' + token.px + '（逐元素核验）'
      );

      const probe = data.probe;
      const samples = probe && Array.isArray(probe.samples) ? probe.samples : [];
      record(prefix + '首帧探针产生早期采样', samples.length > 0, samples.map((s) => s.phase + '@' + s.t + 'ms').join(','));
      const badSamples = samples.filter((s) => {
        const rgb = parseRgb(s.color);
        return !(channelsEqual(rgb, token.channels) && s.color === token.spaced && s.letterSpacing === token.px);
      });
      record(
        prefix + '第一个可读画面的所有早期采样均为正确令牌（无错帧闪烁）',
        samples.length > 0 && badSamples.length === 0,
        samples.length ? '最早采样 ' + JSON.stringify(samples[0]) : '无采样'
      );

      const cssRequests = requests.filter((r) => /\.css(\?|$)/i.test(r.url));
      const wantedSuffix = '/css/' + (media === 'screen' ? 'screen.css' : 'print.css');
      const otherName = media === 'screen' ? 'print.css' : 'screen.css';
      const wantedRequested = cssRequests.some((r) => r.url.endsWith(wantedSuffix));
      const otherRequested = cssRequests.some((r) => r.url.includes('/' + otherName));
      record(prefix + '请求了当前媒介样式包 ' + wantedSuffix, wantedRequested, cssRequests.map((r) => r.url.replace(baseUrl, '')).join(', '));
      record(prefix + '未下载无关的 ' + otherName, !otherRequested, otherRequested ? '发现跨媒介请求！' : '请求清单中不存在');
      record(prefix + '样式请求恰好只有 1 份', cssRequests.length === 1, 'css 请求数=' + cssRequests.length + '：' + cssRequests.map((r) => r.url.replace(baseUrl, '')).join(','));

      const wantedUrl = baseUrl + wantedSuffix;
      const resp = responses.get(wantedUrl);
      record(prefix + '样式包 HTTP 200 且为 text/css', !!resp && resp.status === 200 && /text\/css/i.test(resp.mimeType || ''), resp ? JSON.stringify(resp) : '无响应记录');
    };

    const scenarioExpectedCount = (scenario) => {
      const page = PAGES.find((p) => p.rel === scenario);
      return page ? page.count : 0;
    };

    // ---- Matrix: 3 pages x 2 media, fresh navigation each time ----------
    // Each scenario is isolated so one timeout/error is recorded without
    // aborting the remaining normal/boundary cases or screenshots.
    for (const page of PAGES) {
      for (const media of ['screen', 'print']) {
        try {
          requests.length = 0;
          responses.clear();
          await cdp.send('Emulation.setEmulatedMedia', { media });
          await cdp.send('Page.navigate', { url: baseUrl + '/' + page.rel });
          const data = await waitForData(cdp, page.count, media);
          await sleep(120);
          const finalData = await evalData(cdp);
          assertMedium(page.rel, finalData, media);
          const shotName = page.rel.replace(/[\\/]/g, '-').replace(/\.html$/, '') + '-' + media + '.png';
          await captureScreenshot(cdp, shotName, results);
        } catch (err) {
          record('[' + page.rel + ' @' + media + '] 场景执行异常', false, err.stack || err.message);
        }
      }
    }

    // ---- Live runtime switch: index screen -> print, no reload ----------
    try {
      const scenario = 'index.html (runtime-switch)';
      requests.length = 0;
      responses.clear();
      await cdp.send('Emulation.setEmulatedMedia', { media: 'screen' });
      await cdp.send('Page.navigate', { url: baseUrl + '/index.html' });
      await waitForData(cdp, 30, 'screen');
      const before = await evalData(cdp);
      record('[' + scenario + '] 切换前为屏幕令牌', before.rows[0].color === TOKEN.screen.spaced && before.rows[0].letterSpacing === TOKEN.screen.px, JSON.stringify(before.rows[0]));

      requests.length = 0;
      await cdp.send('Emulation.setEmulatedMedia', { media: 'print' });
      await waitForTokenSwitch(cdp, 'print', TOKEN.print);
      await sleep(120);
      const after = await evalData(cdp);
      const bad = after.rows.filter((row) => !(channelsEqual(parseRgb(row.color), TOKEN.print.channels) && row.color === TOKEN.print.spaced && row.letterSpacing === TOKEN.print.px));
      record('[' + scenario + '] 运行时切换后全部段标变为打印令牌', bad.length === 0, '异常数=' + bad.length);
      const switchCss = requests.filter((r) => /\.css(\?|$)/i.test(r.url)).map((r) => r.url.replace(baseUrl, ''));
      record('[' + scenario + '] 切换后仅请求 print.css', switchCss.length === 1 && switchCss[0].endsWith('/css/print.css'), switchCss.join(','));
      record('[' + scenario + '] 切换过程未再请求 screen.css', !requests.some((r) => r.url.includes('screen.css')));
      await captureScreenshot(cdp, 'index-runtime-switch-to-print.png', results);
    } catch (err) {
      record('[index.html (runtime-switch)] 切换场景执行异常', false, err.stack || err.message);
    }
  } catch (err) {
    results.push({ suite: 'browser', name: '浏览器矩阵执行', status: 'fail', detail: err.stack || err.message });
  } finally {
    await chrome.close();
    await new Promise((resolve) => server.close(resolve));
  }

  return results;
}

function printReport(results) {
  let pass = 0;
  let fail = 0;
  let skip = 0;
  for (const r of results) {
    if (r.status === 'pass') {
      pass += 1;
      console.log('  PASS  [' + r.suite + '] ' + r.name + (r.detail ? '  — ' + r.detail : ''));
    } else if (r.status === 'skip') {
      skip += 1;
      console.log('  SKIP  [' + r.suite + '] ' + r.name + '  — ' + r.detail);
    } else {
      fail += 1;
      console.log('  FAIL  [' + r.suite + '] ' + r.name + (r.detail ? '  — ' + r.detail : ''));
    }
  }
  console.log('\n浏览器检查合计：' + pass + ' 通过，' + fail + ' 失败，' + skip + ' 跳过。');
  return { pass, fail, skip };
}

const invokedDirectly = process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (invokedDirectly) {
  console.log('== 真实 Chrome CDP 浏览器矩阵 ==');
  const results = await runBrowserChecks();
  const summary = printReport(results);
  process.exit(summary.fail === 0 ? 0 : 1);
}

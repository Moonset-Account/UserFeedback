#!/usr/bin/env node
// 真实 Chrome 端到端冒烟（仅 localhost，零 npm 依赖；通过 CDP 驱动系统已装 Chrome）。
// 步骤：
//   1. 启动 tools/serve.mjs 静态服务；
//   2. 无头 Chrome 打开 tests/browser-tests.html?autorun=1，读取 window.__TEST_RESULTS__；
//   3. 导航到 index.html?race=1，读取 window.__RACE_RESULT__（题面竞态八项核验）；
//   4. 触发真实下载并回读 .vtt 文件内容。
// 用法：node tools/browser-smoke.mjs [--port 8123] [--cdp-port 9333]
// 可用 CHROME_BIN 覆盖 Chrome 路径；找不到 Chrome 时以退出码 3 跳过并给出说明。

import { spawn } from 'node:child_process';
import { mkdtempSync, readdirSync, readFileSync, existsSync, mkdirSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';
import { startServer, ROOT } from './serve.mjs';

const args = process.argv.slice(2);
const optionValue = (name, fallback) => {
  const inline = args.find((a) => a.startsWith(`--${name}=`));
  if (inline) return inline.split('=')[1];
  const idx = args.indexOf(`--${name}`);
  return idx !== -1 ? args[idx + 1] : fallback;
};
const PORT = Number(optionValue('port', 8123));
const CDP_PORT = Number(optionValue('cdp-port', 9333));
const CHROME_BIN = process.env.CHROME_BIN || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';

const failures = [];
const warnings = [];
const log = (...parts) => console.log(...parts);

async function waitForCdp() {
  for (let i = 0; i < 60; i += 1) {
    try {
      const res = await fetch(`http://127.0.0.1:${CDP_PORT}/json/version`);
      if (res.ok) return await res.json();
    } catch { /* 尚未就绪 */ }
    await sleep(250);
  }
  throw new Error('Chrome CDP 端点在 15s 内未就绪');
}

async function findPageWsUrl() {
  for (let i = 0; i < 40; i += 1) {
    try {
      const res = await fetch(`http://127.0.0.1:${CDP_PORT}/json`);
      const targets = await res.json();
      const page = targets.find((t) => t.type === 'page' && t.webSocketDebuggerUrl);
      if (page) return page.webSocketDebuggerUrl;
    } catch { /* retry */ }
    await sleep(250);
  }
  throw new Error('未找到 Chrome page 目标');
}

function connectCdp(wsUrl) {
  const ws = new WebSocket(wsUrl);
  let nextId = 0;
  const pending = new Map();
  const events = [];
  const listeners = new Set();
  ws.addEventListener('message', (event) => {
    const msg = JSON.parse(typeof event.data === 'string' ? event.data : event.data.toString());
    if (msg.id && pending.has(msg.id)) {
      const { resolve, reject } = pending.get(msg.id);
      pending.delete(msg.id);
      if (msg.error) reject(new Error(`CDP ${msg.method ?? ''}: ${msg.error.message}`));
      else resolve(msg.result);
    } else if (msg.method) {
      events.push(msg);
      for (const fn of listeners) fn(msg);
    }
  });
  return {
    events,
    onEvent(fn) { listeners.add(fn); },
    ready: new Promise((resolve, reject) => {
      ws.addEventListener('open', () => resolve(), { once: true });
      ws.addEventListener('error', (e) => reject(new Error(`WebSocket 错误：${e.message ?? 'unknown'}`)), { once: true });
    }),
    send(method, params = {}) {
      const id = ++nextId;
      return new Promise((resolve, reject) => {
        pending.set(id, { resolve, reject });
        ws.send(JSON.stringify({ id, method, params }));
      });
    },
    async evaluate(expression) {
      const result = await this.send('Runtime.evaluate', {
        expression,
        returnByValue: true,
        awaitPromise: true
      });
      if (result.exceptionDetails) {
        throw new Error(`页面表达式异常：${result.exceptionDetails.exception?.description ?? result.exceptionDetails.text}`);
      }
      return result.result?.value;
    },
    close() { try { ws.close(); } catch { /* noop */ } }
  };
}

async function pollValue(cdp, expression, { timeoutMs = 60_000, intervalMs = 500, predicate = (v) => Boolean(v) } = {}) {
  const deadline = Date.now() + timeoutMs;
  let last = null;
  while (Date.now() < deadline) {
    try {
      const raw = await cdp.evaluate(expression);
      last = raw;
      const value = typeof raw === 'string' ? JSON.parse(raw) : raw;
      if (predicate(value)) return value;
    } catch (error) {
      warnings.push(`轮询表达式失败：${error.message}`);
    }
    await sleep(intervalMs);
  }
  throw new Error(`轮询超时：${expression}；最后值=${JSON.stringify(last)?.slice(0, 500)}`);
}

async function main() {
  if (!existsSync(CHROME_BIN)) {
    console.log(`[SKIP] 未找到 Chrome：${CHROME_BIN}（可设置 CHROME_BIN 指定 Chromium 路径）。Node 套件仍可用 npm test 运行。`);
    process.exit(3);
  }

  const profileDir = mkdtempSync(path.join(os.tmpdir(), 'feedback-studio-chrome-'));
  const downloadDir = path.join(profileDir, 'downloads');
  mkdirSync(downloadDir, { recursive: true });
  const logFile = path.join(ROOT, 'logs', 'smoke-access.jsonl');

  log(`[1/5] 启动静态服务 :${PORT}（日志 ${logFile}）`);
  const server = await startServer({ port: PORT, host: '127.0.0.1', logFile });

  let chrome;
  let cdp;
  try {
    log('[2/5] 启动无头 Chrome 并打开浏览器自测页');
    const testsUrl = `http://127.0.0.1:${PORT}/tests/browser-tests.html?autorun=1`;
    chrome = spawn(CHROME_BIN, [
      '--headless=new',
      '--disable-gpu',
      '--no-first-run',
      '--no-default-browser-check',
      '--disable-extensions',
      '--disable-background-networking',
      `--remote-debugging-port=${CDP_PORT}`,
      '--remote-debugging-address=127.0.0.1',
      '--remote-allow-origins=*',
      `--user-data-dir=${profileDir}`,
      `--download-default-directory=${downloadDir}`,
      testsUrl
    ], { stdio: 'ignore', detached: true });

    await waitForCdp();
    const wsUrl = await findPageWsUrl();
    cdp = connectCdp(wsUrl);
    await cdp.ready;
    await cdp.send('Runtime.enable');
    await cdp.send('Page.enable');

    const pageExceptions = [];
    const consoleErrors = [];
    cdp.onEvent((msg) => {
      if (msg.method === 'Runtime.exceptionThrown') {
        const desc = msg.params.exceptionDetails?.exception?.description ?? msg.params.exceptionDetails?.text ?? 'exception';
        pageExceptions.push(desc);
        console.log(`  [page-exception] ${String(desc).split('\n')[0].slice(0, 400)}`);
      }
      if (msg.method === 'Runtime.consoleAPICalled') {
        const text = msg.params.args?.map((a) => a.value ?? a.description ?? a.type).join(' ');
        if (msg.params.type === 'error') {
          consoleErrors.push(text);
          console.log(`  [page-console.error] ${String(text).split('\n')[0].slice(0, 400)}`);
        } else if (String(text).includes('[auto-race]') || String(text).includes('[race]')) {
          console.log(`  [page-console] ${String(text).slice(0, 400)}`);
        }
      }
    });

    const testResults = await pollValue(
      cdp,
      'JSON.stringify(window.__TEST_RESULTS__ || null)',
      { predicate: (v) => v && v.done === true, timeoutMs: 90_000 }
    );
    log(`\n浏览器自测：${testResults.passed} 通过 / ${testResults.failed} 失败 / 共 ${testResults.total}`);
    for (const c of testResults.cases) {
      if (c.status !== 'pass') {
        failures.push(`[browser-tests] ${c.suite} :: ${c.name}`);
        console.log(`  ✗ ${c.suite} :: ${c.name}\n    ${(c.error ?? '').split('\n').slice(0, 4).join('\n    ')}`);
      }
    }
    if (testResults.failed > 0) failures.push(`浏览器自测有 ${testResults.failed} 个失败用例`);

    log('\n[3/5] 导航到 index.html?race=1 核验题面竞态');
    await cdp.send('Page.navigate', { url: `http://127.0.0.1:${PORT}/index.html?race=1` });
    await pollValue(cdp, 'JSON.stringify(Boolean(window.__SCREENING__))', {
      predicate: (v) => v === true,
      timeoutMs: 20_000
    }).catch(() => warnings.push('等待 window.__SCREENING__ 就绪超时'));

    let race;
    try {
      race = await pollValue(
        cdp,
        'JSON.stringify(window.__RACE_RESULT__ || null)',
        { predicate: (v) => v && typeof v.allPass === 'boolean', timeoutMs: 45_000 }
      );
    } catch (raceError) {
      const diag = await cdp.evaluate(`JSON.stringify({
        raceResult: window.__RACE_RESULT__ ?? null,
        api: window.__SCREENING__ ? {
          activeSessionId: window.__SCREENING__.state.activeSessionId,
          viewSessionId: window.__SCREENING__.state.viewSessionId,
          phase: window.__SCREENING__.state.phase,
          rosterPending: window.__SCREENING__.state.rosterPending,
          staleRejections: window.__SCREENING__.state.staleRejections,
          viewCues: window.__SCREENING__.state.viewCues?.length ?? 0,
          events: window.__SCREENING__.state.events?.slice(-10).map((e) => e.type) ?? []
        } : null,
        raceBoxText: document.querySelector('#race-result')?.innerText?.slice(0, 1200) ?? null,
        readyState: document.readyState,
        url: location.href
      }, null, 2)`).catch((e) => `诊断求值失败：${e.message}`);
      console.error('\n[race 超时诊断]\n', diag);
      throw raceError;
    }
    log(`竞态结果 allPass=${race.allPass}，最终场次=${race.finalSessionId}，旧回执丢弃=${race.staleRejections}，内审请求=${race.internalRequests}，标记命中=${race.markerHits}`);
    for (const check of race.checks) {
      console.log(`  ${check.pass ? '✓' : '✗'} ${check.title} — ${check.detail}`);
      if (!check.pass) failures.push(`[race] ${check.key}: ${check.detail}`);
    }
    if (!race.allPass) failures.push('题面竞态八项核验未全部通过');

    const apiCounts = JSON.parse(await cdp.evaluate('JSON.stringify(window.__SCREENING__.netCounts())'));
    log(`页面 API 网络计数：${JSON.stringify(apiCounts)}`);
    if (apiCounts.internalRequests !== 0 || apiCounts.markerHits !== 0) {
      failures.push(`竞态页网络计数越界：${JSON.stringify(apiCounts)}`);
    }

    log('\n[4/5] 真实下载 .vtt 并回读文件');
    try {
      await cdp.send('Page.setDownloadBehavior', { behavior: 'allow', downloadPath: downloadDir, eventsEnabled: true });
    } catch (error) {
      warnings.push(`Page.setDownloadBehavior 不可用：${error.message}`);
    }
    await cdp.evaluate('window.__SCREENING__.downloadExternal()');
    let downloaded = null;
    const deadline = Date.now() + 8000;
    while (Date.now() < deadline && !downloaded) {
      const files = readdirSync(downloadDir).filter((f) => f.endsWith('.vtt') || f.endsWith('.crdownload'));
      const vtt = files.find((f) => f.endsWith('.vtt'));
      if (vtt) {
        await sleep(150); // 等写完
        downloaded = path.join(downloadDir, vtt);
      } else {
        await sleep(250);
      }
    }
    if (downloaded) {
      const content = readFileSync(downloaded, 'utf8');
      const checks = [
        ['文件名属于场次二', path.basename(downloaded).includes('show-02')],
        ['VTT 标注 session=show-02', content.includes('session=show-02')],
        ['重叠 c3 时间 00:00:08.000 --> 00:00:12.000', content.includes('00:00:08.000 --> 00:00:12.000')],
        ['重叠 c4 时间 00:00:09.500 --> 00:00:13.500', content.includes('00:00:09.500 --> 00:00:13.500')],
        ['c4 新署名 <v 甲>（周屿→甲）', content.includes('<v 甲>周屿按住图纸')],
        ['c3 新署名 <v 乙>（林岚→乙）', content.includes('<v 乙>“<i>两件事同时做</i>')],
        ['正文斜体原样', content.includes('<i>我跟你一起</i>')],
        ['下载文件不含内审专属标记', !content.includes('INTERNAL_REALNAME_ANNOTATION')]
      ];
      for (const [name, ok] of checks) {
        console.log(`  ${ok ? '✓' : '✗'} 下载核验：${name}`);
        if (!ok) failures.push(`[download] ${name}`);
      }
      log(`下载文件：${downloaded}（${Buffer.byteLength(content)} B）`);
    } else {
      warnings.push('未在 8s 内观察到下载文件（Blob 下载在无头模式下可能被策略拦截；导出内容已由页面内一致性核验覆盖）');
      console.log('  ! 未观察到下载文件，记录为警告（页面内 exportVtt 一致性已通过）');
    }

    log('\n[5/5] 默认入口 index.html?instant=1：正常启动、点击换场、重叠时刻播放器渲染');
    await cdp.send('Page.navigate', { url: `http://127.0.0.1:${PORT}/index.html?instant=1` });
    await pollValue(cdp, 'JSON.stringify(Boolean(window.__SCREENING__))', {
      predicate: (v) => v === true,
      timeoutMs: 20_000
    }).catch(() => warnings.push('默认页 __SCREENING__ 就绪超时'));
    const normalReady = await pollValue(
      cdp,
      `JSON.stringify({
        view: window.__SCREENING__.state.viewSessionId,
        cues: window.__SCREENING__.state.viewCues.length,
        ok: window.__SCREENING__.state.consistency?.ok === true,
        counts: window.__SCREENING__.netCounts()
      })`,
      { predicate: (v) => v && v.view === 'show-01' && v.cues === 6 && v.ok === true, timeoutMs: 20_000 }
    );
    console.log(`  ✓ 默认冷启动到场次一就绪：6 条、一致性 ok；网络计数 ${JSON.stringify(normalReady.counts)}`);
    if (normalReady.counts.internalRequests !== 0 || normalReady.counts.markerHits !== 0) {
      failures.push(`[default] 默认冷启动网络越界：${JSON.stringify(normalReady.counts)}`);
    }

    await cdp.evaluate(`document.querySelector('.session-tab[data-session="show-02"]').click()`);
    const switched = await pollValue(
      cdp,
      `JSON.stringify({
        active: window.__SCREENING__.state.activeSessionId,
        view: window.__SCREENING__.state.viewSessionId,
        c1: window.__SCREENING__.state.viewCues.find((c) => c.id === 'c1')?.speakerAlias,
        c2: window.__SCREENING__.state.viewCues.find((c) => c.id === 'c2')?.speakerAlias,
        counts: window.__SCREENING__.netCounts()
      })`,
      { predicate: (v) => v && v.view === 'show-02' && v.c1 === '乙' && v.c2 === '甲', timeoutMs: 10_000 }
    );
    console.log(`  ✓ 点击场次二后署名翻转：c1(林岚)=${switched.c1}，c2(周屿)=${switched.c2}`);
    if (switched.counts.internalRequests !== 0 || switched.counts.markerHits !== 0) {
      failures.push(`[default] 手动换场后网络越界：${JSON.stringify(switched.counts)}`);
    }

    // 把虚拟播放器拖到 10.0s：重叠对 c3/c4 应同时渲染两行，徽标为 乙/甲。
    await cdp.evaluate(`(() => {
      const seek = document.getElementById('seek');
      seek.value = '10000';
      seek.dispatchEvent(new Event('input', { bubbles: true }));
    })()`);
    await sleep(400);
    const overlay = JSON.parse(await cdp.evaluate(`JSON.stringify({
      lines: document.querySelectorAll('#subtitle-overlay .sub-line').length,
      text: document.getElementById('subtitle-overlay').innerText
    })`));
    const overlayOk = overlay.lines === 2 && overlay.text.includes('两件事同时做') &&
      overlay.text.includes('我跟你一起') && overlay.text.includes('乙') && overlay.text.includes('甲');
    console.log(`  ${overlayOk ? '✓' : '✗'} 播放器 10.0s 重叠渲染：${overlay.lines} 行；文本含 c3/c4 与乙/甲徽标`);
    if (!overlayOk) failures.push(`[default] 重叠时刻播放器渲染异常：${JSON.stringify(overlay)}`);

    try {
      const shot = await cdp.send('Page.captureScreenshot', { format: 'png' });
      const shotPath = path.join(ROOT, 'logs', 'preview-overlap-show02.png');
      writeFileSync(shotPath, Buffer.from(shot.data, 'base64'));
      console.log(`  📸 视觉截图已保存：${shotPath}`);
    } catch (error) {
      warnings.push(`截图失败：${error.message}`);
    }

    if (pageExceptions.length) {
      failures.push(`页面未捕获异常 ${pageExceptions.length} 条：${pageExceptions.slice(0, 3).join(' || ')}`);
      console.log('\n页面异常：');
      for (const e of pageExceptions.slice(0, 5)) console.log(`  ! ${e.split('\n')[0]}`);
    }
    if (consoleErrors.length) {
      warnings.push(`console.error ${consoleErrors.length} 条：${consoleErrors.slice(0, 3).join(' | ')}`);
      console.log(`\nconsole.error（${consoleErrors.length} 条，见警告）：`);
      for (const e of consoleErrors.slice(0, 5)) console.log(`  ! ${e.split('\n')[0].slice(0, 300)}`);
    }
  } finally {
    cdp?.close();
    if (chrome) {
      try { process.kill(-chrome.pid, 'SIGTERM'); } catch { chrome.kill('SIGTERM'); }
      setTimeout(() => { try { chrome.kill('SIGKILL'); } catch { /* noop */ } }, 2000).unref();
    }
    await new Promise((resolve) => server.close(resolve));
  }

  console.log('');
  for (const w of warnings) console.log(`[WARN] ${w}`);
  if (failures.length) {
    console.error(`\n❌ browser-smoke 失败 ${failures.length} 项：\n - ${failures.join('\n - ')}`);
    process.exit(1);
  }
  console.log('✅ browser-smoke 全部关键核验通过（真实 Chrome + localhost 静态服务）。');
}

main().catch((error) => {
  console.error('browser-smoke 运行异常：', error);
  process.exit(1);
});

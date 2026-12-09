#!/usr/bin/env node
// tools/run-browser-tests.mjs
// 启动本机 Chrome（headless）通过 Chrome DevTools Protocol 打开浏览器测试页，
// 轮询页面写出的 data-browser-tests 结果，打印测试日志并以退出码反映成败。
// 不访问任何外部站点；只连接 127.0.0.1 的远程调试端口与本地静态服务。
//
// 用法：node tools/run-browser-tests.mjs [URL]
//   默认 URL：http://127.0.0.1:8123/tests/browser-tests.html

import { spawn } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';

const URL = process.argv[2] || 'http://127.0.0.1:8123/tests/browser-tests.html';
const TIMEOUT_MS = 90_000;

function which(bin) {
  if (bin.includes('/')) return existsSync(bin) ? bin : null;
  const dirs = (process.env.PATH || '').split(path.delimiter);
  for (const dir of dirs) {
    const candidate = path.join(dir, bin);
    if (existsSync(candidate)) return candidate;
  }
  return null;
}

function findChrome() {
  const candidates = [
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    '/Applications/Google Chrome Canary.app/Contents/MacOS/Google Chrome Canary',
    '/Applications/Chromium.app/Contents/MacOS/Chromium',
    '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
    which('google-chrome'),
    which('chromium'),
    which('chromium-browser'),
  ].filter(Boolean);
  return candidates.find((p) => existsSync(p)) || null;
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function fetchJson(url, options) {
  const res = await fetch(url, options);
  if (!res.ok) throw new Error(`HTTP ${res.status} for ${url}`);
  return res.json();
}

async function waitForDevToolsPort(userDataDir, chrome, stderrTail) {
  const portFile = path.join(userDataDir, 'DevToolsActivePort');
  const deadline = Date.now() + 15_000;
  while (Date.now() < deadline) {
    if (chrome.exitCode !== null) {
      throw new Error(`Chrome 提前退出（code=${chrome.exitCode}）。stderr 末尾：\n${stderrTail.join('')}`);
    }
    try {
      const text = readFileSync(portFile, 'utf8').trim();
      const port = text.split('\n')[0];
      if (port) return Number(port);
    } catch {
      // 文件尚未写出
    }
    await sleep(200);
  }
  throw new Error('等待 Chrome DevTools 端口超时');
}

async function findPageTarget(port) {
  const deadline = Date.now() + 20_000;
  while (Date.now() < deadline) {
    try {
      const targets = await fetchJson(`http://127.0.0.1:${port}/json`);
      const page = targets.find((t) => t.type === 'page' && t.webSocketDebuggerUrl
        && (t.url.includes('browser-tests') || t.url === 'about:blank' || t.url.startsWith(URL.split('/').slice(0, 3).join('/'))));
      if (page?.webSocketDebuggerUrl) return page;
    } catch {
      // DevTools HTTP 尚未就绪
    }
    await sleep(300);
  }
  throw new Error('未找到浏览器测试页 target');
}

function connectCdp(wsUrl) {
  const ws = new WebSocket(wsUrl);
  let nextId = 0;
  const pending = new Map();
  const ready = new Promise((resolve, reject) => {
    ws.addEventListener('open', () => resolve());
    ws.addEventListener('error', (e) => reject(new Error('CDP WebSocket 错误')));
  });
  ws.addEventListener('message', (event) => {
    const msg = JSON.parse(event.data);
    if (msg.id && pending.has(msg.id)) {
      pending.get(msg.id)(msg);
      pending.delete(msg.id);
    }
  });
  async function send(method, params = {}) {
    await ready;
    const id = ++nextId;
    const reply = new Promise((resolve) => pending.set(id, resolve));
    ws.send(JSON.stringify({ id, method, params }));
    return reply;
  }
  return {
    send,
    close: () => ws.close(),
  };
}

async function main() {
  const chromePath = findChrome();
  if (!chromePath) {
    console.log('SKIP: 未找到 Chrome/Chromium，跳过自动浏览器测试。');
    console.log('可手动启动静态服务后打开：' + URL);
    process.exit(0);
  }
  console.log(`[browser-tests] 使用浏览器：${chromePath}`);
  console.log(`[browser-tests] 打开：${URL}`);

  const userDataDir = mkdtempSync(path.join(tmpdir(), 'png-credit-cdp-'));
  const stderrTail = [];
  const chrome = spawn(chromePath, [
    '--headless=new',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--remote-debugging-port=0',
    `--user-data-dir=${userDataDir}`,
    URL,
  ], { stdio: ['ignore', 'ignore', 'pipe'] });

  chrome.stderr.on('data', (chunk) => {
    stderrTail.push(String(chunk));
    if (stderrTail.length > 40) stderrTail.shift();
  });

  let cdp = null;
  try {
    const port = await waitForDevToolsPort(userDataDir, chrome, stderrTail);
    console.log(`[browser-tests] DevTools 端口：${port}`);
    const target = await findPageTarget(port);
    cdp = connectCdp(target.webSocketDebuggerUrl);
    await cdp.send('Runtime.enable');

    const pollExpr = `(() => ({
      status: document.documentElement.dataset.browserTests || '',
      summary: (document.querySelector('#summary') || {}).textContent || '',
      log: (document.querySelector('#log') || {}).innerText || '',
      result: window.__BROWSER_TEST_RESULT__ || null,
      appReady: document.body && document.body.dataset ? (document.body.dataset.appReady || '') : '',
      appStatus: document.body && document.body.dataset ? (document.body.dataset.verification || '') : '',
      appSummary: (document.getElementById('verify-status') || {}).textContent || '',
      checklist: (document.getElementById('checklist') || {}).innerText || ''
    }))()`;

    const deadline = Date.now() + TIMEOUT_MS;
    let finalState = null;
    let mode = null;
    while (Date.now() < deadline) {
      await sleep(700);
      const reply = await cdp.send('Runtime.evaluate', {
        expression: pollExpr,
        returnByValue: true,
      });
      const value = reply.result?.result?.value;
      if (!value) continue;
      if (['pass', 'fail', 'error'].includes(value.status)) {
        finalState = value;
        mode = 'browser-tests';
        break;
      }
      if (value.appReady === 'true' && ['passed', 'failed'].includes(value.appStatus)) {
        finalState = value;
        mode = 'app-smoke';
        break;
      }
    }

    if (!finalState) {
      // 最后抓一次页面状态帮助诊断
      const reply = await cdp.send('Runtime.evaluate', { expression: pollExpr, returnByValue: true });
      console.error('✗ 浏览器测试在超时前未写出结果。最后页面状态：');
      console.error(reply.result?.result?.value?.log || reply.result?.result?.value?.checklist || '(无日志)');
      process.exitCode = 1;
      return;
    }

    if (mode === 'app-smoke') {
      console.log('\n----- 主页冒烟核验（index.html） -----');
      console.log(`[app] verify-status：${finalState.appSummary}`);
      console.log(finalState.checklist || '(清单为空)');
      console.log('--------------------------------------\n');
      if (finalState.appStatus === 'passed') {
        console.log('✓ 主页自动载入主样本并完成全部核验');
        process.exitCode = 0;
      } else {
        console.error(`✗ 主页核验未通过（data-verification=${finalState.appStatus}）`);
        process.exitCode = 1;
      }
      return;
    }

    console.log('\n----- 浏览器测试日志 -----');
    console.log(finalState.log || '(页面无日志)');
    console.log('--------------------------\n');
    console.log(`[browser-tests] 页面汇总：${finalState.summary}`);

    if (finalState.status === 'pass') {
      console.log('✓ 浏览器 Canvas 核验全部通过');
      process.exitCode = 0;
    } else {
      console.error(`✗ 浏览器测试未通过（status=${finalState.status}）`);
      process.exitCode = 1;
    }
  } catch (err) {
    console.error('✗ 浏览器测试驱动失败：', err.message);
    if (stderrTail.length) console.error('Chrome stderr:\n' + stderrTail.join(''));
    process.exitCode = 1;
  } finally {
    try { cdp?.close(); } catch {}
    chrome.kill('SIGTERM');
    await sleep(300);
    if (chrome.exitCode === null) chrome.kill('SIGKILL');
    try { rmSync(userDataDir, { recursive: true, force: true }); } catch {}
  }
}

main();

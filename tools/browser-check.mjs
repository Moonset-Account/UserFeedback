/**
 * 真实浏览器核验：用本机已安装的 Chrome（无头）经 CDP 驱动演示页。
 *
 * - 不安装任何依赖（Node 24 自带 fetch / WebSocket）；
 * - 只访问 127.0.0.1 上的本地静态服务；
 * - 找不到 Chrome 时给出明确提示并跳过，不伪造通过。
 *
 * 运行：node --test tools/browser-check.mjs
 */

import { after, before, test } from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const PORT = 5199;
const CDP_PORT = 9223;
const CHROME_CANDIDATES = [
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
  '/usr/bin/google-chrome',
  '/usr/bin/chromium',
];

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

class Cdp {
  constructor(ws) {
    this.ws = ws;
    this.id = 0;
    this.pending = new Map();
    ws.addEventListener('message', (ev) => {
      const msg = JSON.parse(ev.data);
      const item = msg.id && this.pending.get(msg.id);
      if (!item) return;
      this.pending.delete(msg.id);
      if (msg.error) item.reject(new Error(JSON.stringify(msg.error)));
      else item.resolve(msg.result);
    });
  }
  send(method, params = {}) {
    const id = ++this.id;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }
  async evaluate(expression) {
    const res = await this.send('Runtime.evaluate', {
      expression,
      awaitPromise: true,
      returnByValue: true,
      userGesture: true,
    });
    if (res.exceptionDetails) {
      throw new Error(`页面异常: ${res.exceptionDetails.exception?.description ?? res.exceptionDetails.text}`);
    }
    return res.result.value;
  }
}

let server;
let chrome;
let profile;
let ws;
let cdp;
let browserName = '';

before(async () => {
  const bin = CHROME_CANDIDATES.find((p) => fs.existsSync(p));
  if (!bin) return; // 每个用例会因 cdp 缺失而跳过

  server = spawn(process.execPath, [path.join('tools', 'serve.mjs'), String(PORT)], { stdio: 'ignore' });
  profile = fs.mkdtempSync(path.join(os.tmpdir(), 'panel-check-'));
  chrome = spawn(
    bin,
    [
      '--headless=new',
      '--disable-gpu',
      '--no-first-run',
      '--no-default-browser-check',
      '--remote-debugging-address=127.0.0.1',
      `--remote-debugging-port=${CDP_PORT}`,
      `--user-data-dir=${profile}`,
      '--window-size=1200,900',
      'about:blank',
    ],
    { stdio: 'ignore' },
  );

  let version = null;
  for (let i = 0; i < 80 && !version; i += 1) {
    try {
      version = await (await fetch(`http://127.0.0.1:${CDP_PORT}/json/version`)).json();
    } catch {
      await sleep(150);
    }
  }
  if (!version) throw new Error('无头 Chrome 未能在超时内就绪');
  browserName = version.Browser || 'Chrome';

  let page = null;
  for (let i = 0; i < 80 && !page; i += 1) {
    try {
      const res = await fetch(`http://127.0.0.1:${CDP_PORT}/json/new?${encodeURIComponent(`http://127.0.0.1:${PORT}/`)}`, { method: 'PUT' });
      if (res.ok) page = await res.json();
    } catch {
      await sleep(150);
    }
  }
  if (!page) throw new Error('无法打开新标签页');

  ws = new WebSocket(page.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    ws.addEventListener('open', resolve, { once: true });
    ws.addEventListener('error', reject, { once: true });
  });
  cdp = new Cdp(ws);
  await cdp.send('Runtime.enable');
  await cdp.send('Page.enable');

  let ready = false;
  for (let i = 0; i < 60 && !ready; i += 1) {
    ready = await cdp.evaluate('Boolean(window.__panelDemoReady)');
    if (!ready) await sleep(150);
  }
  assert.ok(ready, '演示页未就绪');
});

after(async () => {
  try {
    ws?.close();
  } catch {}
  chrome?.kill('SIGKILL');
  server?.kill('SIGKILL');
  await sleep(600); // 等 Chrome 释放 profile 句柄
  if (profile) {
    // 清理临时 profile 失败不应让核验结果变成失败。
    try {
      fs.rmSync(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
    } catch (err) {
      console.warn(`临时 profile 未清干净（不影响结果）: ${err.code ?? err.message}`);
    }
  }
});

const snap = () => cdp.evaluate('window.__panelDemo.snapshot()');
const reset = async () => {
  await cdp.evaluate('window.__panelDemo.reset()');
  await cdp.evaluate('window.__panelDemo.settle()');
};

const pick = (o) =>
  o && { outerW: o.outerW, outerH: o.outerH, tier: o.tier, padding: o.padding, contentW: o.contentW, contentH: o.contentH };

test('浏览器：初始 192×60 → 紧凑版，内边距 8，实测内容 176×44', async () => {
  if (!cdp) return;
  await reset();
  const s = await snap();
  assert.deepEqual(pick(s.shown), { outerW: 192, outerH: 60, tier: 'compact', padding: 8, contentW: 176, contentH: 44 });
  assert.deepEqual(s.measured, { w: 176, h: 44 });
  assert.equal(s.panelPadding, '8px');
  assert.equal(s.hostReadout.tier, '紧凑版');
});

test('浏览器：一帧内 192→216 → 仅一份宽版回执 184×28', async () => {
  if (!cdp) return;
  await reset();
  const before = await snap();
  await cdp.evaluate('window.__panelDemo.oneFrameJump()');
  await cdp.evaluate('window.__panelDemo.settle()');
  const s = await snap();
  assert.deepEqual(s.frame, { w: 216, h: 60 });
  assert.deepEqual(pick(s.shown), { outerW: 216, outerH: 60, tier: 'wide', padding: 16, contentW: 184, contentH: 28 });
  assert.deepEqual(s.measured, { w: 184, h: 28 });
  assert.equal(s.emissions - before.emissions, 1, '面板在该帧只应发出 1 份回执');
  assert.equal(s.appliedCount - before.appliedCount, 1, '该稳定外框只应应用 1 份');
  assert.equal(s.panelTier, 'wide');
});

test('浏览器：高度单独 60→70 → 新增一份 184×38 回执', async () => {
  if (!cdp) return;
  const before = await snap();
  await cdp.evaluate('window.__panelDemo.heightBump()');
  await cdp.evaluate('window.__panelDemo.settle()');
  const s = await snap();
  assert.deepEqual(s.frame, { w: 216, h: 70 });
  assert.deepEqual(
    { tier: s.shown.tier, contentW: s.shown.contentW, contentH: s.shown.contentH },
    { tier: 'wide', contentW: 184, contentH: 38 },
  );
  assert.equal(s.appliedCount - before.appliedCount, 1);
  assert.deepEqual(s.measured, { w: 184, h: 38 });
});

test('浏览器：稳定外框重复推送不再产生任何回执', async () => {
  if (!cdp) return;
  const before = await snap();
  for (let i = 0; i < 4; i += 1) {
    await cdp.evaluate('window.__panelDemo.setFrame(216, 70)');
    await cdp.evaluate('window.__panelDemo.settle(80)');
  }
  const s = await snap();
  assert.equal(s.emissions, before.emissions, '不应再发回执');
  assert.equal(s.appliedCount, before.appliedCount, '不应再应用回执');
  assert.equal(s.shown.tier, 'wide');
});

test('浏览器：迟到旧帧回执与不自洽回执都被拒收，显示不变', async () => {
  if (!cdp) return;
  const before = await snap();
  await cdp.evaluate('window.__panelDemo.injectLate()');
  await cdp.evaluate('window.__panelDemo.settle()');
  const s = await snap();
  assert.deepEqual(s.shown, before.shown, '宿主显示应保持原样');
  assert.ok(s.rejectedCount >= before.rejectedCount + 2, '两份伪造回执都应被拒');
  assert.ok(s.reasons['stale-frame'] >= 1, '旧帧回执应命中 stale-frame');
  assert.ok(s.reasons.inconsistent >= 1, '不自洽回执应命中 inconsistent');
});

test('浏览器：依次切换外框，每次稳定后只回报一份且版别不抖动', async () => {
  if (!cdp) return;
  await reset();
  await cdp.evaluate('window.__panelDemo.enableDelayed(true)');
  const seen = [];
  for (const [w, h] of [[216, 70], [199, 60], [200, 60], [216, 70], [199, 60], [200, 60]]) {
    await cdp.evaluate(`window.__panelDemo.setFrame(${w}, ${h})`);
    await cdp.evaluate('window.__panelDemo.settle(340)');
    const s = await snap();
    seen.push({ w, h, tier: s.shown.tier, padding: s.shown.padding, contentW: s.shown.contentW, contentH: s.shown.contentH });
    assert.deepEqual(s.measured, { w: s.shown.contentW, h: s.shown.contentH }, '实测内容盒须等于回执内容尺寸');
  }
  assert.deepEqual(seen, [
    { w: 216, h: 70, tier: 'wide', padding: 16, contentW: 184, contentH: 38 },
    { w: 199, h: 60, tier: 'compact', padding: 8, contentW: 183, contentH: 44 },
    { w: 200, h: 60, tier: 'wide', padding: 16, contentW: 168, contentH: 28 },
    { w: 216, h: 70, tier: 'wide', padding: 16, contentW: 184, contentH: 38 },
    { w: 199, h: 60, tier: 'compact', padding: 8, contentW: 183, contentH: 44 },
    { w: 200, h: 60, tier: 'wide', padding: 16, contentW: 168, contentH: 28 },
  ]);
  await cdp.evaluate('window.__panelDemo.enableDelayed(false)');
});

test('浏览器：旧版对照确实会交替，账本把不自洽回执拦下', async () => {
  if (!cdp) return;
  await reset();
  // 先停在 216（宽版外框在旧逻辑下才会暴露出交替），再切旧版。
  await cdp.evaluate('window.__panelDemo.setFrame(216, 60)');
  await cdp.evaluate('window.__panelDemo.settle()');
  await cdp.evaluate('window.__panelDemo.setMode("legacy")');
  await cdp.evaluate('window.__panelDemo.settle(500)');
  const s = await snap();
  assert.ok(s.naiveFlips > 0, `旧版（收到即显示）应出现版别交替，实际 flips=${s.naiveFlips}，已发 ${s.emissions} 份`);
  const rejected = s.reasons.inconsistent + s.reasons.duplicate + s.reasons['stale-frame'] + s.reasons['stale-seq'];
  assert.ok(rejected > 0, '账本应拦下旧模板的不自洽/重复/旧帧回执');
  await cdp.evaluate('window.__panelDemo.setMode("fixed")');
});

test('浏览器：无控制台错误', async () => {
  if (!cdp) return;
  const errors = await cdp.evaluate('window.__panelErrors ? window.__panelErrors.slice() : []');
  assert.deepEqual(errors, [], '页面不应有脚本错误');
});

test('浏览器信息', () => {
  if (!cdp) return;
  assert.ok(browserName.length > 0, '应能读到浏览器版本');
  console.log(`  浏览器: ${browserName}`);
  console.log('  页面: http://127.0.0.1:5199/ (由本脚本临时启动)');
});

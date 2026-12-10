// 浏览器端测试：真实 Chrome + 真实 HTTP 服务 + 真实 DOM 断言。
// 只访问本机 127.0.0.1，不联网、不加载外部资源。
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { startServer } from '../tools/serve.mjs';
import { launchChrome, openPage, findChrome } from '../tools/chrome.js';

let server;
let chrome;
let page;
let origin;
let chromeAvailable = true;

before(async () => {
  if (!(await findChrome())) {
    chromeAvailable = false;
    return;
  }
  server = await startServer({ port: 0 });
  origin = server.origin;
  chrome = await launchChrome();
  page = await openPage(chrome.origin);
  await page.send('Runtime.enable');
  await page.send('Page.enable');
  // 在导航前注入错误收集器，保证重新加载后仍然生效。
  await page.send('Page.addScriptToEvaluateOnNewDocument', {
    source: `
      window.__navErrors = [];
      window.addEventListener('error', (e) => window.__navErrors.push(String(e.message)));
      window.addEventListener('unhandledrejection', (e) => window.__navErrors.push('rejection: ' + String(e.reason)));
    `,
  });
  await page.send('Page.navigate', { url: `${origin}/` });
  await page.waitFor(
    'document.readyState === "complete" && typeof window.__desk === "object"',
    { label: '页面与 __desk 接口就绪' },
  );
}, { timeout: 30_000 });

after(async () => {
  if (page) page.close();
  if (chrome) await chrome.close();
  if (server) await server.close();
});

function vpState(state, id) {
  return state.viewports.find((v) => v.id === id);
}

test('真实页面：两个视口停稳后都显示分辨率、左闭右开区间与双声部读数', async (t) => {
  if (!chromeAvailable) return t.skip('本机没有 Chrome/Chromium');

  await page.evaluate('__desk.reset({ mode: "fast", frame: 4096 })');
  await page.evaluate('__desk.whenSettled()');

  const domA = await page.evaluate(`
    (() => {
      const el = document.querySelector('[data-viewport="overview-window"]');
      return {
        status: el.dataset.status,
        resolution: el.querySelector('[data-role="resolution"]').textContent,
        resolutionText: el.querySelector('[data-role="resolution-text"]').textContent,
        interval: el.querySelector('[data-role="interval"]').textContent,
        block: el.querySelector('[data-role="block"]').textContent,
        left: el.querySelector('[data-role="left"]').textContent,
        right: el.querySelector('[data-role="right"]').textContent,
        statusText: el.querySelector('[data-role="status"]').textContent,
      };
    })()
  `);
  assert.equal(domA.status, 'settled');
  assert.equal(domA.statusText, '已停稳');
  assert.match(domA.resolution, /概览\s*4096 帧\/块/);
  assert.equal(domA.interval, '[3072, 5120)');
  assert.equal(domA.block, 'coarse#1 · [4096, 8192)');
  assert.match(domA.left, /^\d+\.\d{2}$/);
  assert.match(domA.right, /^\d+\.\d{2}$/);
  assert.notEqual(domA.left, domA.right);

  const domB = await page.evaluate(`
    (() => {
      const el = document.querySelector('[data-viewport="detail-window"]');
      return {
        status: el.dataset.status,
        resolution: el.querySelector('[data-role="resolution"]').textContent,
        interval: el.querySelector('[data-role="interval"]').textContent,
        block: el.querySelector('[data-role="block"]').textContent,
        left: el.querySelector('[data-role="left"]').textContent,
        right: el.querySelector('[data-role="right"]').textContent,
      };
    })()
  `);
  assert.equal(domB.status, 'settled');
  assert.match(domB.resolution, /精细\s*1024 帧\/块/);
  assert.equal(domB.interval, '[4096, 6144)');
  assert.equal(domB.block, 'fine#4 · [4096, 5120)');
  assert.notEqual(domB.left, domB.right);

  const state = await page.evaluate('__desk.getState()');
  // A 覆盖 [3072,5120) → coarse#0、coarse#1（1024 字节）；
  // B 覆盖 [4096,6144) → fine#4、fine#5（4096 字节）。
  assert.equal(state.stats.bodyBytes, 1024 + 4096);
  assert.ok(state.stats.bodyBytes <= 7168);
  // 瀑布：每块一条
  assert.deepEqual([...new Set(state.stats.requestKeys)], state.stats.requestKeys);
});

test('真实页面：慢网络下精细窗可读后不会被迟到的概览盖回', async (t) => {
  if (!chromeAvailable) return t.skip('本机没有 Chrome/Chromium');

  await page.evaluate('__desk.reset({ mode: "slow", frame: 4096 })');
  // 精细 80ms 已到，概览 1200ms 仍在路上。
  await page.evaluate('__desk.whenViewportSettled("detail-window")');
  await page.evaluate(`
    (() => new Promise((resolve) => {
      const deadline = Date.now() + 800;
      const tick = () => {
        const s = __desk.getState();
        const b = s.viewports.find((v) => v.id === "detail-window");
        if (b.status === "settled" || Date.now() > deadline) resolve();
        else setTimeout(tick, 20);
      };
      tick();
    }))()
  `);

  const beforeLate = await page.evaluate(`
    (() => {
      const el = document.querySelector('[data-viewport="detail-window"]');
      const a = document.querySelector('[data-viewport="overview-window"]');
      return {
        bStatus: el.dataset.status,
        bResolution: el.querySelector('[data-role="resolution"]').textContent,
        bBlock: el.querySelector('[data-role="block"]').textContent,
        bLeft: el.querySelector('[data-role="left"]').textContent,
        bRight: el.querySelector('[data-role="right"]').textContent,
        aStatus: a.dataset.status,
      };
    })()
  `);
  assert.equal(beforeLate.bStatus, 'settled', '精细窗应已停稳');
  assert.match(beforeLate.bResolution, /精细/);
  assert.equal(beforeLate.bBlock, 'fine#4 · [4096, 5120)');
  assert.equal(beforeLate.aStatus, 'loading', '此时概览仍应在路上（慢网络）');

  // 等概览的迟到响应到达。
  await page.evaluate('__desk.whenSettled()');
  const afterLate = await page.evaluate(`
    (() => {
      const el = document.querySelector('[data-viewport="detail-window"]');
      const a = document.querySelector('[data-viewport="overview-window"]');
      return {
        bStatus: el.dataset.status,
        bResolution: el.querySelector('[data-role="resolution"]').textContent,
        bBlock: el.querySelector('[data-role="block"]').textContent,
        bLeft: el.querySelector('[data-role="left"]').textContent,
        bRight: el.querySelector('[data-role="right"]').textContent,
        aStatus: a.dataset.status,
        aBlock: a.querySelector('[data-role="block"]').textContent,
      };
    })()
  `);
  assert.equal(afterLate.bStatus, 'settled');
  assert.match(afterLate.bResolution, /精细/, '迟到的概览不得把精细窗盖回概览');
  assert.equal(afterLate.bBlock, 'fine#4 · [4096, 5120)');
  assert.equal(afterLate.bLeft, beforeLate.bLeft);
  assert.equal(afterLate.bRight, beforeLate.bRight);
  assert.equal(afterLate.aStatus, 'settled');
  assert.equal(afterLate.aBlock, 'coarse#1 · [4096, 8192)');
});

test('真实页面：游标恰在块末端 4096 时归入新块（视觉与状态一致）', async (t) => {
  if (!chromeAvailable) return t.skip('本机没有 Chrome/Chromium');

  // 精细窗取 [3072, 5120)：4095 属于 fine#3，恰在 4096 时归入 fine#4。
  await page.evaluate(`
    __desk.reset({
      mode: "fast",
      frame: 4096,
      viewports: [
        { id: "overview-window", resolution: "coarse", interval: [3072, 5120] },
        { id: "detail-window", resolution: "fine", interval: [3072, 5120] },
      ],
    })
  `);
  await page.evaluate('__desk.whenSettled()');
  let state = await page.evaluate('__desk.getState()');
  assert.equal(vpState(state, 'overview-window').currentKey, 'coarse#1');
  assert.equal(vpState(state, 'detail-window').currentKey, 'fine#4');

  await page.evaluate(`
    (() => {
      const input = document.getElementById('cursor-number');
      input.value = '4095';
      input.dispatchEvent(new Event('change', { bubbles: true }));
    })()
  `);
  await page.evaluate('__desk.whenSettled()');
  state = await page.evaluate('__desk.getState()');
  assert.equal(vpState(state, 'overview-window').currentKey, 'coarse#0');
  assert.equal(vpState(state, 'detail-window').currentKey, 'fine#3');
  const dom = await page.evaluate(`
    (() => {
      const el = document.querySelector('[data-viewport="detail-window"]');
      return el.querySelector('[data-role="block"]').textContent;
    })()
  `);
  assert.equal(dom, 'fine#3 · [3072, 4096)');

  await page.evaluate(`
    (() => {
      const input = document.getElementById('cursor-number');
      input.value = '4096';
      input.dispatchEvent(new Event('change', { bubbles: true }));
    })()
  `);
  await page.evaluate('__desk.whenSettled()');
  state = await page.evaluate('__desk.getState()');
  assert.equal(vpState(state, 'overview-window').currentKey, 'coarse#1');
  assert.equal(vpState(state, 'detail-window').currentKey, 'fine#4');
  // 画布确实被重绘：4096 的游标线落在精细块 #4 内（并非空画布）
  const ink = await page.evaluate(`
    (() => {
      const canvas = document.querySelector('[data-viewport="detail-window"] [data-role="canvas"]');
      const ctx = canvas.getContext('2d');
      const data = ctx.getImageData(0, 0, canvas.width, canvas.height).data;
      let distinct = new Set();
      for (let i = 0; i < data.length; i += 4) {
        distinct.add(data[i] + ',' + data[i + 1] + ',' + data[i + 2]);
      }
      return distinct.size;
    })()
  `);
  assert.ok(ink > 5, `画布应包含多条曲线与游标，实际颜色数 ${ink}`);
});

test('真实页面：方向相反的拖动各自保持分辨率、区间与读数', async (t) => {
  if (!chromeAvailable) return t.skip('本机没有 Chrome/Chromium');

  await page.evaluate('__desk.reset({ mode: "fast", frame: 4096 })');
  await page.evaluate('__desk.whenSettled()');

  // 通过真实按钮触发：A 左移 1024，B 右移 1024。
  await page.evaluate(`
    (document.querySelector('[data-viewport="overview-window"] [data-pan="-1024"]')).click()
  `);
  await page.evaluate(`
    (document.querySelector('[data-viewport="detail-window"] [data-pan="1024"]')).click()
  `);
  await page.evaluate('__desk.whenSettled()');

  const state = await page.evaluate('__desk.getState()');
  const A = vpState(state, 'overview-window');
  const B = vpState(state, 'detail-window');
  assert.equal(A.resolution, 'coarse');
  assert.deepEqual(A.interval, [2048, 4096]);
  assert.equal(B.resolution, 'fine');
  assert.deepEqual(B.interval, [5120, 7168]);
  // 游标 4096 不在任一区间内时，各视口夹到自己的区间端点上。
  assert.equal(A.currentKey, 'coarse#0');
  assert.equal(B.currentKey, 'fine#5');
  assert.equal(A.blockInterval[1], 4096);
  assert.equal(B.blockInterval[0], 5120);

  const dom = await page.evaluate(`
    (() => {
      const grab = (id) => {
        const el = document.querySelector('[data-viewport="' + id + '"]');
        return {
          resolution: el.querySelector('[data-role="resolution"]').textContent,
          interval: el.querySelector('[data-role="interval"]').textContent,
          left: el.querySelector('[data-role="left"]').textContent,
          right: el.querySelector('[data-role="right"]').textContent,
        };
      };
      return { A: grab('overview-window'), B: grab('detail-window') };
    })()
  `);
  assert.match(dom.A.resolution, /概览/);
  assert.equal(dom.A.interval, '[2048, 4096)');
  assert.match(dom.B.resolution, /精细/);
  assert.equal(dom.B.interval, '[5120, 7168)');
  assert.notEqual(dom.A.left, dom.B.left);
  assert.notEqual(dom.B.left, dom.B.right);
});

test('真实页面：冷会话预算 7168 字节在界面上可见且不越界', async (t) => {
  if (!chromeAvailable) return t.skip('本机没有 Chrome/Chromium');

  await page.evaluate('__desk.reset({ mode: "fast", frame: 4096 })');
  await page.evaluate('__desk.whenSettled()');
  const firstBytes = await page.evaluate(`
    Number(document.querySelector('[data-role="bytes"]').textContent)
  `);
  // 初始：A 覆盖 [3072,5120)（coarse#0/#1 = 1024）+
  //       B 覆盖 [4096,6144)（fine#4/#5 = 4096）= 5120
  assert.equal(firstBytes, 5120);

  // 精细窗换到另一个可能位置 [3072, 5120)，新增 fine#3。
  await page.evaluate(`
    __desk.configureViewport('detail-window', { interval: [3072, 5120] })
  `);
  await page.evaluate('__desk.whenSettled()');
  const state = await page.evaluate('__desk.getState()');
  assert.equal(state.stats.bodyBytes, 7168);
  const shown = await page.evaluate(`
    (() => {
      const el = document.querySelector('[data-role="bytes"]');
      return { text: el.textContent, over: el.dataset.overBudget };
    })()
  `);
  assert.equal(shown.text, '7168');
  assert.equal(shown.over, 'false');
  assert.deepEqual(
    [...new Set(state.stats.requestKeys)].sort(),
    ['coarse#0', 'coarse#1', 'fine#3', 'fine#4', 'fine#5'],
  );
  assert.equal(state.stats.requestCount, 5);
});

test('真实页面：仅概览时正文不超过 1024 字节', async (t) => {
  if (!chromeAvailable) return t.skip('本机没有 Chrome/Chromium');

  // 冷会话直接以“两个视口都是概览”启动，避免精细块先入列。
  await page.evaluate(`
    __desk.reset({
      mode: "fast",
      frame: 4096,
      viewports: [
        { id: "overview-window", resolution: "coarse", interval: [3072, 5120] },
        { id: "detail-window", resolution: "coarse", interval: [4096, 6144] },
      ],
    })
  `);
  await page.evaluate('__desk.whenSettled()');
  const state = await page.evaluate('__desk.getState()');
  assert.equal(state.stats.bodyBytes, 1024);
  assert.deepEqual(state.stats.requestKeys.sort(), ['coarse#0', 'coarse#1']);
});

test('真实页面：没有加载失败或错误音效（页面无运行时错误）', async (t) => {
  if (!chromeAvailable) return t.skip('本机没有 Chrome/Chromium');
  const errors = await page.evaluate('window.__navErrors');
  assert.deepEqual(errors, [], '页面不应出现运行时错误');
});

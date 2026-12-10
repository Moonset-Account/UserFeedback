// 浏览器入口的端到端冒烟测试：用一个最小 DOM 桩加载真实的 app.js，
// 只替换“画像素”的 DOM 细节，其余流程（取页、去重、装配、换卷）都是生产代码。
// 目的：把“打开本地页面点两下”这件事，变成可重复、可断言的自动化测试。

import test from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from '../server.js';
import { buildPage, PAGE_SIZE, PAGE_COUNT } from '../public/page-bytes.js';

const PORT = 4455;
const ORIGIN = `http://127.0.0.1:${PORT}`;

// ---------------- 最小 DOM 桩 ----------------
class StubClassList {
  constructor(node) { this.node = node; this.set = new Set(); }
  add(name) { this.set.add(name); }
  contains(name) { return this.set.has(name); }
}

class StubNode {
  constructor(tag = 'div', id = '') {
    this.tagName = tag.toUpperCase();
    this.id = id;
    this.children = [];
    this.parent = null;
    this.dataset = {};
    this.style = {};
    this.classList = new StubClassList(this);
    this._html = '';
    this._text = '';
    this._listeners = new Map();
    this.value = '';
    this.selectedIndex = 0;
    this.options = [];
    this.queryMap = new Map();
  }
  set innerHTML(html) { this._html = html; }
  get innerHTML() { return this._html; }
  set textContent(text) { this._text = text; }
  get textContent() { return this._text; }
  replaceChildren(...nodes) {
    this.children = [];
    for (const n of nodes) this.append(n);
  }
  append(node) { node.parent = this; this.children.push(node); }
  addEventListener(type, fn) {
    if (!this._listeners.has(type)) this._listeners.set(type, []);
    this._listeners.get(type).push(fn);
  }
  emit(type) { for (const fn of this._listeners.get(type) ?? []) fn({ type, target: this }); }
  click() { this.emit('click'); }
  querySelector(selector) {
    // 桩里不解析 HTML，任何子元素查询都返回同一个稳定占位节点。
    if (!this.queryMap.has(selector)) {
      const node = new StubNode('div');
      node.parent = this;
      this.queryMap.set(selector, node);
    }
    return this.queryMap.get(selector);
  }
  descendants() {
    const out = [];
    for (const c of this.children) out.push(c, ...c.descendants());
    return out;
  }
}

class StubDocument {
  constructor() {
    this.byId = new Map();
    this.createdSlots = new Map(); // `${holderId}:${pageNo}` -> node
  }
  getElementById(id) {
    if (!this.byId.has(id)) this.byId.set(id, new StubNode('div', id));
    return this.byId.get(id);
  }
  createElement(tag) {
    const node = new StubNode(tag);
    const holderId = node.id;
    return node;
  }
  querySelector(selector) {
    const m = /^#([a-zA-Z0-9_-]+)\s+\.slot\[data-page-no="(\d+)"\]$/.exec(selector);
    if (m) return this.createdSlots.get(`${m[1]}:${m[2]}`) ?? null;
    return null;
  }
}

function installDom() {
  const document = new StubDocument();

  // 卷选择器：A/B/C，默认 A。
  const volume = document.getElementById('volume');
  volume.value = 'A';
  volume.options = [{ value: 'A' }, { value: 'B' }, { value: 'C' }];
  volume.selectedIndex = 0;

  for (const id of ['openBtn', 'demoBtn', 'switchBtn', 'd0', 'd1', 'd2', 'metrics', 'log',
    'slots-preview', 'slots-lens', 'slots-strip',
    'summary-preview', 'summary-lens', 'summary-strip']) {
    document.getElementById(id);
  }
  for (const id of ['d0', 'd1', 'd2']) document.getElementById(id).value = '0';

  // buildSlots 通过 append 生成槽位；把每个槽位按 (holder, pageNo) 注册，供 querySelector 命中。
  const originalAppend = StubNode.prototype.append;
  for (const holder of ['slots-preview', 'slots-lens', 'slots-strip']) {
    document.getElementById(holder).append = function append(node) {
      if (node.dataset?.pageNo !== undefined) {
        document.createdSlots.set(`${holder}:${node.dataset.pageNo}`, node);
      }
      return originalAppend.call(this, node);
    };
  }

  globalThis.document = document;
  return document;
}

// 让 app.js 里的相对路径 fetch('/api/page?...') 落到本次测试的本地服务上。
function installRelativeFetch() {
  const realFetch = globalThis.fetch;
  globalThis.fetch = (input, init) => {
    if (typeof input === 'string' && input.startsWith('/')) {
      return realFetch(ORIGIN + input, init);
    }
    return realFetch(input, init);
  };
  return () => { globalThis.fetch = realFetch; };
}

function slotNodes(document, viewKey) {
  return [...document.createdSlots.entries()]
    .filter(([k]) => k.startsWith(`${viewKey}:`))
    .sort(([a], [b]) => Number(a.split(':')[1]) - Number(b.split(':')[1]))
    .map(([, node]) => node);
}

function waitFor(predicate, { timeout = 2000, interval = 20 } = {}) {
  return new Promise((resolve, reject) => {
    const started = Date.now();
    const tick = () => {
      let ok = false;
      try { ok = predicate(); } catch { ok = false; }
      if (ok) return resolve();
      if (Date.now() - started > timeout) return reject(new Error('等待超时'));
      setTimeout(tick, interval);
    };
    tick();
  });
}

function countMatches(text, needle) {
  return text.split(needle).length - 1;
}

let server;
let restoreFetch;

test.before(async () => {
  server = createServer();
  await new Promise((resolve) => server.listen(PORT, '127.0.0.1', resolve));
});

test.after(async () => {
  restoreFetch?.();
  await new Promise((resolve) => server.close(resolve));
  delete globalThis.document;
});

test('浏览器入口：冷开卷 → 三控件并发读 → 三处全部原样、装配按原请求序', async () => {
  installDom();
  restoreFetch = installRelativeFetch();
  await import('../public/app.js'); // 导入即运行初始化并绑定按钮

  document.getElementById('demoBtn').click();
  await waitFor(() => {
    const metrics = document.getElementById('metrics');
    return metrics.innerHTML.includes('装配序 = 原请求序') &&
      metrics.innerHTML.includes('<div class="v">是</div>');
  });

  const metrics = document.getElementById('metrics').innerHTML;
  assert.match(metrics, /<div class="v">3072 B<\/div>/, '正文总字节应为 3072 B');
  assert.match(metrics, /<div class="v">3<\/div>/, '只发 3 次页请求');
  assert.match(metrics, /全部原样/, '逐字节比对通过');

  for (const view of ['preview', 'lens', 'strip']) {
    const slots = slotNodes(document, `slots-${view}`);
    assert.equal(slots.length, view === 'lens' ? 2 : view === 'preview' ? 2 : 1, `${view} 槽位数`);
    for (const slot of slots) {
      assert.equal(slot.dataset.state, 'done', `${view} 页 ${slot.dataset.pageNo} 应已填充`);
      assert.match(slot.querySelector('.meta').innerHTML, /原样/);
    }
  }
  const log = document.getElementById('log').textContent;
  assert.match(log, /本轮结束/);
  assert.match(log, /回包次序/);
  assert.match(log, /装配次序 \[#1, #2, #3\]/);
});

test('浏览器入口边界：回包延迟打乱次序，界面仍按原请求序装配', async () => {
  const logNode = document.getElementById('log');
  const before = countMatches(logNode.textContent, '本轮结束');
  document.getElementById('d0').value = '300'; // 预览层最慢
  document.getElementById('d1').value = '0';
  document.getElementById('d2').value = '0';
  document.getElementById('demoBtn').click();

  await waitFor(() => countMatches(logNode.textContent, '本轮结束') > before);
  const log = logNode.textContent;
  const lastRun = log.slice(log.lastIndexOf('本轮结束'));
  assert.match(lastRun, /装配次序 \[#1, #2, #3\]/);
  assert.doesNotMatch(lastRun, /回包次序 \[#1, #2, #3\]/, '回包次序应被延迟打乱');
  const metrics = document.getElementById('metrics').innerHTML;
  assert.match(metrics, /全部原样/);
  assert.match(metrics, /<div class="v">3072 B<\/div>/);
  assert.match(metrics, /<div class="v">是<\/div>/);
});

test('浏览器入口边界：开卷中途换卷，旧结果作废且新卷内容独立', async () => {
  document.getElementById('d0').value = '200';
  document.getElementById('d1').value = '200';
  document.getElementById('d2').value = '200';
  document.getElementById('switchBtn').click(); // 600ms 后自动换卷
  await waitFor(() => document.getElementById('log').textContent.includes('中途换卷'), { timeout: 2000 });
  await waitFor(() => {
    const text = document.getElementById('log').textContent;
    const after = text.slice(text.lastIndexOf('中途换卷'));
    return after.includes('开卷 B');
  });

  // 换卷后旧槽位应被标为作废，而不是显示旧卷内容。
  for (const view of ['preview', 'lens', 'strip']) {
    const slots = slotNodes(document, `slots-${view}`);
    for (const slot of slots) {
      assert.equal(slot.dataset.state, 'error');
      assert.match(slot.querySelector('.meta').innerHTML, /已作废/);
    }
  }
  const log = document.getElementById('log').textContent;
  assert.match(log, /开卷 B（第 \d+ 代）/);
  assert.match(log, /中途换卷/);
  for (const view of ['preview', 'lens', 'strip']) {
    assert.match(document.getElementById(`summary-${view}`).textContent, /作废：属于卷 A/);
  }
});

test('浏览器入口：页面源码通过静态入口可取到（与 Node 冒烟一致）', async () => {
  for (const p of ['/', '/app.js', '/run-model.js', '/page-store.js', '/page-bytes.js']) {
    const res = await fetch(`${ORIGIN}${p}`);
    assert.equal(res.status, 200, p);
  }
  const app = await (await fetch(`${ORIGIN}/app.js`)).text();
  assert.match(app, /from '\.\/run-model\.js'/);
});

test('合成页自检：第 1/2/3 页均 1024 字节且彼此不同', () => {
  const pages = [1, 2, 3].map((p) => buildPage('A', p));
  for (const page of pages) assert.equal(page.byteLength, PAGE_SIZE);
  assert.notDeepEqual(Array.from(pages[0]), Array.from(pages[1]));
  assert.notDeepEqual(Array.from(pages[1]), Array.from(pages[2]));
  assert.equal(PAGE_SIZE * PAGE_COUNT, 65536, '整卷 64 KiB');
});

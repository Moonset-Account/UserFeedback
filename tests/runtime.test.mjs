/**
 * 在 Node 中以最小 DOM 替身运行 PanelRuntime 的真实代码路径：
 * 宿主一帧内多次 setFrame → 帧末只结一次 → 只发一份回执。
 */

import test from 'node:test';
import assert from 'node:assert/strict';
import { FakeElement, FakeRaf } from './fake-dom.mjs';

// 必须在 import panel-runtime 之前装好全局。
const raf = new FakeRaf();
globalThis.requestAnimationFrame = raf.request;
globalThis.cancelAnimationFrame = raf.cancel;
let resizeCallback = null;
globalThis.ResizeObserver = class {
  constructor(cb) {
    resizeCallback = cb;
  }
  observe() {}
  disconnect() {}
};

const { PanelRuntime } = await import('../public/js/panel-runtime.js');

function makeHarness() {
  const panel = new FakeElement('panel');
  const content = new FakeElement('content');
  const sent = [];

  // 浏览器里 content 的实测宽高 = 外框 - 2×内边距（border-box 外框 + padding）。
  const measure = () => {
    const w = Number.parseInt(panel.style.width || '0', 10);
    const h = Number.parseInt(panel.style.height || '0', 10);
    const p = Number.parseInt(panel.style.padding || '0', 10);
    content.setBox(Math.max(0, w - 2 * p), Math.max(0, h - 2 * p));
  };
  const origSet = content.getBoundingClientRect.bind(content);
  content.getBoundingClientRect = () => {
    measure();
    return origSet();
  };

  const runtime = new PanelRuntime({
    panelEl: panel,
    contentEl: content,
    send: (r) => sent.push(r),
    clock: () => raf.time,
  });
  return { panel, content, sent, runtime, raf, notifyResize: () => resizeCallback?.() };
}

test('一帧内 192→216 只发出最终一份宽版回执，内容尺寸为实测值', () => {
  const h = makeHarness();
  h.runtime.setFrame(192, 60);
  h.runtime.setFrame(216, 60);
  assert.equal(h.sent.length, 0, '帧末之前不应发回执');
  h.raf.tick();
  assert.equal(h.sent.length, 1);
  const r = h.sent[0];
  assert.equal(r.tier, 'wide');
  assert.deepEqual([r.outerW, r.outerH, r.contentW, r.contentH], [216, 60, 184, 28]);
  assert.equal(h.panel.style.padding, '16px');
});

test('同一稳定外框重复 setFrame 不再发回执', () => {
  const h = makeHarness();
  h.runtime.setFrame(216, 60);
  h.raf.tick();
  assert.equal(h.sent.length, 1);
  for (let i = 0; i < 5; i += 1) {
    h.runtime.setFrame(216, 60);
    h.raf.tick();
  }
  assert.equal(h.sent.length, 1);
});

test('高度单独变化会补发一份新回执', () => {
  const h = makeHarness();
  h.runtime.setFrame(216, 60);
  h.raf.tick();
  h.runtime.setFrame(216, 70);
  h.raf.tick();
  assert.equal(h.sent.length, 2);
  assert.deepEqual(
    h.sent.map((r) => [r.outerW, r.outerH, r.tier, r.contentW, r.contentH]),
    [
      [216, 60, 'wide', 184, 28],
      [216, 70, 'wide', 184, 38],
    ],
  );
  assert.ok(h.sent[1].seq > h.sent[0].seq, '回执序号须递增');
});

test('跨越 200 分界时版别与内边距同步切换', () => {
  const h = makeHarness();
  h.runtime.setFrame(199, 60);
  h.raf.tick();
  h.runtime.setFrame(200, 60);
  h.raf.tick();
  assert.deepEqual(
    h.sent.map((r) => [r.tier, r.padding, r.contentW]),
    [
      ['compact', 8, 183],
      ['wide', 16, 168],
    ],
  );
});

test('外框缩小到内边距以下，实测内容宽被钳到 0 且不为负', () => {
  const h = makeHarness();
  h.runtime.setFrame(0, 0);
  h.raf.tick();
  const r = h.sent[0];
  assert.equal(r.tier, 'compact');
  assert.equal(r.contentW, 0);
  assert.equal(r.contentH, 0);
});

test('旧版模式对照：216 外框上按内容宽选版会来回切换', () => {
  const h = makeHarness();
  h.runtime.setMode('legacy');
  // 旧版每帧都会重算一遍（demo 的 driveLegacy 就是这样驱动的）。
  for (let i = 0; i < 6; i += 1) h.runtime.setFrame(216, 60);
  const tiers = h.sent.map((r) => r.tier);
  assert.ok(new Set(tiers).size > 1, `旧逻辑应产生交替，实际 ${JSON.stringify(tiers)}`);
  assert.ok(h.sent.some((r) => r.outerW === 216 && r.tier === 'compact'), '旧逻辑会在 216 外框上报紧凑版');
  assert.ok(sentMismatch(h.sent), '旧逻辑回报的内容宽与外框-内边距不符');

  function sentMismatch(list) {
    const expected = list.map((r) => Math.max(0, r.outerW - r.padding * 2));
    return list.some((r, i) => r.contentW !== expected[i]);
  }
});

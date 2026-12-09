/**
 * perf.test.js — 本地前端性能与防御性数据最小化的回归测试。
 * 阈值取宽松的本地绝对上限（CI/不同机器都不应抖动失败），用于防止
 * 导出/渲染路径退化为 O(n²) 或在连续更新中累积开销。
 */

import test from 'node:test';
import assert from 'node:assert/strict';

import { ShareStore } from '../src/store.js';
import {
  buildPublicCopy,
  findDraftLeaks,
  makeSyntheticCards,
  renderPublicJSON,
  renderPublicText,
} from '../src/share-model.js';

test('性能：45 个组件连续 64 次标题切换 + 每次双格式导出，总耗时远低于交互预算', () => {
  const store = new ShareStore({ count: 45 });
  store.swapSlotOrder(); // 阶段 B 顺序
  const target = 'share-card-01';
  const started = performance.now();
  let maxExportMs = 0;
  for (let step = 1; step <= 64; step += 1) {
    store.toggleTitle(target);
    const t0 = performance.now();
    const text = store.exportText();
    const json = store.exportJSON();
    maxExportMs = Math.max(maxExportMs, performance.now() - t0);
    assert.equal(findDraftLeaks(text, store.cards).length, 0);
    assert.equal(findDraftLeaks(json, store.cards).length, 0);
    // 每次导出都必须包含全部 45 个组件。
    assert.equal(JSON.parse(json).count, 45);
  }
  const totalMs = performance.now() - started;
  // 64 轮（含 128 次完整序列化 + 128 次泄漏扫描）在普通笔记本上应在 200ms 内；
  // 给慢机器留到 2000ms 的硬上限。
  assert.ok(totalMs < 2000, `64 轮更新+导出耗时 ${totalMs.toFixed(1)}ms 超过 2000ms`);
  assert.ok(maxExportMs < 100, `单次双格式导出耗时 ${maxExportMs.toFixed(1)}ms 超过 100ms`);
});

test('性能：1000 个组件的公开副本投影/序列化保持线性可接受（规模余量验证）', () => {
  const cards = makeSyntheticCards(1000);
  const t0 = performance.now();
  const copy = buildPublicCopy(cards, ['default', 'named']);
  const json = renderPublicJSON(cards, ['default', 'named']);
  const text = renderPublicText(cards, ['default', 'named']);
  const elapsed = performance.now() - t0;
  assert.equal(copy.count, 1000);
  assert.equal(JSON.parse(json).cards.length, 1000);
  assert.ok(text.length > 100_000);
  assert.deepEqual(findDraftLeaks(json, cards), []);
  assert.deepEqual(findDraftLeaks(text, cards), []);
  assert.ok(elapsed < 500, `1000 组件导出耗时 ${elapsed.toFixed(1)}ms 超过 500ms`);
});

test('数据最小化：公开副本对象的键集合在 32/45/1000 规模下都只有公开维度', () => {
  for (const count of [32, 45, 1000]) {
    const copy = buildPublicCopy(makeSyntheticCards(count));
    for (const card of copy.cards) {
      assert.deepEqual(Object.keys(card).sort(), ['id', 'slots', 'title', 'titleSource'].sort());
      for (const slot of card.slots) {
        assert.deepEqual(Object.keys(slot).sort(), ['content', 'kind', 'label', 'slot'].sort());
      }
    }
  }
});

test('数据最小化：连续切换 32 次后，导出体积不随切换次数累积草稿/历史', () => {
  const store = new ShareStore({ count: 32 });
  const sizes = [];
  for (let step = 1; step <= 32; step += 1) {
    store.toggleTitle('share-card-01');
    sizes.push(store.exportJSON().length);
  }
  // 标题在“固定文案/带序号文案/null→后备”之间交替，体积只应在两个量级间波动，
  // 不得出现随步数单调增长的历史堆积。
  const max = Math.max(...sizes);
  const min = Math.min(...sizes);
  assert.ok(max - min < 4096, `导出体积波动过大：min=${min} max=${max}`);
  const last = sizes[31]; // 偶数步 → 回退后备文案
  assert.ok(last < sizes[30], '偶数（移去标题）步的导出应回到较短的后备标题');
});

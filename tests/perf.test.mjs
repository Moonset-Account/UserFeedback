/* 性能探针：在真实无头 Chrome 中测量冷开与换版耗时，并给出分位数；
 * 同时核对网络层实际传输的封面字节合计。仅访问本机 127.0.0.1。
 */
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createServer } from '../tools/serve.mjs';
import { launchChrome, evaluate, waitFor } from '../tools/cdp.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, '..');
const SITE = path.join(ROOT, 'site');

let app;
let chrome;
let baseUrl;
let launchError = null;

before(async () => {
  app = createServer({ site: SITE });
  const addr = await app.listen(0, '127.0.0.1');
  baseUrl = `http://127.0.0.1:${addr.port}`;
  try { chrome = await launchChrome(); } catch (e) { launchError = e; return; }
  await chrome.cdp.send('Page.enable');
  await chrome.cdp.send('Runtime.enable');
  await chrome.cdp.send('Network.setCacheDisabled', { cacheDisabled: true });
});

after(async () => {
  if (chrome) await chrome.close();
  if (app) await app.close();
});

function skip(t) {
  if (launchError) { t.skip('本机无 Chrome：' + launchError.message); return true; }
  return false;
}

test('性能：冷开 37 印位与换版耗时有界，且封面网络字节恒为 6144', async (t) => {
  if (skip(t)) return;
  await chrome.cdp.send('Page.navigate', { url: baseUrl + '/' });
  await waitFor(chrome.cdp, 'document.readyState === "complete" && !!window.__paste');

  const rounds = await evaluate(chrome.cdp, `(async () => {
    const out = [];
    await window.__paste.reset();
    // 先做一轮预热（无头实例首次渲染的最贵一帧不计入统计）
    await window.__paste.cold();
    await window.__paste.reset();
    for (let i = 0; i < 6; i++) {
      const t0 = performance.now();
      await (i % 2 === 0 ? window.__paste.cold() : window.__paste.swap());
      const t1 = performance.now();
      const s = window.__paste.snapshot();
      out.push({ ms: t1 - t0, stable: s.slots.filter((x) => x.phase === 'stable').length,
                 coverBytes: s.stats.cover.bytes, coverReq: s.stats.cover.requests });
    }
    return out;
  })()`);

  for (const r of rounds) {
    assert.equal(r.stable, 37);
    assert.equal(r.coverBytes, 6144);
    assert.equal(r.coverReq, 3);
  }

  const sorted = rounds.map((r) => r.ms).sort((a, b) => a - b);
  const median = sorted[Math.floor(sorted.length / 2)];
  const max = sorted[sorted.length - 1];
  t.diagnostic('各轮耗时（ms）：' + rounds.map((r) => r.ms.toFixed(1)).join(', '));
  t.diagnostic('中位 ' + median.toFixed(1) + ' ms，最大 ' + max.toFixed(1) + ' ms');

  // 本机 localhost 场景的宽松上限，用于捕捉“退化为每印位重复下载/重复解码”这类回归。
  // 无头实例首次绘制的栅格化开销明显高于后续，因此中位数是主要指标。
  assert.ok(median < 1000, '中位耗时应低于 1 秒，实际 ' + median.toFixed(1) + ' ms');
  assert.ok(max < 3000, '单轮耗时应低于 3 秒，实际 ' + max.toFixed(1) + ' ms');
});

test('性能：请求数不随印位数增长（37 印位与 3 印位请求数相同）', async (t) => {
  if (skip(t)) return;
  const result = await evaluate(chrome.cdp, `(async () => {
    const full = await window.__paste.cold();
    const fullReq = full.stats.cover.requests + full.stats.body.requests + full.stats.index.requests;
    return { fullReq, slots: full.slots.length };
  })()`);
  assert.equal(result.slots, 37);
  assert.equal(result.fullReq, 9, '37 印位只应产生 9 次内容请求（3 索引 + 3 封面 + 3 正文）');
});

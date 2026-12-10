/* 验证页面上的“慢速旧址换版”按钮路径（与服务端控制面联动）。 */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createServer } from '../tools/serve.mjs';
import { launchChrome, evaluate, waitFor } from '../tools/cdp.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SITE = path.resolve(HERE, '..', 'site');

test('浏览器：慢速旧址换版按钮，丢弃陈旧响应且稳定在新修订', async (t) => {
  const app = createServer({ site: SITE });
  const addr = await app.listen(0, '127.0.0.1');
  const baseUrl = `http://127.0.0.1:${addr.port}`;
  let chrome = null;
  try {
    try { chrome = await launchChrome(); } catch (e) { t.skip('本机无 Chrome：' + e.message); return; }
    await chrome.cdp.send('Page.enable');
    await chrome.cdp.send('Runtime.enable');
    await chrome.cdp.send('Page.navigate', { url: baseUrl + '/' });
    await waitFor(chrome.cdp, 'document.readyState === "complete" && !!window.__paste');
    await evaluate(chrome.cdp, 'window.__paste.reset()');

    // 直接点击按钮，确保 UI 路径（而非仅 API）也被覆盖
    const clicked = await evaluate(chrome.cdp, `(async () => {
      document.getElementById('btn-slow-swap').click();
      const deadline = performance.now() + 20000;
      while (performance.now() < deadline) {
        const s = window.__paste.snapshot();
        if (s.manifestRev === 'pub-2026-12-11-b' && s.pending === 0 && s.slots.length === 37) break;
        await new Promise((r) => setTimeout(r, 100));
      }
      window.__paste.flush();
      return window.__paste.snapshot();
    })()`, { timeout: 40000 });

    const target = clicked.slots.find((s) => s.id === 'slot-18');
    t.diagnostic(JSON.stringify({
      rev: target && target.rev, phase: target && target.phase,
      stale: clicked.staleIgnored, coverBytes: clicked.stats.cover.bytes,
      coverReq: clicked.stats.cover.requests,
      stable: clicked.slots.filter((s) => s.phase === 'stable').length,
      manifest: clicked.manifestRev,
    }));
    assert.equal(target.rev, 'r3');
    assert.equal(target.phase, 'stable');
    assert.ok(clicked.staleIgnored >= 1, '应记录到陈旧响应丢弃');
    assert.equal(clicked.stats.cover.bytes, 6144);
    assert.equal(clicked.stats.cover.requests, 3);
    assert.equal(clicked.slots.filter((s) => s.phase === 'stable').length, 37);
  } finally {
    if (chrome) await chrome.close();
    await app.close();
  }
});

/* 验证：页面在“普通静态服务”下也能完整工作（不依赖 /__control 端点）。
 * 用 control:false 启动 serve.mjs，模拟 python3 -m http.server 之类的纯静态托管。
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createServer } from '../tools/serve.mjs';
import { launchChrome, evaluate, waitFor } from '../tools/cdp.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SITE = path.resolve(HERE, '..', 'site');
const demo = JSON.parse(fs.readFileSync(path.join(SITE, 'data/demo.json'), 'utf8'));

test('浏览器：无控制端点的纯静态服务下，冷开与换版照常工作', async (t) => {
  const app = createServer({ site: SITE, control: false });
  const addr = await app.listen(0, '127.0.0.1');
  const baseUrl = `http://127.0.0.1:${addr.port}`;
  let chrome = null;
  try {
    try { chrome = await launchChrome(); } catch (e) { t.skip('本机无 Chrome：' + e.message); return; }
    await chrome.cdp.send('Page.enable');
    await chrome.cdp.send('Runtime.enable');

    const control = await fetch(baseUrl + '/__control/state');
    assert.equal(control.status, 404, '该服务不应暴露控制端点');

    await chrome.cdp.send('Page.navigate', { url: baseUrl + '/' });
    await waitFor(chrome.cdp, 'document.readyState === "complete" && !!window.__paste');
    await evaluate(chrome.cdp, 'window.__paste.reset()');

    const result = await evaluate(chrome.cdp, `(async () => {
      await window.__paste.cold();
      const coldRows = window.__paste.rows();
      await window.__paste.swap();
      window.__paste.flush();
      return { coldRows, snap: window.__paste.snapshot() };
    })()`);

    assert.equal(result.coldRows.length, 37);
    assert.equal(result.snap.slots.filter((s) => s.phase === 'stable').length, 37);
    assert.equal(result.snap.stats.cover.bytes, 6144);
    assert.equal(result.snap.stats.cover.requests, 3);

    // 同一张封面被 37 个印位引用，但网络层只真实下载三次
    const idxOf = (addr, s) => demo.revisions.find((r) => r.addr === s.addr);
    for (const s of result.snap.slots) {
      assert.equal(s.rev, idxOf(null, s).rev);
      assert.equal(Buffer.byteLength(s.body, 'utf8'), 2048);
    }
  } finally {
    if (chrome) await chrome.close();
    await app.close();
  }
});

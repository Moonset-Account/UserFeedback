/* 验证“清单顺序变化后，DOM 行序随之重排，显示名与修订都跟着印位走”。 */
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

test('浏览器：载入倒序清单后 DOM 行序重排，显示名与修订跟着印位走', async (t) => {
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

    const result = await evaluate(chrome.cdp, `(async () => {
      await window.__paste.cold();
      await window.__paste.load('data/reorder.json', '倒序');
      window.__paste.flush();
      return window.__paste.rows();
    })()`);

    assert.equal(result.length, 37);
    const reversed = demo.slots.slice().reverse();
    result.forEach((row, i) => {
      const src = reversed[i];
      const rev = demo.revisions.find((r) => r.addr === src.addr).rev;
      assert.equal(row.order, i + 1);
      assert.equal(row.slotId, src.id);
      assert.equal(row.name, src.name, '重排后显示名必须跟着印位走');
      assert.equal(row.rev, rev);
      assert.equal(row.phase, 'stable');
      assert.ok(row.bodyFirstLine.startsWith('修订 ' + rev + ' '), row.bodyFirstLine);
    });
    assert.equal(result[0].slotId, 'slot-37');
    assert.equal(result[36].slotId, 'slot-01');
  } finally {
    if (chrome) await chrome.close();
    await app.close();
  }
});

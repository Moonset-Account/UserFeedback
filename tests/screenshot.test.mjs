/* 生成一张截图便于人工核对排版：无头 Chrome + 本地服务，仅写本地 PNG。 */
import { test } from 'node:test';
import fs from 'node:fs';
import fsp from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createServer } from '../tools/serve.mjs';
import { launchChrome, evaluate, waitFor } from '../tools/cdp.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SITE = path.resolve(HERE, '..', 'site');
const OUT = path.resolve(HERE, '..', 'artifacts');

test('截图：冷开后的工作台', async (t) => {
  const app = createServer({ site: SITE });
  const addr = await app.listen(0, '127.0.0.1');
  const baseUrl = `http://127.0.0.1:${addr.port}`;
  let chrome;
  try { chrome = await launchChrome(); } catch (e) { t.skip('本机无 Chrome：' + e.message); return; }
  await chrome.cdp.send('Page.enable');
  await chrome.cdp.send('Runtime.enable');
  await chrome.cdp.send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 1100, deviceScaleFactor: 1, mobile: false });
  await chrome.cdp.send('Page.navigate', { url: baseUrl + '/' });
  await waitFor(chrome.cdp, 'document.readyState === "complete" && !!window.__paste');
  await evaluate(chrome.cdp, 'window.__paste.cold()');
  await new Promise((r) => setTimeout(r, 600));
  await evaluate(chrome.cdp, 'window.__paste.flush(), 1');
  await new Promise((r) => setTimeout(r, 300));

  const shot = await chrome.cdp.send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false });
  await fsp.mkdir(OUT, { recursive: true });
  const file = path.join(OUT, 'cold-open.png');
  await fsp.writeFile(file, Buffer.from(shot.data, 'base64'));
  t.diagnostic('已写入 ' + file + ' (' + fs.statSync(file).size + ' B)');

  const swapRes = await evaluate(chrome.cdp, `(async () => { await window.__paste.swap(); window.__paste.flush(); await new Promise(r=>setTimeout(r,200)); return window.__paste.snapshot(); })()`);
  const shot2 = await chrome.cdp.send('Page.captureScreenshot', { format: 'png' });
  const file2 = path.join(OUT, 'after-swap.png');
  await fsp.writeFile(file2, Buffer.from(shot2.data, 'base64'));
  t.diagnostic('已写入 ' + file2 + '，换版后陈旧丢弃 ' + swapRes.staleIgnored);

  await chrome.close();
  await app.close();
});

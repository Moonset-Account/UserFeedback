// tests/browser-diag.test.js
// 临时诊断运行器：在本机 Chrome 中打开 tests/diag.html，输出采样成本与
// 分块/LongTask 时间相关性数据。用于定位高争用环境下的长任务来源。
// 运行：node --test tests/browser-diag.test.js
import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import { fileURLToPath } from 'node:url';
import { startStaticServer, findChrome, CdpClient } from '../scripts/browser-runner.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const ITER = process.env.DIAG_ITER || '6000';

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

test(`Chrome 诊断：diag.html?iter=${ITER}`, { timeout: 180000 }, async () => {
  const server = await startStaticServer(ROOT);
  const port = server.address().port;
  const chromeBin = findChrome();
  assert.ok(chromeBin, '未找到 Chrome');
  const profileDir = fs.mkdtempSync(path.join(os.tmpdir(), 'ga-diag-chrome-'));
  const logs = [];
  const { spawn } = await import('node:child_process');
  const chrome = spawn(chromeBin, [
    '--headless=new', '--no-sandbox', '--disable-gpu', '--disable-dev-shm-usage',
    '--no-first-run', '--no-default-browser-check', '--disable-extensions',
    '--remote-debugging-port=0', `--user-data-dir=${profileDir}`,
    '--window-size=1280,1000', 'about:blank',
  ], { stdio: ['ignore', 'pipe', 'pipe'] });
  chrome.stderr.on('data', (d) => logs.push(d.toString().trim()));

  let cdp;
  try {
    const portFile = path.join(profileDir, 'DevToolsActivePort');
    let debugPort = 0;
    for (let i = 0; i < 150; i += 1) {
      if (fs.existsSync(portFile)) {
        debugPort = Number(fs.readFileSync(portFile, 'utf8').split('\n')[0]);
        if (debugPort) break;
      }
      await sleep(100);
    }
    assert.ok(debugPort, 'Chrome DevTools 端口未就绪');
    const ver = await (await fetch(`http://127.0.0.1:${debugPort}/json/version`)).json();
    cdp = new CdpClient(ver.webSocketDebuggerUrl);
    await cdp.connect();
    const { targetId } = await cdp.send('Target.createTarget', { url: 'about:blank' });
    const { sessionId } = await cdp.send('Target.attachToTarget', { targetId, flatten: true });
    await cdp.send('Page.enable', {}, sessionId);
    await cdp.send('Runtime.enable', {}, sessionId);
    cdp.onEvent((msg) => {
      if (msg.sessionId === sessionId && msg.method === 'Runtime.exceptionThrown') {
        logs.push('PAGE_EXCEPTION: ' + (msg.params.exceptionDetails?.exception?.description || msg.params.exceptionDetails?.text));
      }
    });
    await cdp.send('Emulation.setDeviceMetricsOverride', { width: 1280, height: 1000, deviceScaleFactor: 1, mobile: false }, sessionId);
    await cdp.send('Page.navigate', { url: `http://127.0.0.1:${port}/tests/diag.html?iter=${ITER}` }, sessionId);

    let diag = null;
    const deadline = Date.now() + 90000;
    while (Date.now() < deadline) {
      await sleep(500);
      const ev = await cdp.send('Runtime.evaluate', { expression: 'window.__DIAG_RESULT__', returnByValue: true }, sessionId);
      if (ev?.result?.value?.done) { diag = ev.result.value; break; }
    }
    assert.ok(diag, `诊断页未完成。日志：\n${logs.slice(-15).join('\n')}`);
    console.log('\n================ DIAG RESULT (iter=' + ITER + ') ================');
    console.log(JSON.stringify(diag, null, 2));
    if (diag.fatal) throw new Error('diag fatal: ' + diag.fatal);
  } finally {
    if (cdp) cdp.close();
    try { chrome.kill('SIGTERM'); } catch { /* noop */ }
    await sleep(200);
    try { chrome.kill('SIGKILL'); } catch { /* noop */ }
    server.close();
    try { fs.rmSync(profileDir, { recursive: true, force: true }); } catch { /* noop */ }
  }
});

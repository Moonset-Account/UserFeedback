import test from 'node:test';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { once } from 'node:events';
import { createServer } from '../server.mjs';
import { launchChrome, connect, openPage } from './cdp.mjs';

const browser = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const outDir = path.dirname(new URL(import.meta.url).pathname);

test('capture screenshots', { timeout: 180000 }, async () => {
  const server = createServer();
  await once(server.listen(0, '127.0.0.1'), 'listening');
  const port = server.address().port;
  const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'badge-shot-'));
  const chrome = launchChrome(browser, { profileDir: profile, extraArgs: ['--window-size=1440,1800'] });
  try {
    const wsUrl = await chrome.wsEndpoint;
    const host = new URL(wsUrl).host;
    const { webSocketDebuggerUrl } = await (await fetch(`http://${host}/json/version`)).json();
    const client = await connect(webSocketDebuggerUrl);
    const page = await openPage(client, `http://127.0.0.1:${port}/`);
    await page.waitFor('window.__badgeApp && window.__badgeApp.ready');
    await page.send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 1800, deviceScaleFactor: 1, mobile: false });

    await page.evaluate("document.getElementById('btn-revision').click()");
    await new Promise((r) => setTimeout(r, 120));
    await page.evaluate("document.getElementById('btn-close').click()");
    await new Promise((r) => setTimeout(r, 120));
    await page.evaluate("document.getElementById('btn-next').click()");
    await new Promise((r) => setTimeout(r, 120));
    await page.evaluate("document.getElementById('btn-revision').click()");
    await new Promise((r) => setTimeout(r, 120));
    await page.evaluate("document.getElementById('btn-delayed').click()");
    await new Promise((r) => setTimeout(r, 400));

    const { data } = await page.send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: true });
    fs.writeFileSync(path.join(outDir, 'screenshot.png'), Buffer.from(data, 'base64'));

    const st = await openPage(client, `http://127.0.0.1:${port}/public/selftest.html`);
    await st.waitFor('window.__selftest && window.__selftest.done', { timeout: 60000 });
    await st.send('Emulation.setDeviceMetricsOverride', { width: 1180, height: 1400, deviceScaleFactor: 1, mobile: false });
    await new Promise((r) => setTimeout(r, 300));
    const { data: data2 } = await st.send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false });
    fs.writeFileSync(path.join(outDir, 'selftest.png'), Buffer.from(data2, 'base64'));
    client.close();
  } finally {
    await chrome.close();
    server.close();
    fs.rmSync(profile, { recursive: true, force: true });
  }
});

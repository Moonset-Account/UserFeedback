// 只在本机运行：启动静态服务 + Chrome，截取界面 PNG，便于人工核对。
import { writeFile } from 'node:fs/promises';
import { startServer } from './serve.mjs';
import { launchChrome, openPage } from './chrome.js';

const shot = process.argv[2] ?? 'docs/ui-snapshot.png';
const server = await startServer({ port: 0 });
const chrome = await launchChrome();
const page = await openPage(chrome.origin);

await page.send('Runtime.enable');
await page.send('Page.enable');
await page.send('Emulation.setDeviceMetricsOverride', {
  width: 1280,
  height: 1400,
  deviceScaleFactor: 2,
  mobile: false,
});
await page.send('Page.navigate', { url: `${server.origin}/` });
await page.waitFor('typeof window.__desk === "object" && document.readyState === "complete"');
await page.evaluate('__desk.reset({ mode: "fast", frame: 4096 })');
await page.evaluate('__desk.whenSettled()');
await new Promise((r) => setTimeout(r, 400));

const { data } = await page.send('Page.captureScreenshot', { format: 'png' });
await writeFile(shot, Buffer.from(data, 'base64'));
console.log(`截图已写入 ${shot}；服务 ${server.origin}`);

page.close();
await chrome.close();
await server.close();

'use strict';
// 入口可用性自检：启动 server.js（与手动使用完全同一路径），
// 用本机 Chrome 打开 http://127.0.0.1:<port>/?pos=42，确认页面渲染、读数与地址栏一致，
// 再做一次真实拖动确认能落地。不联网，只连 127.0.0.1。

const { start } = require('./server.js');
const { launchChrome } = require('./tests/cdp.js');

(async () => {
  const { server, url } = await start(8130);
  console.log('静态服务：' + url);
  const chrome = await launchChrome({ headless: true });
  try {
    const page = chrome.page;
    await page.goto(url + '?pos=42');
    const s = await page.snapshot();
    if (s.readout !== 42 || Number(s.posParam) !== 42) throw new Error('入口读数/地址栏不一致：' + JSON.stringify(s));
    const geo = await page.rect('#track');
    if (!geo || geo.width <= 0) throw new Error('轨道不可见');
    const trace = await page.drag([geo.left + 0.3 * geo.width, geo.left + 0.85 * geo.width], { y: geo.top + geo.height / 2 });
    const released = await page.snapshot();
    console.log('途经：' + trace.map((t) => t.readout).join(' → ') + '，松手落点：' + released.readout);
    if (released.readout !== trace[trace.length - 1].readout) throw new Error('落点与最后途经位置不一致');
    console.log('入口自检通过：' + url);
  } finally {
    await chrome.close();
    await new Promise((r) => server.close(r));
  }
})().catch((err) => {
  console.error('入口自检失败：' + err.message);
  process.exit(1);
});

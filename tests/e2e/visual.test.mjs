// 可选视觉核验：用真实 Chrome 把关键状态截图到 tools/shots/，供人工查看渲染效果。
// 运行：node --test tests/e2e/visual.test.mjs
// （不属于 verify.sh 的必跑项；功能/网络断言由 run-e2e.mjs 的 12 项检查覆盖。）
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, statSync } from 'node:fs';
import { resolve, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createStaticServer } from '../serve.mjs';
import { launchChrome } from './cdp.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const shotsDir = resolve(here, '../../tools/shots');

test('生成关键状态截图（首屏/就绪结果/刻度面板/长标签场次/未知场次/反例）', async () => {
  const server = await createStaticServer({ port: 0, delayMs: 0, logger: () => {} });
  const chrome = await launchChrome();
  try {
    const page = await chrome.newPage();
    await page.enable();

    await page.navigate(`${server.origin}/index.html?session=S-2026-01`);
    await page.waitFor('window.__APP_READY__ === true');
    await page.screenshot(resolve(shotsDir, '01-first-screen.png'));

    await page.click('#ready-button');
    await page.waitFor(`document.querySelector('#ready-release-label')`);
    await page.screenshot(resolve(shotsDir, '02-ready-result.png'));

    await page.click('#open-scale-button');
    await page.waitFor(`(document.querySelector('#scale-identifier')?.textContent || '').length > 0`);
    await page.screenshot(resolve(shotsDir, '03-scale-panel-S01.png'));

    await page.selectValue('#scale-session-select', 'S-2026-03');
    await page.waitFor(`document.querySelector('#scale-identifier')?.textContent.trim() === 'SCALE-2026-C03-C5D8'`);
    await page.screenshot(resolve(shotsDir, '04-scale-panel-S03-long-label.png'));
    await page.destroy();

    const unknown = await chrome.newPage();
    await unknown.enable();
    await unknown.navigate(`${server.origin}/index.html?session=S-2026-9999`);
    await unknown.waitFor(`!document.getElementById('session-error').hidden`);
    await unknown.click('#ready-button');
    await unknown.waitFor(`document.querySelector('#ready-result:not([hidden])')`);
    await unknown.screenshot(resolve(shotsDir, '05-unknown-session.png'));
    await unknown.destroy();

    const legacy = await chrome.newPage();
    await legacy.enable();
    await legacy.navigate(`${server.origin}/tests/fixtures/legacy-eager.html`);
    await legacy.waitFor('window.__legacyButtonEnabledAt', { timeoutMs: 15000 });
    await legacy.screenshot(resolve(shotsDir, '06-legacy-eager.png'));
    await legacy.destroy();

    for (const name of [
      '01-first-screen.png',
      '02-ready-result.png',
      '03-scale-panel-S01.png',
      '04-scale-panel-S03-long-label.png',
      '05-unknown-session.png',
      '06-legacy-eager.png',
    ]) {
      const path = resolve(shotsDir, name);
      assert.ok(existsSync(path), `截图应存在: ${name}`);
      assert.ok(statSync(path).size > 5000, `截图不应为空: ${name} (${statSync(path).size}B)`);
    }
  } finally {
    await chrome.close();
    await server.close();
  }
});

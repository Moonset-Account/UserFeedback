import { test } from 'node:test';
import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { promisify } from 'node:util';

import { findChrome, launchChromePage } from './cdp.mjs';

const execFileAsync = promisify(execFile);

test('Chrome 可执行且 CDP 启动/求值/截图正常', { timeout: 60000 }, async () => {
  const chromeBin = findChrome();
  console.log('[chrome-smoke] chromeBin =', chromeBin);
  assert.ok(chromeBin, '未找到 Chrome');

  try {
    const version = await execFileAsync(chromeBin, ['--version'], { timeout: 15000 });
    console.log('[chrome-smoke] version =', version.stdout.trim());
  } catch (error) {
    console.log('[chrome-smoke] --version 失败:', error.message, error.stderr?.toString().slice(-500));
    throw error;
  }

  const page = await launchChromePage({ chromeBin });
  try {
    await page.cdp.send('Runtime.enable');
    const value = await page.cdp.send('Runtime.evaluate', {
      expression: '1 + 41',
      returnByValue: true,
    });
    console.log('[chrome-smoke] eval 1+41 =', value.result.value);
    assert.equal(value.result.value, 42);

    await page.cdp.send('Page.enable');
    await page.cdp.send('Page.navigate', { url: 'data:text/html,<title>smoke</title><h1 id="x">hello</h1>' });
    await new Promise((r) => setTimeout(r, 800));
    const title = await page.cdp.send('Runtime.evaluate', {
      expression: 'document.title + "|" + document.getElementById("x").textContent',
      returnByValue: true,
    });
    console.log('[chrome-smoke] page =', title.result.value);
    assert.equal(title.result.value, 'smoke|hello');

    const shot = await page.cdp.send('Page.captureScreenshot', { format: 'png' });
    assert.ok(shot.data.length > 1000, `截图数据异常: ${shot.data.length}`);
    console.log('[chrome-smoke] screenshot bytes(base64) =', shot.data.length);
  } finally {
    await page.close();
    console.log('[chrome-smoke] closed');
  }
});

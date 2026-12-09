/**
 * cdp-browser-tests.mjs —— 在真实本机 Chrome 中打开 tests.html，
 * 读取零依赖测试套件结果并以退出码反映成败。
 *
 * 用法：node test/cdp-browser-tests.mjs
 * （自动在 127.0.0.1:8123 启动静态服务；可用 PORT 环境变量改端口）
 */

import { writeFileSync, mkdirSync } from 'node:fs';
import { join } from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';
import {
  WORKSPACE_ROOT,
  startStaticServer,
  launchChrome,
  waitForPageExpression,
} from './cdp-utils.mjs';

const PORT = Number(process.env.PORT ?? 8123);

async function main() {
  const server = await startStaticServer(PORT);
  const chrome = await launchChrome(`http://127.0.0.1:${PORT}/tests.html`, {
    width: 1280,
    height: 1400,
  });

  try {
    await waitForPageExpression(chrome.client, 'window.__TEST_RESULT__ !== undefined', {
      timeout: 45_000,
    });
    // 再多等一个 tick，确保结果对象完整。
    await sleep(200);
    const resultJson = await chrome.client.evaluate('JSON.stringify(window.__TEST_RESULT__)');
    const result = JSON.parse(resultJson);

    console.log('\n================ 浏览器测试（真实 Chrome / CDP） ================');
    for (const record of result.records) {
      const mark = record.status === 'pass' ? 'PASS' : 'FAIL';
      console.log(`[${mark}] ${record.suite} :: ${record.name}`);
      if (record.error) console.log(`       ${record.error.split('\n').slice(0, 4).join('\n       ')}`);
    }
    console.log('----------------------------------------------------------------');
    console.log(`合计 ${result.total} 项 · 通过 ${result.passed} · 失败 ${result.failed}`);

    if (chrome.pageErrors.length > 0) {
      console.log('\n页面未捕获异常：');
      for (const error of chrome.pageErrors.slice(0, 10)) console.log(`  - ${error}`);
    }

    const artifactDir = join(WORKSPACE_ROOT, 'test-results');
    mkdirSync(artifactDir, { recursive: true });
    writeFileSync(
      join(artifactDir, 'browser-tests.json'),
      JSON.stringify({ ...result, pageErrors: chrome.pageErrors }, null, 2),
      'utf8',
    );
    console.log(`\n结果已写入 test-results/browser-tests.json`);

    if (result.failed !== 0 || chrome.pageErrors.length > 0) {
      process.exitCode = 1;
    }
  } finally {
    chrome.stop();
    server.stop();
  }
}

main().catch((error) => {
  console.error('浏览器测试运行失败：', error);
  process.exit(1);
});

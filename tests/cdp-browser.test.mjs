/**
 * 真实浏览器核验的 node:test 入口（npm run test:all 会一并执行）。
 * 它复用 scripts/verify-browser.mjs 的 CDP 驱动：启动本地静态服务 + 本机 Chrome，
 * 运行 tests/browser-suite.js 与 tests/browser-tests.html 两套同一用例。
 * 未找到浏览器时 skip（纯逻辑测试仍由 model.test.mjs 保证）。
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { runBrowserVerification, findChrome } from '../scripts/verify-browser.mjs';

test('真实 Chrome（CDP）：入口页与测试页全套浏览器用例 + 网络/异常核验', async (t) => {
  const chrome = findChrome();
  if (!chrome) {
    t.skip('未检测到 Chrome/Chromium/Edge，跳过浏览器核验；可手动打开 tests/browser-tests.html');
    return;
  }
  t.diagnostic?.(`使用浏览器: ${chrome}`);

  const result = await runBrowserVerification();

  if (!result.ok) {
    if (result.error) {
      assert.fail(`浏览器核验未能完成：${result.error}`);
    }
    const failures = [];
    for (const [label, r] of [['index.html', result.indexResult], ['browser-tests.html', result.testPageResult]]) {
      if (r && !r.ok) {
        for (const c of r.results.filter((x) => !x.ok)) {
          failures.push(`[${label}] ${c.name}\n${c.detail}`);
        }
      }
    }
    if (result.report?.pageErrors?.length) {
      failures.push('页面未捕获异常:\n' + result.report.pageErrors.join('\n'));
    }
    if (result.report?.externalRequests?.length) {
      failures.push('外部网络请求:\n' + result.report.externalRequests.join('\n'));
    }
    assert.fail('浏览器核验存在失败项:\n\n' + failures.join('\n\n'));
  }

  assert.ok(result.indexResult?.ok, '入口页套件应全部通过');
  assert.ok(result.testPageResult?.ok, '测试页套件应全部通过');
  assert.equal(result.report.pageErrors.length, 0, '不应有未捕获页面异常');
  assert.deepEqual(result.report.externalRequests, [], '不应访问任何非 localhost 目标');
}, { timeout: 300000 });

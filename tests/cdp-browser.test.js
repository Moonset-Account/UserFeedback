'use strict';

/*
 * 浏览器真实核验的 node:test 包装：
 * 通过官方测试运行器执行 tests/cdp-run.cjs 的完整 CDP 流程
 * （启动本地静态服务 + 本机 headless Chrome + 浏览器全套用例 + 帧导航独立监听）。
 *
 * 运行：node --test tests/cdp-browser.test.js
 * （也可直接：node tests/cdp-run.cjs）
 */

const test = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');

const cdp = require(path.join(__dirname, 'cdp-run.cjs'));

test('Chrome 端到端核验：browser-check 全套用例 + CDP 帧导航零事件', { timeout: 240000 }, async () => {
  if (!cdp.findChrome()) {
    console.log('[skip] 未找到本机 Chrome/Chromium；请用 bash serve.sh 打开 tests/browser-check.html 手动核验');
    return;
  }
  const result = await cdp.runVerification();
  assert.equal(result.exitCode, 0, 'CDP 浏览器核验应全部通过；详情见上方日志' + (result.error ? '：' + result.error : ''));
  assert.ok(result.result && result.result.total >= 7, '浏览器用例组数应不少于 7');
  assert.equal(result.result.failed, 0, '浏览器用例无失败');
  assert.equal(result.phaseB.ok, true, 'CDP 独立帧导航核验通过（基线后 subpage 导航 0 次）');
});
